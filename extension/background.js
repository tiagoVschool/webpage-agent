// Service worker: relays page commands from the native host to the agent's tab, and talks to the side panel.
// The only link to the agent is the native messaging port; nothing listens on the network.
import { startDecision, originOf, routeHostMessage, isForbiddenUrl } from "./lib/run_state.js";
import { shouldAdoptTab, goBackTarget, settleDone } from "./lib/tab_rules.js";

export const NATIVE_HOST_NAME = "com.webpage_agent.host";
const SETTLE_CAP_MS = 10000;
const HIGHLIGHT_MS = 600;
const FORBIDDEN_MSG = "this page is an account or settings page; the agent may not act here";

// Python snake_case fields -> positional page_tools arguments.
const PAGE_ARGS = {
  snapshot: (m) => [m.max_chars],
  describe: (m) => [m.id],
  pageInfo: () => [],
  click: (m) => [m.id],
  type: (m) => [m.id, m.text, m.press_enter],
  select: (m) => [m.id, m.option],
  scroll: (m) => [m.direction],
};
const READ_ONLY = new Set(["snapshot", "describe", "pageInfo"]);

let native = null;
let panel = null;
let agentTabId = null;
let acting = false;
let adopted = false;
let tabGone = false;
let lastTabEvent = 0;
const permissionWaiters = new Map(); // origin -> [resolve]

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const toPanel = (msg) => { try { panel?.postMessage(msg); } catch { /* panel closed */ } };
const toHost = (msg) => { try { native?.postMessage(msg); } catch { /* host gone */ } };

// ---- panel -> worker -------------------------------------------------------

export function handlePanelMessage(msg) {
  switch (msg && msg.type) {
    case "start": return startRun(msg);
    case "answer": case "confirm_result": case "user_done": case "stop":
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
  if (native) { try { native.disconnect(); } catch { /* already gone */ } }
  agentTabId = tabId;
  tabGone = false;
  acting = false;
  adopted = false;
  const port = chrome.runtime.connectNative(NATIVE_HOST_NAME);
  native = port;
  port.onMessage.addListener((m) => handleHostMessage(m));
  port.onDisconnect.addListener(() => {
    if (native !== port) return;
    native = null;
    const reason = chrome.runtime.lastError?.message;
    toPanel({ type: "finished", status: "error", summary: "The agent stopped unexpectedly: " + reason });
  });
  toHost({ type: "start", goal, start_url: url });
}

function onPanelConnect(port) {
  if (port.name !== "panel") return;
  panel = port;
  port.onMessage.addListener(handlePanelMessage);
  port.onDisconnect.addListener(() => {
    if (panel === port) panel = null;
    const n = native;
    native = null; // so the disconnect below is not reported as unexpected
    permissionWaiters.forEach((ws) => ws.forEach((resolve) => resolve(false)));
    permissionWaiters.clear();
    if (n) { try { n.disconnect(); } catch { /* already gone */ } }
  });
}

// ---- host -> worker --------------------------------------------------------

export function handleHostMessage(msg) {
  const route = routeHostMessage(msg);
  if (route === "command") {
    runCommand(msg).then(toHost, () => toHost({ type: "reply", id: msg.id, ok: false, error_kind: "page" }));
  } else if (route === "panel" || route === "status" || route === "finished") {
    toPanel(msg);
  }
}

function askPermission(origin) {
  return new Promise((resolve) => {
    const list = permissionWaiters.get(origin) || [];
    list.push(resolve);
    permissionWaiters.set(origin, list);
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
    func: (n, a) => window.__agent[n](...a),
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

async function goBack() {
  const tab = await chrome.tabs.get(agentTabId);
  const [{ result: canGoBack }] = await chrome.scripting.executeScript({
    target: { tabId: agentTabId }, world: "ISOLATED", args: ["__canGoBack"],
    func: () => history.length > 1,
  });
  let openerExists = false;
  if (tab.openerTabId !== undefined) {
    try { await chrome.tabs.get(tab.openerTabId); openerExists = true; } catch { /* gone */ }
  }
  const target = goBackTarget({ canGoBack, openerTabId: tab.openerTabId, openerExists });
  if (target === "history") {
    await chrome.tabs.goBack(agentTabId);
  } else if (target === "opener") {
    const old = agentTabId;
    agentTabId = tab.openerTabId; // switch first so the removal is not seen as the agent tab vanishing
    await chrome.tabs.update(agentTabId, { active: true });
    await chrome.tabs.remove(old);
  }
}

// msg is the host's flat message: {type: <command>, id, ...fields}.
export async function runCommand(msg) {
  const { id, type: name } = msg;
  const reply = (fields) => ({ type: "reply", id, opened_new_tab: adopted, ...fields });
  const withUrl = async (fields) => {
    let url;
    try { url = (await chrome.tabs.get(agentTabId)).url; } catch { /* tab gone */ }
    return reply({ ...fields, ...(url === undefined ? {} : { url }) });
  };
  adopted = false;
  if (tabGone) return reply(fail("the tab is gone", "tab_gone"));
  const isAction = !READ_ONLY.has(name);
  acting = isAction;
  try {
    const tab = await chrome.tabs.get(agentTabId);
    const origin = originOf(tab.url);
    if (isForbiddenUrl(tab.url)) return await withUrl(fail(FORBIDDEN_MSG));
    if (!origin) return await withUrl(fail("this page can't be used by the agent"));
    if (!(await isGranted(origin))) {
      const answer = await askPermission(origin);
      if (!answer || !(await isGranted(origin))) {
        return await withUrl(fail("permission denied for " + origin));
      }
    }
    await ensureInjected(agentTabId);

    let result;
    if (name === "go_back") {
      await goBack();
    } else if (name === "go_to") {
      if (!startDecision(msg.url).ok) return await withUrl(fail("that address can't be opened"));
      await chrome.tabs.update(agentTabId, { url: msg.url });
    } else if (PAGE_ARGS[name]) {
      const args = PAGE_ARGS[name](msg);
      if (name === "click") {
        await callPage(agentTabId, "highlight", [msg.id, HIGHLIGHT_MS]);
        await sleep(HIGHLIGHT_MS);
      }
      result = await callPage(agentTabId, name, args);
      if (result && result.ok === false) {
        const error = typeof result.error === "string" ? result.error : "action failed";
        if (isAction) await settle(agentTabId);
        return await withUrl(fail(error));
      }
    } else {
      return await withUrl(fail("unknown command " + name, "page"));
    }
    if (isAction) {
      await settle(agentTabId);
      try { await ensureInjected(agentTabId); } catch { /* next command re-injects */ }
    }
    if (tabGone) return reply(fail("the tab is gone", "tab_gone"));
    return await withUrl(isAction && result === undefined ? { ok: true } : { ok: true, result });
  } catch (e) {
    if (tabGone) return reply(fail("the tab is gone", "tab_gone"));
    return await withUrl(fail("the browser action failed", "page"));
  } finally {
    acting = false;
  }
}

// ---- tab events ------------------------------------------------------------

function onTabCreated(tab) {
  if (shouldAdoptTab({ acting, openerTabId: tab.openerTabId, agentTabId })) {
    agentTabId = tab.id;
    adopted = true;
  }
}

function onTabRemoved(tabId) {
  if (tabId === agentTabId) tabGone = true;
}

function onTabUpdated(tabId) {
  if (tabId === agentTabId) lastTabEvent = Date.now();
}

chrome.runtime.onConnect.addListener(onPanelConnect);
chrome.tabs.onCreated.addListener(onTabCreated);
chrome.tabs.onRemoved.addListener(onTabRemoved);
chrome.tabs.onUpdated.addListener(onTabUpdated);
