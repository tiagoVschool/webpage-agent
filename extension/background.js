// Service worker: relays page commands from the native host to the agent's tab, and talks to the side panel.
// The only link to the agent is the native messaging port; nothing listens on the network.
import { startDecision, originOf, routeHostMessage, isForbiddenUrl } from "./lib/run_state.js";
import { shouldAdoptTab, goBackTarget, settleDone } from "./lib/tab_rules.js";

export const NATIVE_HOST_NAME = "com.webpage_agent.host";
const SETTLE_CAP_MS = 10000;
const HIGHLIGHT_MS = 600;
const FORBIDDEN_MSG = "this page is an account or settings page; the agent may not act here";

// Python snake_case fields -> positional page_tools arguments (element ids are element_id, never the request id).
const PAGE_ARGS = {
  snapshot: (m) => [m.max_chars],
  describe: (m) => [m.element_id],
  pageInfo: () => [],
  click: (m) => [m.element_id],
  type: (m) => [m.element_id, m.text, m.press_enter],
  select: (m) => [m.element_id, m.option],
  scroll: (m) => [m.direction],
};
const READ_ONLY = new Set(["snapshot", "describe", "pageInfo"]);

export const settings = { permissionTimeoutMs: 15000 };

let native = null;
let panel = null;
let agentTabId = null;
let startTabId = null;
let ownedTabs = new Set();
let acting = false;
let pendingAdopt = null;
let adopted = false;
let tabGone = false;
let busy = false;
let stopped = false;
let ended = false;
let runToken = 0;
let lastTabEvent = 0;
const permissionWaiters = new Map(); // origin -> [resolve]

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const toPanel = (msg) => { try { panel?.postMessage(msg); } catch { /* panel closed */ } };
const toHost = (msg) => { try { native?.postMessage(msg); } catch { /* host gone */ } };

// Ends the current run's claim on the worker: in-flight commands drop their work, waits are denied.
function supersede() {
  runToken++;
  const all = [...permissionWaiters.values()].flat();
  permissionWaiters.clear();
  all.forEach((resolve) => resolve(false));
}

// ---- panel -> worker -------------------------------------------------------

export function handlePanelMessage(msg) {
  switch (msg && msg.type) {
    case "start": return startRun(msg);
    case "stop": stopped = true; supersede(); return toHost(msg);
    case "answer": case "confirm_result": case "user_done":
      return toHost(msg);
    case "permission_result": {
      const waiters = permissionWaiters.get(msg.origin) || [];
      permissionWaiters.delete(msg.origin);
      waiters.forEach((resolve) => resolve(msg.granted === true));
      return undefined;
    }
    default: return undefined;
  }
}

function startRun({ goal, tabId, url }) {
  const decision = startDecision(url);
  if (!decision.ok) {
    return toPanel({ type: "finished", status: "error", summary: decision.message });
  }
  supersede();
  stopped = false;
  if (native) { const old = native; native = null; try { old.disconnect(); } catch { /* already gone */ } }
  agentTabId = tabId;
  startTabId = tabId;
  ownedTabs = new Set([tabId]);
  tabGone = false;
  acting = false;
  pendingAdopt = null;
  adopted = false;
  busy = false;
  ended = false;
  const port = chrome.runtime.connectNative(NATIVE_HOST_NAME);
  native = port;
  port.onMessage.addListener((m) => { if (native === port) handleHostMessage(m); });
  port.onDisconnect.addListener(() => {
    if (native !== port) return;
    native = null;
    supersede();
    if (ended) return; // the host exits after "finished"; that is a normal end
    ended = true;
    const reason = chrome.runtime.lastError?.message || "unknown reason";
    toPanel({ type: "finished", status: "error", summary: "The agent stopped unexpectedly: " + reason });
  });
  toHost({ type: "start", goal, start_url: url });
}

function onPanelConnect(port) {
  if (port.name !== "panel") return;
  if (port.sender?.url !== chrome.runtime.getURL("sidepanel.html") || port.sender?.tab) {
    try { port.disconnect(); } catch { /* ignore */ }
    return;
  }
  panel = port;
  port.onMessage.addListener(handlePanelMessage);
  port.onDisconnect.addListener(() => {
    if (panel !== port) return; // an older panel closing must not end the current run
    panel = null;
    const n = native;
    native = null; // so the disconnect below is not reported as unexpected
    supersede();
    if (n) { try { n.disconnect(); } catch { /* already gone */ } }
  });
}

// ---- host -> worker --------------------------------------------------------

export function handleHostMessage(msg) {
  const route = routeHostMessage(msg);
  if (route === "command") {
    const token = runToken;
    runCommand(msg).then(
      (r) => { if (r && token === runToken) toHost(r); },
      () => { if (token === runToken) toHost({ type: "reply", id: msg.id, ok: false, error_kind: "page" }); },
    );
  } else if (route === "panel" || route === "status" || route === "finished") {
    if (route === "finished") ended = true;
    toPanel(msg);
  }
}

// Resolves true/false, or "timeout".
function askPermission(origin) {
  return new Promise((resolve) => {
    let timer;
    const done = (v) => { clearTimeout(timer); resolve(v); };
    const list = permissionWaiters.get(origin) || [];
    list.push(done);
    permissionWaiters.set(origin, list);
    timer = setTimeout(() => {
      const cur = permissionWaiters.get(origin) || [];
      permissionWaiters.set(origin, cur.filter((f) => f !== done));
      resolve("timeout");
    }, settings.permissionTimeoutMs);
    toPanel({ type: "permission", origin });
  });
}

async function isGranted(origin) {
  return chrome.permissions.contains({ origins: [origin + "/*"] });
}

const fail = (error, error_kind = "action") => ({ ok: false, error_kind, error });

async function ensureInjected(tabId) {
  const [{ result }] = await chrome.scripting.executeScript({
    target: { tabId }, world: "ISOLATED", args: ["__check"],
    func: () => !!window.__agent,
  });
  if (!result) {
    await chrome.scripting.executeScript({ target: { tabId }, world: "ISOLATED", files: ["page_tools.js"] });
  }
}

function callPage(tabId, name, args) {
  return chrome.scripting.executeScript({
    target: { tabId }, world: "ISOLATED", args: [name, args],
    func: (n, a) => (window.__agent ? window.__agent[n](...a) : { __missing: true }),
  }).then(([r]) => r.result);
}

async function settle(tabId) {
  const start = Date.now();
  lastTabEvent = start;
  while (Date.now() - start < SETTLE_CAP_MS) {
    await sleep(50);
    let status;
    try { status = (await chrome.tabs.get(tabId)).status; } catch { return; }
    if (settleDone({ status, msSinceLastEvent: Date.now() - lastTabEvent })) return;
  }
}

async function goBack(tabId, alive) {
  const tab = await chrome.tabs.get(tabId);
  if (!alive()) return;
  const [{ result: canGoBack }] = await chrome.scripting.executeScript({
    target: { tabId }, world: "ISOLATED", args: ["__canGoBack"],
    func: () => history.length > 1,
  });
  if (!alive()) return;
  // Only leave a tab the agent adopted this run, and only for an opener it already controlled.
  let openerTabId;
  let openerExists = false;
  if (tabId !== startTabId && ownedTabs.has(tabId) && ownedTabs.has(tab.openerTabId)) {
    openerTabId = tab.openerTabId;
    try { await chrome.tabs.get(openerTabId); openerExists = true; } catch { /* gone */ }
    if (!alive()) return;
  }
  const target = goBackTarget({ canGoBack, openerTabId, openerExists });
  if (target === "history") {
    await chrome.tabs.goBack(tabId);
  } else if (target === "opener") {
    agentTabId = openerTabId; // switch first so the removal is not seen as the agent tab vanishing
    ownedTabs.delete(tabId);
    await chrome.tabs.update(openerTabId, { active: true });
    if (!alive()) return;
    await chrome.tabs.remove(tabId);
  }
}

function adoptPending() {
  if (pendingAdopt === null) return false;
  agentTabId = pendingAdopt;
  ownedTabs.add(pendingAdopt);
  adopted = true;
  pendingAdopt = null;
  return true;
}

// msg is the host's flat message: {type: <command>, id, ...fields}. Returns null when the run was superseded.
export async function runCommand(msg) {
  const { id, type: name } = msg;
  const reply = (fields) => ({ type: "reply", id, opened_new_tab: adopted, ...fields });
  if (stopped) return { type: "reply", id, opened_new_tab: false, ...fail("the run was stopped") };
  if (busy) return { type: "reply", id, opened_new_tab: false, ...fail("busy", "page") };
  busy = true;
  const token = runToken;
  const alive = () => token === runToken;
  const adoptIfAlive = () => (alive() ? adoptPending() : false);
  const withUrl = async (fields) => {
    let url;
    try { url = (await chrome.tabs.get(agentTabId)).url; } catch { /* tab gone */ }
    return reply({ ...fields, ...(url === undefined ? {} : { url }) });
  };
  // Returns an error reply for a page the agent may not act on, else null.
  const refuse = (tab) => {
    if (!startDecision(tab.url).ok || !originOf(tab.url)) return fail("this page can't be used by the agent");
    if (isForbiddenUrl(tab.url)) return fail(FORBIDDEN_MSG);
    return null;
  };
  adopted = false;
  pendingAdopt = null;
  try {
    if (tabGone) return reply(fail("the tab is gone", "tab_gone"));
    const isAction = !READ_ONLY.has(name);
    const tabId = agentTabId;
    const tab = await chrome.tabs.get(tabId);
    if (!alive()) return null;
    const origin = originOf(tab.url);
    const refused = refuse(tab);
    if (refused) return await withUrl(refused);
    if (!(await isGranted(origin))) {
      if (!alive()) return null;
      const answer = await askPermission(origin);
      if (!alive()) return null;
      if (answer === "timeout") return await withUrl(fail("permission not granted in time for " + origin));
      if (!answer || !(await isGranted(origin))) {
        return await withUrl(fail("permission denied for " + origin));
      }
      if (!alive()) return null;
      // The page may have moved during the wait: re-check against what is there now.
      const now = await chrome.tabs.get(tabId);
      if (!alive()) return null;
      const refusedNow = refuse(now);
      if (refusedNow) return await withUrl(refusedNow);
      if (originOf(now.url) !== origin) return await withUrl(fail("the page changed while waiting for permission"));
    }
    if (!alive()) return null;
    if (tabGone || agentTabId !== tabId) return reply(fail("the tab is gone", "tab_gone"));

    let result;
    if (name === "go_back") {
      acting = true;
      await goBack(tabId, alive);
    } else if (name === "go_to") {
      if (!startDecision(msg.url).ok) return await withUrl(fail("that address can't be opened"));
      if (isForbiddenUrl(msg.url)) return await withUrl(fail(FORBIDDEN_MSG));
      acting = true;
      await chrome.tabs.update(tabId, { url: msg.url });
    } else if (PAGE_ARGS[name]) {
      await ensureInjected(tabId);
      if (!alive()) return null;
      if (name === "click") {
        await callPage(tabId, "highlight", [msg.element_id, HIGHLIGHT_MS]);
        await sleep(HIGHLIGHT_MS);
        if (!alive()) return null;
      }
      // The page (e.g. a single-page app) may have moved while we waited: check again right before acting.
      const now = await chrome.tabs.get(tabId);
      if (!alive()) return null;
      const bad = refuse(now) || (originOf(now.url) !== origin ? fail("the page changed while waiting for permission") : null);
      if (bad) return await withUrl(bad);
      acting = true; // stays on through the settle, so a tab opened late is still the action's
      result = await callPage(tabId, name, PAGE_ARGS[name](msg));
      if (!alive()) return null;
      if (result && result.__missing) return await withUrl(fail("the browser action failed", "page"));
      if (isAction && (typeof result !== "object" || result === null)) {
        return await withUrl(fail("the browser action failed", "page"));
      }
      if (result && result.ok === false) {
        const error = typeof result.error === "string" ? result.error : "action failed";
        adoptIfAlive();
        await settle(agentTabId);
        if (adoptIfAlive()) await settle(agentTabId);
        if (!alive()) return null;
        return await withUrl(fail(error));
      }
    } else {
      return await withUrl(fail("unknown command " + name, "page"));
    }
    if (!alive()) return null;
    if (isAction) {
      adoptIfAlive();
      await settle(agentTabId);
      if (adoptIfAlive()) await settle(agentTabId); // a tab adopted late has not been waited for yet
      if (!alive()) return null;
      if (PAGE_ARGS[name]) { try { await ensureInjected(agentTabId); } catch { /* next command re-injects */ } }
    }
    if (!alive()) return null;
    if (tabGone) return reply(fail("the tab is gone", "tab_gone"));
    return await withUrl(isAction && result === undefined ? { ok: true } : { ok: true, result });
  } catch {
    if (!alive()) return null;
    if (tabGone) return reply(fail("the tab is gone", "tab_gone"));
    return await withUrl(fail("the browser action failed", "page"));
  } finally {
    if (alive()) { acting = false; busy = false; }
  }
}

// ---- tab events ------------------------------------------------------------

function onTabCreated(tab) {
  if (pendingAdopt === null && shouldAdoptTab({ acting, openerTabId: tab.openerTabId, agentTabId })) {
    pendingAdopt = tab.id; // switched to only once the action is over
  }
}

function onTabRemoved(tabId) {
  ownedTabs.delete(tabId);
  if (tabId === agentTabId) tabGone = true;
}

function onTabUpdated(tabId) {
  if (tabId === agentTabId) lastTabEvent = Date.now();
}

chrome.sidePanel?.setPanelBehavior?.({ openPanelOnActionClick: true })?.catch?.(() => {});
chrome.runtime.onConnect.addListener(onPanelConnect);
chrome.tabs.onCreated.addListener(onTabCreated);
chrome.tabs.onRemoved.addListener(onTabRemoved);
chrome.tabs.onUpdated.addListener(onTabUpdated);
