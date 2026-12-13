// Service worker: relays page commands from the native host to the agent's tab, and talks to the side panel.
// The only link to the agent is the native messaging port; nothing listens on the network.
import { startDecision, originOf, routeHostMessage, isForbiddenUrl } from "./lib/run_state.js";
import { shouldAdoptTab, goBackTarget, settleDone } from "./lib/tab_rules.js";

export const NATIVE_HOST_NAME = "com.webpage_agent.host";
const SETTLE_CAP_MS = 10000;
const QUIET_MS = 300;
const HIDDEN_QUIET_MS = 1100; // Chrome runs a hidden tab's timers about once a second
const HIGHLIGHT_MS = 600;
const VISIBILITY_PROBE_MS = 2000; // a page that can't say whether it is hidden counts as visible
const MIN_ACTION_MS = 1000; // an action needs at least this much of the budget left to start
const NAV_START_MS = 3000; // how long a busy page may hold the tab before a back/go-to navigation shows
// Python passes an error ending with this on as is, instead of advising read_page (which would act here).
const LEAVE_ADVICE = "Use go_back, or wait_for_user if the user needs to do something here.";
const FORBIDDEN_MSG = "This is an account or settings page; the agent may not act here. " + LEAVE_ADVICE;
const FORBIDDEN_TARGET_MSG = "that address is an account or settings page; the agent may not open it";
const NO_ANSWER_MSG = "the page did not respond";
const LATE_ACTION_MSG = "the page did not respond; the action may still have happened";
const STAYED_MSG = "going back didn't leave this page; it may be the first page in this tab. "
  + "go_to can open a page on the starting site";
// Says where the tab is: after a click took it to a new site, the agent may think the click was blocked.
const deniedMessage = (origin) => `the tab is on ${origin}, which the user didn't allow in this run, `
  + `so the agent can't read or act there. ${LEAVE_ADVICE}`;
const HIDDEN_TIP = "Tip: keep the agent's tab visible while it works — Chrome slows down background tabs.";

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

// commandBudgetMs keeps every reply inside the host's 30 s wait; pageTimeoutMs caps one executeScript.
export const settings = { permissionTimeoutMs: 15000, commandBudgetMs: 28000, pageTimeoutMs: 20000 };

let native = null;
let runPanel = null; // the panel port that started the current run; only it steers the run
let agentTabId = null;
let startTabId = null;
let ownedTabs = new Set();
let keptTabs = new Set(); // tabs with autoDiscardable turned off for this run
let runApprovedOrigins = new Set(); // origins the user allowed in this run (Chrome keeps grants forever)
let runDeniedOrigins = new Set(); // origins the user turned down in this run: not asked about again
let lastUsedUrl = new Map(); // tabId -> the last page the agent used there in this run (where go_back returns)
let lastSite = ""; // the agent tab's origin as last told to the panel (its status line shows it)
let hiddenTipSent = false;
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
const post = (port, msg) => { try { port?.postMessage(msg); } catch { /* panel closed */ } };
const toPanel = (msg) => post(runPanel, msg);
const toHost = (msg) => { try { native?.postMessage(msg); } catch { /* host gone */ } };

// Ends the current run's claim on the worker: in-flight commands drop their work, waits are denied.
function supersede() {
  runToken++;
  const all = [...permissionWaiters.values()].flat();
  permissionWaiters.clear();
  all.forEach((resolve) => resolve(false));
}

// Best effort: Chrome may discard a background tab to save memory, which would lose the agent's page.
function setDiscardable(tabId, value) {
  try { chrome.tabs.update(tabId, { autoDiscardable: value })?.catch?.(() => {}); } catch { /* tab gone */ }
}
function keepTab(tabId) {
  keptTabs.add(tabId);
  setDiscardable(tabId, false);
}
function releaseTabs() {
  const ids = [...keptTabs];
  keptTabs.clear();
  ids.forEach((id) => setDiscardable(id, true));
}

// ---- panel -> worker -------------------------------------------------------

export function handlePanelMessage(msg, port) {
  const type = msg && msg.type;
  if (type === "start") return startRun(msg, port);
  if (runPanel && port !== runPanel) return undefined; // another panel can't steer this run
  switch (type) {
    case "stop": stopped = true; supersede(); releaseTabs(); return toHost(msg);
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

function startRun({ goal, tabId, url }, port) {
  const decision = startDecision(url);
  if (!decision.ok) {
    return post(port, { type: "finished", status: "error", summary: decision.message });
  }
  if (native && !ended && runPanel && runPanel !== port) {
    toPanel({ type: "finished", status: "stopped", summary: "A new run was started from another window." });
  }
  supersede();
  releaseTabs();
  stopped = false;
  if (native) { const old = native; native = null; try { old.disconnect(); } catch { /* already gone */ } }
  runPanel = port;
  agentTabId = tabId;
  startTabId = tabId;
  ownedTabs = new Set([tabId]);
  runApprovedOrigins = new Set([originOf(url)]);
  runDeniedOrigins = new Set();
  lastUsedUrl = new Map(isForbiddenUrl(url) ? [] : [[tabId, url]]); // never an account page to return to
  lastSite = originOf(url); // the panel already shows the starting site
  hiddenTipSent = false;
  tabGone = false;
  acting = false;
  pendingAdopt = null;
  adopted = false;
  busy = false;
  ended = false;
  keepTab(tabId);
  const host = chrome.runtime.connectNative(NATIVE_HOST_NAME);
  native = host;
  host.onMessage.addListener((m) => { if (native === host) handleHostMessage(m); });
  host.onDisconnect.addListener(() => {
    if (native !== host) return;
    native = null;
    supersede();
    releaseTabs();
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
  port.onMessage.addListener((m) => handlePanelMessage(m, port));
  port.onDisconnect.addListener(() => {
    if (port !== runPanel) return; // only the panel that started the run ends it by closing
    runPanel = null;
    const n = native;
    native = null; // so the disconnect below is not reported as unexpected
    supersede();
    releaseTabs();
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
    if (route === "finished") { ended = true; releaseTabs(); }
    toPanel(msg);
  }
}

// Resolves true/false, or "timeout" (and then withdraws the panel's prompt).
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
      toPanel({ type: "permission_cancel", origin });
      resolve("timeout");
    }, settings.permissionTimeoutMs);
    toPanel({ type: "permission", origin });
  });
}

async function isGranted(origin) {
  return chrome.permissions.contains({ origins: [origin + "/*"] });
}

const fail = (error, error_kind = "action") => ({ ok: false, error_kind, error });

class PageTimeout extends Error {}

const scriptLimit = (ms) => Math.max(0, Math.min(settings.pageTimeoutMs, ms));

// executeScript can hang (a frozen or busy page): give up after ms, or settings.pageTimeoutMs.
function runScript(injection, ms) {
  let timer;
  const timeout = new Promise((_, reject) => { timer = setTimeout(() => reject(new PageTimeout()), scriptLimit(ms)); });
  return Promise.race([chrome.scripting.executeScript(injection), timeout]).finally(() => clearTimeout(timer));
}

// The checks below run in the page, so they can't share code with this file.
async function ensureInjected(tabId, ms) {
  const [{ result }] = await runScript({
    target: { tabId }, world: "ISOLATED", args: ["__check"],
    func: () => typeof window.__agent?.snapshot === "function",
  }, ms);
  if (!result) {
    await runScript({ target: { tabId }, world: "ISOLATED", files: ["page_tools.js"] }, ms);
  }
}

// `until` is when this worker stops waiting (the page shares the machine's clock). A script that only gets
// to run after that, e.g. on a page that was frozen, does nothing: the agent was already told it failed.
function callPage(tabId, name, args, ms) {
  const until = Date.now() + scriptLimit(ms);
  return runScript({
    target: { tabId }, world: "ISOLATED", args: [name, args, until],
    func: (n, a, u) => {
      if (Date.now() > u) return { __late: true };
      return typeof window.__agent?.snapshot === "function" ? window.__agent[n](...a) : { __missing: true };
    },
  }, ms).then(([r]) => r.result);
}

// True when the page itself says it is hidden (e.g. its window is minimised). Unknown counts as visible.
async function pageHidden(tabId, ms) {
  try {
    const [{ result }] = await runScript({
      target: { tabId }, world: "ISOLATED", args: ["__visibility"],
      func: () => document.visibilityState,
    }, ms);
    return result !== "visible";
  } catch {
    return false;
  }
}

async function settle(tabId, quietMs, deadline) {
  const start = Date.now();
  const end = Math.min(start + SETTLE_CAP_MS, deadline);
  lastTabEvent = start;
  while (Date.now() < end) {
    await sleep(50);
    let t;
    try { t = await chrome.tabs.get(tabId); } catch { return; }
    const pending = !!t.pendingUrl; // a navigation that has not committed yet: the old page is still shown
    if (settleDone({ status: t.status, msSinceLastEvent: Date.now() - lastTabEvent, quietMs, pending })) return;
  }
}

// After tabs.goBack or tabs.update, a busy page (or one with a beforeunload handler) can hold the tab for a
// moment: it keeps its old address and reports itself loaded, so a settle would end on the old page. Wait,
// up to NAV_START_MS, until the tab shows the navigation: a new address, a pending one, or loading.
// The parts of a tab that show a navigation, copied (a later read must not see the same object change).
const tabState = (t) => ({ url: t.url, pendingUrl: t.pendingUrl, status: t.status });

async function navigationStarted(tabId, before, ms) {
  const end = Date.now() + Math.max(0, Math.min(NAV_START_MS, ms));
  while (Date.now() < end) {
    let t;
    try { t = await chrome.tabs.get(tabId); } catch { return; }
    // Compared with before the call: an ad frame can leave a tab "loading" all along.
    if (t.url !== before.url || (t.pendingUrl && t.pendingUrl !== before.pendingUrl)
        || (before.status !== "loading" && t.status === "loading")) return;
    await sleep(50);
  }
}

// Going back never uses chrome.tabs.goBack: like the browser's Back button, it skips every page that
// navigated without a real user click (Chrome's history manipulation intervention), and the agent's
// clicks are never real ones, so it would jump past the page the agent came from.
// - On a page the agent may use: the page's own history.back(), which Chrome doesn't skip.
// - On a page it may not touch (a site not allowed in this run, an account page): the last page the agent
//   used in this tab, by address. Only with none recorded does Chrome decide, e.g. an adopted tab with no
//   history goes back to its opener.
// sent() is called just before the page-side back is sent; returns {from} when the page itself went back,
// so the caller can tell whether it left (history.back() quietly does nothing with only forward history).
async function goBack(tabId, alive, touchPage, left, sent) {
  const tab = await chrome.tabs.get(tabId);
  const before = tabState(tab); // read now: the navigation below changes it
  if (!alive()) return;
  let canGoBack = null;
  if (touchPage) {
    [{ result: canGoBack }] = await runScript({
      target: { tabId }, world: "ISOLATED", args: ["__canGoBack"],
      func: () => history.length > 1,
    }, left());
    if (!alive()) return;
  } else {
    const lastUsed = lastUsedUrl.get(tabId);
    if (lastUsed && lastUsed !== before.url) {
      await chrome.tabs.update(tabId, { url: lastUsed });
      return await navigationStarted(tabId, before, left());
    }
    try { await chrome.tabs.goBack(tabId); } catch { canGoBack = false; } // rejects with no history
    if (canGoBack === null) return await navigationStarted(tabId, before, left());
    if (!alive()) return;
  }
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
    if (left() < MIN_ACTION_MS) throw new PageTimeout(); // nearly out of time: don't start the back
    // Runs in the page, so a busy page may only get to it late: past `until` (when this worker stops
    // waiting) it does nothing, or the agent would go back twice once it tries again.
    const until = Date.now() + scriptLimit(left());
    sent();
    await runScript({
      target: { tabId }, world: "ISOLATED", args: ["__historyBack", until],
      func: (_, u) => {
        if (Date.now() > u) return { __late: true };
        history.back();
        return { ok: true };
      },
    }, left());
    await navigationStarted(tabId, before, left());
    return { from: before.url };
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
  keepTab(pendingAdopt);
  adopted = true;
  pendingAdopt = null;
  return true;
}

// msg is the host's flat message: {type: <command>, id, ...fields}. Returns null when the run was superseded.
export async function runCommand(msg) {
  const { id, type: name } = msg;
  const deadline = Date.now() + settings.commandBudgetMs; // every wait below fits in what is left
  const left = () => deadline - Date.now();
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
    const site = url ? originOf(url) : "";
    if (alive() && site && site !== lastSite) { lastSite = site; toPanel({ type: "site", origin: site }); }
    // A page the agent just used successfully is where go_back returns from a page it may not touch.
    if (alive() && fields.ok === true && url && runApprovedOrigins.has(originOf(url)) && !isForbiddenUrl(url)) {
      lastUsedUrl.set(agentTabId, url);
    }
    return reply({ ...fields, ...(url === undefined ? {} : { url }) });
  };
  // go_back and go_to leave the page without touching it, so they may leave an account/settings page.
  const leaves = name === "go_back" || name === "go_to";
  // Returns an error reply for a page the agent may not act on, else null.
  const refuse = (tab) => {
    if (!startDecision(tab.url).ok || !originOf(tab.url)) return fail("this page can't be used by the agent");
    if (!leaves && isForbiddenUrl(tab.url)) return fail(FORBIDDEN_MSG);
    return null;
  };
  adopted = false;
  pendingAdopt = null;
  let actionSent = false; // the action's script was sent: a timeout after this may not mean it never ran
  try {
    if (tabGone) return reply(fail("the tab is gone", "tab_gone"));
    const isAction = !READ_ONLY.has(name);
    const tabId = agentTabId;
    let tab = await chrome.tabs.get(tabId);
    if (!alive()) return null;
    const origin = originOf(tab.url);
    const refused = refuse(tab);
    if (refused) return await withUrl(refused);
    // go_back and go_to leave a page without reading or changing it, so they need no access to it: on an
    // account page (only they get here) or a site not allowed in this run, they run without touching it.
    let untouched = isForbiddenUrl(tab.url);
    const approved = untouched || (runApprovedOrigins.has(origin) && (await isGranted(origin)));
    if (!alive()) return null;
    if (!approved && leaves) untouched = true;
    else if (!approved) {
      // The user's No stands for the rest of the run: the agent is told at once, with no second prompt.
      if (runDeniedOrigins.has(origin)) return await withUrl(fail(deniedMessage(origin)));
      const answer = await askPermission(origin);
      if (!alive()) return null;
      if (answer === "timeout") {
        return await withUrl(fail(`the user didn't answer in time about ${origin}, `
          + `so the agent can't read or act there. ${LEAVE_ADVICE}`));
      }
      if (!answer || !(await isGranted(origin))) {
        // Only a No is remembered (Deny, or Chrome's own dialog declined); an Allow Chrome disagrees with is asked again.
        if (answer === false) runDeniedOrigins.add(origin);
        return await withUrl(fail(deniedMessage(origin)));
      }
      if (!alive()) return null;
      runApprovedOrigins.add(origin);
      // The page may have moved during the wait: re-check against what is there now.
      tab = await chrome.tabs.get(tabId);
      if (!alive()) return null;
      const refusedNow = refuse(tab);
      if (refusedNow) return await withUrl(refusedNow);
      if (originOf(tab.url) !== origin) return await withUrl(fail("the page changed while waiting for permission"));
    }
    if (!alive()) return null;
    if (tabGone || agentTabId !== tabId) return reply(fail("the tab is gone", "tab_gone"));

    // A hidden tab runs slowly: give it longer to settle, and tell the user once per run.
    const touchesPage = !!PAGE_ARGS[name] || (name === "go_back" && !untouched);
    const hidden = tab.active === false || (touchesPage && await pageHidden(tabId, Math.min(left(), VISIBILITY_PROBE_MS)));
    if (!alive()) return null;
    if (hidden && !hiddenTipSent) { hiddenTipSent = true; toPanel({ type: "narrate", text: HIDDEN_TIP }); }
    const quietMs = hidden ? HIDDEN_QUIET_MS : QUIET_MS;
    const settleAll = async () => {
      adoptIfAlive();
      await settle(agentTabId, quietMs, deadline);
      if (adoptIfAlive()) await settle(agentTabId, quietMs, deadline); // a tab adopted late has not been waited for yet
    };

    let result;
    let back; // {from} when the page itself went back
    if (name === "go_back") {
      acting = true;
      back = await goBack(tabId, alive, !untouched, left, () => { actionSent = true; });
    } else if (name === "go_to") {
      if (!startDecision(msg.url).ok) return await withUrl(fail("that address can't be opened"));
      if (isForbiddenUrl(msg.url)) return await withUrl(fail(FORBIDDEN_TARGET_MSG));
      acting = true;
      const before = tabState(tab);
      await chrome.tabs.update(tabId, { url: msg.url });
      await navigationStarted(tabId, before, left());
    } else if (PAGE_ARGS[name]) {
      await ensureInjected(tabId, left());
      if (!alive()) return null;
      if (name === "click") {
        await callPage(tabId, "highlight", [msg.element_id, HIGHLIGHT_MS], left());
        await sleep(HIGHLIGHT_MS);
        if (!alive()) return null;
      }
      // The page (e.g. a single-page app) may have moved while we waited: check again right before acting.
      const now = await chrome.tabs.get(tabId);
      if (!alive()) return null;
      const bad = refuse(now) || (originOf(now.url) !== origin ? fail("the page changed while waiting for permission") : null);
      if (bad) return await withUrl(bad);
      // Nearly out of time: don't start the action, so a timeout never leaves it in doubt.
      if (left() < MIN_ACTION_MS) return await withUrl(fail(NO_ANSWER_MSG, "page"));
      acting = true; // stays on through the settle, so a tab opened late is still the action's
      actionSent = isAction;
      result = await callPage(tabId, name, PAGE_ARGS[name](msg), left());
      if (!alive()) return null;
      if (result && (result.__missing || result.__late)) return await withUrl(fail("the browser action failed", "page"));
      if (isAction && (typeof result !== "object" || result === null)) {
        return await withUrl(fail("the browser action failed", "page"));
      }
      if (result && result.ok === false) {
        const error = typeof result.error === "string" ? result.error : "action failed";
        await settleAll();
        if (!alive()) return null;
        return await withUrl(fail(error));
      }
    } else {
      return await withUrl(fail("unknown command " + name, "page"));
    }
    if (!alive()) return null;
    // Past the deadline the settles return at once: the reply then says what happened so far.
    if (isAction) {
      await settleAll();
      if (!alive()) return null;
      if (PAGE_ARGS[name] && left() > 0) {
        // Only where the agent may work: a site not allowed in this run, or an account page, is left alone.
        let now;
        try { now = await chrome.tabs.get(agentTabId); } catch { /* gone: the next command says so */ }
        if (!alive()) return null;
        if (now && runApprovedOrigins.has(originOf(now.url)) && !isForbiddenUrl(now.url)) {
          try { await ensureInjected(agentTabId, left()); } catch { /* next command re-injects */ }
        }
      }
    }
    if (!alive()) return null;
    if (tabGone) return reply(fail("the tab is gone", "tab_gone"));
    if (back) {
      let now;
      try { now = await chrome.tabs.get(agentTabId); } catch { /* gone: the next command says so */ }
      if (!alive()) return null;
      if (now && now.url === back.from && !now.pendingUrl) return await withUrl(fail(STAYED_MSG));
    }
    return await withUrl(isAction && result === undefined ? { ok: true } : { ok: true, result });
  } catch (e) {
    if (!alive()) return null;
    if (tabGone) return reply(fail("the tab is gone", "tab_gone"));
    // Fixed text, so it may reach the model as an action error: it should check before trying again.
    if (e instanceof PageTimeout) return await withUrl(actionSent ? fail(LATE_ACTION_MSG) : fail(NO_ANSWER_MSG, "page"));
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
  keptTabs.delete(tabId);
  lastUsedUrl.delete(tabId);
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
