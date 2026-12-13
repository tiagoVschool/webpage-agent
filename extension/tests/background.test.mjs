import { test } from "node:test";
import assert from "node:assert/strict";

const FORBIDDEN = "This is an account or settings page; the agent may not act here. "
  + "Use go_back, or wait_for_user if the user needs to do something here.";
const TIP = "Tip: keep the agent's tab visible while it works — Chrome slows down background tabs.";

function listeners() {
  const fns = [];
  return { addListener: (f) => fns.push(f), fire: (...a) => fns.map((f) => f(...a)), fns };
}

function makeChrome(opts = {}) {
  const c = {
    native: null,
    scripts: [],
    granted: new Set(opts.granted ?? ["https://shop.test"]),
    tabs_: { 1: { id: 1, url: "https://shop.test/cart", status: "complete" } },
    removedTabs: [],
    updates: [],
    discardable: [], // [tabId, autoDiscardable] in call order
    pageResult: opts.pageResult ?? { text: "SNAP" },
    injected: true,
    visibility: "visible",
    lastError: undefined,
  };
  const mkPort = () => {
    const p = {
      sent: [], disconnected: false,
      onMessage: listeners(), onDisconnect: listeners(),
      postMessage(m) { p.sent.push(m); },
      disconnect() { p.disconnected = true; },
    };
    return p;
  };
  c.mkPort = mkPort;
  c.chrome = {
    runtime: {
      onConnect: listeners(),
      connectNative(name) { c.nativeName = name; c.native = mkPort(); return c.native; },
      get lastError() { return c.lastError; },
      getURL: (p) => "chrome-extension://abc/" + p,
    },
    scripting: {
      async executeScript(inj) {
        c.scripts.push(inj);
        if (opts.scriptThrows) throw new Error("Frame was removed");
        if (inj.files) { c.injected = true; return [{ result: undefined }]; }
        if (inj.args && inj.args[0] === "__check") return [{ result: c.injected }];
        if (inj.args && inj.args[0] === "__visibility" && opts.visibilityHangs) await new Promise(() => {});
        if (inj.args && inj.args[0] === "__visibility") return [{ result: c.visibility }];
        if (inj.args && inj.args[0] === "__canGoBack") await opts.onBack?.(c);
        if (inj.args && inj.args[0] === "__canGoBack") return [{ result: opts.canGoBack ?? false }];
        if (inj.args && inj.args[0] === "__historyBack") {
          c.wentBack = inj.target.tabId;
          await opts.onHistoryBack?.(c, inj.target.tabId);
          return [{ result: undefined }];
        }
        await opts.onPageCall?.(c, inj);
        return [{ result: c.pageResult }];
      },
    },
    tabs: {
      onCreated: listeners(), onRemoved: listeners(), onUpdated: listeners(),
      async get(id) {
        if (!c.tabs_[id]) throw new Error("No tab with id " + id);
        return c.tabs_[id];
      },
      async update(id, props) {
        if (Object.keys(props).length === 1 && "autoDiscardable" in props) {
          c.discardable.push([id, props.autoDiscardable]);
          if (!c.tabs_[id]) throw new Error("No tab with id " + id);
          return c.tabs_[id];
        }
        await opts.onUpdate?.(c, id, props); c.updates.push([id, props]); if (props.url) c.tabs_[id].url = props.url; return c.tabs_[id];
      },
      async goBack(id) {
        if (opts.goBackThrows) throw new Error("Cannot find a next page in history.");
        c.wentBack = id;
        c.chromeBack = id; // Chrome's own back, which skips pages left without a real click
      },
      async remove(id) { c.removedTabs.push(id); delete c.tabs_[id]; },
    },
    sidePanel: { setPanelBehavior(o) { c.panelBehavior = o; return Promise.resolve(); } },
    permissions: { async contains(q) { return q.origins.every((o) => c.granted.has(o.replace("/*", ""))); } },
  };
  return c;
}

let n = 0;
async function load(opts) {
  const c = makeChrome(opts);
  globalThis.chrome = c.chrome;
  c.mod = await import("../background.js?" + n++);
  c.panel = c.mkPort();
  c.panel.name = "panel";
  c.panel.sender = { url: "chrome-extension://abc/sidepanel.html" };
  c.chrome.runtime.onConnect.fire(c.panel);
  return c;
}
const flush = () => new Promise((r) => setTimeout(r, 20));
const sendHost = (c, msg) => c.native.onMessage.fire(msg);
const lastReply = (c) => c.native.sent.filter((m) => m.type === "reply").at(-1);
function connectPanel(c) {
  const p = c.mkPort();
  p.name = "panel";
  p.sender = { url: "chrome-extension://abc/sidepanel.html" };
  c.chrome.runtime.onConnect.fire(p);
  return p;
}
// Fake-timer helper: advance in small steps, letting promise chains run between them.
async function advance(t, ms, step = 50) {
  for (let done = 0; done < ms; done += step) {
    t.mock.timers.tick(Math.min(step, ms - done));
    await new Promise((r) => setImmediate(r));
  }
}
const timed = async (fn) => { const t0 = Date.now(); const r = await fn(); return [r, Date.now() - t0]; };

async function started(opts) {
  const c = await load(opts);
  c.panel.onMessage.fire({ type: "start", goal: "buy it", tabId: 1, url: "https://shop.test/cart" });
  await flush();
  return c;
}

test("toolbar click opens the side panel", async () => {
  const c = await load();
  assert.deepEqual(c.panelBehavior, { openPanelOnActionClick: true });
});

test("start connects to the native host and sends start", async () => {
  const c = await started();
  assert.equal(c.nativeName, "com.webpage_agent.host");
  assert.deepEqual(c.native.sent[0], { type: "start", goal: "buy it", start_url: "https://shop.test/cart" });
});

test("snapshot command is answered with the url from chrome.tabs", async () => {
  const c = await started();
  c.tabs_[1].url = "https://shop.test/real";
  sendHost(c, { type: "snapshot", id: 7, max_chars: 500 });
  await flush();
  const r = lastReply(c);
  assert.equal(r.id, 7);
  assert.equal(r.ok, true);
  assert.deepEqual(r.result, { text: "SNAP" });
  assert.equal(r.url, "https://shop.test/real");
  const call = c.scripts.find((s) => s.func && s.args && s.args[0] === "snapshot");
  assert.equal(call.world, "ISOLATED");
  assert.deepEqual(call.args.slice(0, 2), ["snapshot", [500]]); // then the time the worker stops waiting
});

test("page_tools.js is injected into the isolated world when missing", async () => {
  const c = await started();
  c.injected = false;
  sendHost(c, { type: "pageInfo", id: 1 });
  await flush();
  const inj = c.scripts.find((s) => s.files);
  assert.deepEqual(inj.files, ["page_tools.js"]);
  assert.equal(inj.world, "ISOLATED");
});

test("the panel is told the agent's site when it changes, once per change", async () => {
  const c = await started();
  const sites = () => c.panel.sent.filter((m) => m.type === "site");
  sendHost(c, { type: "snapshot", id: 1, max_chars: 10 });
  await flush();
  assert.deepEqual(sites(), []); // still on the starting site
  c.tabs_[1].url = "https://other.test/x";
  sendHost(c, { type: "snapshot", id: 2, max_chars: 10 });
  await flush();
  c.panel.onMessage.fire({ type: "permission_result", origin: "https://other.test", granted: false });
  await flush();
  sendHost(c, { type: "snapshot", id: 3, max_chars: 10 }); // denied this run: refused without asking
  await flush();
  assert.equal(lastReply(c).id, 3);
  assert.deepEqual(sites(), [{ type: "site", origin: "https://other.test" }]);
});

test("an ungranted origin asks the panel and waits for the answer", async () => {
  const c = await started({ granted: [] });
  sendHost(c, { type: "snapshot", id: 2, max_chars: 10 });
  await flush();
  assert.deepEqual(c.panel.sent.at(-1), { type: "permission", origin: "https://shop.test" });
  assert.equal(lastReply(c), undefined);
  c.granted.add("https://shop.test");
  c.panel.onMessage.fire({ type: "permission_result", origin: "https://shop.test", granted: true });
  await flush();
  assert.equal(lastReply(c).ok, true);
});

test("a denied permission replies with an action error", async () => {
  const c = await started({ granted: [] });
  sendHost(c, { type: "snapshot", id: 3, max_chars: 10 });
  await flush();
  c.panel.onMessage.fire({ type: "permission_result", origin: "https://shop.test", granted: false });
  await flush();
  const r = lastReply(c);
  assert.equal(r.ok, false);
  assert.equal(r.error_kind, "action");
  // Ends with the advice Python passes on as is, so the model leaves instead of reading the page again.
  assert.equal(r.error, "the tab is on https://shop.test, which the user didn't allow in this run, so the agent can't read or act there. "
    + "Use go_back, or wait_for_user if the user needs to do something here.");
});

test("go_back and go_to leave a site not allowed in this run without asking or touching it", async () => {
  // Chrome still allows news.test from an earlier run; this run never approved it.
  const c = await started({ granted: ["https://shop.test", "https://news.test"] });
  c.tabs_[1].url = "https://news.test/article"; // a link took the tab here; the user denied this site
  const back = await c.mod.runCommand({ type: "go_back", id: 1 });
  assert.deepEqual([back.ok, back.url, c.chromeBack], [true, "https://shop.test/cart", undefined]);
  c.tabs_[1].url = "https://news.test/article";
  const to = await c.mod.runCommand({ type: "go_to", id: 2, url: "https://shop.test/" });
  assert.equal(to.ok, true);
  assert.deepEqual(c.updates.at(-1), [1, { url: "https://shop.test/" }]);
  assert.equal(c.scripts.length, 0);
  assert.ok(!c.panel.sent.some((m) => m.type === "permission"));
  c.tabs_[1].url = "https://news.test/article"; // reading the site is still asked about
  sendHost(c, { type: "snapshot", id: 3, max_chars: 10 });
  await flush();
  assert.deepEqual(c.panel.sent.at(-1), { type: "permission", origin: "https://news.test" });
  assert.equal(c.scripts.length, 0);
});

test("go_back from a denied site returns to the page the agent left, whatever Chrome's history skips", async () => {
  // Chrome's own back would skip the article: it navigated away without a real click.
  const c = await started({ granted: ["https://shop.test", "https://news.test"] });
  c.tabs_[1].url = "https://shop.test/item#reviews";
  assert.equal((await c.mod.runCommand({ type: "snapshot", id: 1, max_chars: 10 })).ok, true);
  c.tabs_[1].url = "https://news.test/article"; // the agent's click on a link took the tab here
  const back = await c.mod.runCommand({ type: "go_back", id: 2 });
  assert.deepEqual([back.ok, back.url], [true, "https://shop.test/item#reviews"]);
  assert.deepEqual(c.updates.at(-1), [1, { url: "https://shop.test/item#reviews" }]);
  assert.equal(c.chromeBack, undefined);
});

const NEWS_DENIED = "the tab is on https://news.test, which the user didn't allow in this run, so the agent "
  + "can't read or act there. Use go_back, or wait_for_user if the user needs to do something here.";

test("a site denied in this run is not asked about again until the next run", async () => {
  const c = await started({ granted: ["https://shop.test", "https://news.test"] }); // Chrome allowed both before
  c.tabs_[1].url = "https://news.test/article";
  sendHost(c, { type: "snapshot", id: 1, max_chars: 10 });
  await flush();
  c.panel.onMessage.fire({ type: "permission_result", origin: "https://news.test", granted: false });
  await flush();
  assert.equal(lastReply(c).error, NEWS_DENIED);
  sendHost(c, { type: "snapshot", id: 2, max_chars: 10 }); // no second prompt: the answer stands
  await flush();
  assert.deepEqual([lastReply(c).id, lastReply(c).ok, lastReply(c).error], [2, false, NEWS_DENIED]);
  assert.equal(c.panel.sent.filter((m) => m.type === "permission").length, 1);
  assert.equal(c.scripts.length, 0);
  c.panel.onMessage.fire({ type: "start", goal: "again", tabId: 1, url: "https://shop.test/cart" });
  await flush();
  c.tabs_[1].url = "https://news.test/article";
  sendHost(c, { type: "snapshot", id: 3, max_chars: 10 }); // a new run asks again
  await flush();
  assert.equal(c.panel.sent.filter((m) => m.type === "permission").length, 2);
});

test("after an action lands on a site not allowed in this run, nothing is injected there", async () => {
  const c = await started({
    granted: ["https://shop.test", "https://news.test"],
    onPageCall: (cc, inj) => { if (inj.args[0] === "click") { cc.tabs_[1].url = "https://news.test/a"; cc.injected = false; } },
  });
  const r = await c.mod.runCommand({ type: "click", id: 1, element_id: 3 });
  assert.deepEqual([r.ok, r.url], [true, "https://news.test/a"]);
  const afterClick = c.scripts.slice(c.scripts.findIndex((s) => s.args && s.args[0] === "click") + 1);
  assert.deepEqual(afterClick, []);
});

// A busy page (or one with a beforeunload handler) can hold the tab for a moment after goBack/update:
// the tab keeps its old address and reports itself loaded until the new navigation starts.
function slowToLeave(c, toUrl, ms = 800) {
  return (id) => setTimeout(() => {
    c.tabs_[id].url = toUrl;
    c.chrome.tabs.onUpdated.fire(id, { url: toUrl });
  }, ms);
}

// tabs.update({url}) whose navigation only shows after ms, as on a busy page.
function slowUpdates(c, ms = 800) {
  const update = c.chrome.tabs.update;
  c.chrome.tabs.update = async (id, props) => {
    if (!props.url) return update(id, props);
    c.updates.push([id, props]);
    slowToLeave(c, props.url, ms)(id);
    return c.tabs_[id];
  };
}

test("go_back off a site not allowed in this run waits for a page slow to let the tab leave", async (t) => {
  const c = await started();
  t.mock.timers.enable({ apis: ["setTimeout", "Date"] });
  slowUpdates(c);
  c.tabs_[1].url = "https://news.test/article";
  sendHost(c, { type: "go_back", id: 1 });
  await advance(t, 2500);
  const r = lastReply(c);
  assert.deepEqual([r.id, r.ok, r.url], [1, true, "https://shop.test/cart"]);
});

test("go_back on an allowed site waits for a page slow to let the tab leave", async (t) => {
  const c = await started({ canGoBack: true, onHistoryBack: (cc, id) => slowToLeave(cc, "https://shop.test/cart")(id) });
  t.mock.timers.enable({ apis: ["setTimeout", "Date"] });
  c.tabs_[1].url = "https://shop.test/item";
  sendHost(c, { type: "go_back", id: 2 });
  await advance(t, 2500);
  assert.deepEqual([lastReply(c).id, lastReply(c).url], [2, "https://shop.test/cart"]);
});

test("go_to waits for a page slow to let the tab leave", async (t) => {
  const c = await started();
  t.mock.timers.enable({ apis: ["setTimeout", "Date"] });
  slowUpdates(c);
  c.tabs_[1].url = "https://news.test/article";
  sendHost(c, { type: "go_to", id: 3, url: "https://shop.test/" });
  await advance(t, 2500);
  assert.deepEqual([lastReply(c).id, lastReply(c).url], [3, "https://shop.test/"]);
});

test("go_to waits even when the old page was still loading (an ad frame) as it began", async (t) => {
  const c = await started();
  t.mock.timers.enable({ apis: ["setTimeout", "Date"] });
  slowUpdates(c);
  c.tabs_[1].status = "loading";
  setTimeout(() => { c.tabs_[1].status = "complete"; c.chrome.tabs.onUpdated.fire(1, { status: "complete" }); }, 200);
  sendHost(c, { type: "go_to", id: 4, url: "https://shop.test/" });
  await advance(t, 2500);
  assert.deepEqual([lastReply(c).id, lastReply(c).url], [4, "https://shop.test/"]);
});

test("a navigation that is pending but not yet committed is waited for", async (t) => {
  // What Chrome shows while a busy page holds the tab: the new address as pendingUrl, the old one as url.
  const c = await started();
  t.mock.timers.enable({ apis: ["setTimeout", "Date"] });
  const update = c.chrome.tabs.update;
  c.chrome.tabs.update = async (id, props) => {
    if (!props.url) return update(id, props);
    c.tabs_[id].pendingUrl = props.url;
    setTimeout(() => {
      c.tabs_[id].url = props.url;
      delete c.tabs_[id].pendingUrl;
      c.chrome.tabs.onUpdated.fire(id, { url: props.url });
    }, 900);
    return c.tabs_[id];
  };
  c.tabs_[1].url = "https://news.test/article";
  sendHost(c, { type: "go_back", id: 5 });
  await advance(t, 2500);
  assert.deepEqual([lastReply(c).id, lastReply(c).url], [5, "https://shop.test/cart"]);
});

test("a late reply from the page is a page error, never success", async () => {
  const c = await started({
    onPageCall: (cc, inj) => { cc.pageResult = inj.args[0] === "click" ? { __late: true } : { text: "SNAP" }; },
  });
  const r = await c.mod.runCommand({ type: "click", id: 1, element_id: 3 });
  assert.deepEqual([r.ok, r.error_kind, r.error], [false, "page", "the browser action failed"]);
});

test("with under 1 s of the budget left, the action is not started", async (t) => {
  const c = await started({ granted: [] });
  c.mod.settings.permissionTimeoutMs = 27500;
  t.mock.timers.enable({ apis: ["setTimeout", "Date"] });
  sendHost(c, { type: "click", id: 1, element_id: 3 });
  await advance(t, 26600); // the prompt is answered late; the 600 ms highlight then leaves under 1 s
  c.granted.add("https://shop.test");
  c.panel.onMessage.fire({ type: "permission_result", origin: "https://shop.test", granted: true });
  await advance(t, 700);
  const r = lastReply(c);
  assert.deepEqual([r.id, r.ok, r.error_kind, r.error], [1, false, "page", "the page did not respond"]);
  assert.ok(!c.scripts.some((s) => s.args && s.args[0] === "click"));
});

test("a page action that starts after its time is up does nothing", async () => {
  const c = await started();
  const t0 = Date.now();
  await c.mod.runCommand({ type: "click", id: 1, element_id: 3 });
  const inj = c.scripts.find((s) => s.args && s.args[0] === "click");
  const until = inj.args[2];
  assert.ok(until > t0 && until <= Date.now() + c.mod.settings.pageTimeoutMs);
  let clicks = 0;
  globalThis.window = { __agent: { snapshot() {}, click: () => { clicks++; return { ok: true }; } } };
  const realNow = Date.now;
  try {
    Date.now = () => until; // on time: acts
    assert.deepEqual(inj.func(...inj.args), { ok: true });
    Date.now = () => until + 1; // late (the worker already said the page did not respond): does nothing
    assert.deepEqual(inj.func(...inj.args), { __late: true });
    assert.equal(clicks, 1);
  } finally {
    Date.now = realNow;
    delete globalThis.window;
  }
});

test("an action the page never answers says it may still have happened", async (t) => {
  const c = await started({
    onPageCall: (cc, inj) => (inj.args[0] === "click" ? new Promise(() => {}) : undefined),
  });
  t.mock.timers.enable({ apis: ["setTimeout", "Date"] });
  sendHost(c, { type: "click", id: 1, element_id: 3 });
  await advance(t, 20700);
  const r = lastReply(c);
  assert.deepEqual([r.id, r.ok, r.error_kind, r.error],
    [1, false, "action", "the page did not respond; the action may still have happened"]);
});

test("a visibility check the page never answers costs at most 2 s of the budget", async (t) => {
  const c = await started({ visibilityHangs: true });
  t.mock.timers.enable({ apis: ["setTimeout", "Date"] });
  sendHost(c, { type: "snapshot", id: 1, max_chars: 10 });
  await advance(t, 1900);
  assert.equal(lastReply(c), undefined);
  await advance(t, 200);
  assert.deepEqual([lastReply(c).id, lastReply(c).ok], [1, true]);
});

test("account pages are refused without prompting", async () => {
  const c = await started({ granted: [] });
  c.tabs_[1].url = "https://shop.test/account/orders";
  sendHost(c, { type: "snapshot", id: 4, max_chars: 10 });
  await flush();
  const r = lastReply(c);
  assert.equal(r.error_kind, "action");
  assert.equal(r.error, FORBIDDEN);
  assert.ok(!c.panel.sent.some((m) => m.type === "permission"));
});

test("a page_tools failure becomes an action error", async () => {
  const c = await started({ pageResult: { ok: false, error: "element 3 is disabled" } });
  sendHost(c, { type: "click", id: 5, element_id: 3 });
  await flush();
  await new Promise((r) => setTimeout(r, 1200));
  const r = lastReply(c);
  const click = c.scripts.find((s) => s.args && s.args[0] === "click");
  assert.deepEqual(click.args.slice(0, 2), ["click", [3]]);
  assert.equal(r.ok, false);
  assert.equal(r.error_kind, "action");
  assert.equal(r.error, "element 3 is disabled");
  assert.equal(r.opened_new_tab, false);
});

test("an executeScript failure becomes a page error", async () => {
  const c = await started({ scriptThrows: true });
  sendHost(c, { type: "pageInfo", id: 6 });
  await flush();
  const r = lastReply(c);
  assert.equal(r.ok, false);
  assert.equal(r.error_kind, "page");
});

test("a tab opened by the agent tab during an action is adopted", async () => {
  const c = await started({
    onPageCall: (cc, inj) => {
      if (inj.args[0] === "scroll") cc.chrome.tabs.onCreated.fire({ id: 9, openerTabId: 1 });
    },
  });
  c.tabs_[9] = { id: 9, url: "https://shop.test/popup", status: "complete" };
  const r = await c.mod.runCommand({ type: "scroll", id: 8, direction: "down" });
  assert.equal(r.opened_new_tab, true);
  assert.equal(r.url, "https://shop.test/popup");
});

test("a tab opened by another tab is not adopted", async () => {
  const c = await started();
  c.tabs_[9] = { id: 9, url: "https://elsewhere.test/", status: "complete" };
  c.chrome.tabs.onCreated.fire({ id: 9, openerTabId: 5 });
  sendHost(c, { type: "pageInfo", id: 9 });
  await flush();
  assert.equal(lastReply(c).url, "https://shop.test/cart");
});

test("removing the agent tab makes the next reply tab_gone", async () => {
  const c = await started();
  c.chrome.tabs.onRemoved.fire(1);
  sendHost(c, { type: "snapshot", id: 10, max_chars: 10 });
  await flush();
  const r = lastReply(c);
  assert.equal(r.ok, false);
  assert.equal(r.error_kind, "tab_gone");
});

test("a page-side back that only gets to run late does nothing", async () => {
  const c = await started({ canGoBack: true, onHistoryBack: (cc, id) => slowToLeave(cc, "https://shop.test/a", 0)(id) });
  const t0 = Date.now();
  await c.mod.runCommand({ type: "go_back", id: 1 });
  const inj = c.scripts.find((s) => s.args && s.args[0] === "__historyBack");
  const until = inj.args[1];
  assert.ok(until > t0 && until <= Date.now() + c.mod.settings.pageTimeoutMs);
  let backs = 0;
  globalThis.history = { back: () => { backs++; } };
  const realNow = Date.now;
  try {
    Date.now = () => until; // on time: goes back
    assert.deepEqual(inj.func(...inj.args), { ok: true });
    Date.now = () => until + 1; // late (the worker already gave up on it): does nothing
    assert.deepEqual(inj.func(...inj.args), { __late: true });
    assert.equal(backs, 1);
  } finally {
    Date.now = realNow;
    delete globalThis.history;
  }
});

test("a page-side back the page never answers says it may still have happened", async (t) => {
  const c = await started({ canGoBack: true, onHistoryBack: () => new Promise(() => {}) });
  t.mock.timers.enable({ apis: ["setTimeout", "Date"] });
  sendHost(c, { type: "go_back", id: 2 });
  await advance(t, 20500);
  const r = lastReply(c);
  assert.deepEqual([r.id, r.ok, r.error_kind, r.error],
    [2, false, "action", "the page did not respond; the action may still have happened"]);
});

test("a back that doesn't leave the page (only forward history, or just an ad frame) says so", async (t) => {
  const c = await started({ canGoBack: true }); // history.back() changes nothing here
  t.mock.timers.enable({ apis: ["setTimeout", "Date"] });
  c.tabs_[1].url = "https://shop.test/item";
  sendHost(c, { type: "go_back", id: 3 });
  await advance(t, 4500);
  const r = lastReply(c);
  assert.deepEqual([r.id, r.ok, r.error_kind, r.url], [3, false, "action", "https://shop.test/item"]);
  assert.equal(r.error, "going back didn't leave this page; it may be the first page in this tab. "
    + "go_to can open a page on the starting site");
});

test("a run started on an account page doesn't make it a page to go back to", async () => {
  const c = await load({ goBackThrows: false });
  c.tabs_[1].url = "https://shop.test/settings";
  c.panel.onMessage.fire({ type: "start", goal: "x", tabId: 1, url: "https://shop.test/settings" });
  await flush();
  c.tabs_[1].url = "https://accounts.shop.test/login";
  await c.mod.runCommand({ type: "go_back", id: 1 });
  assert.ok(!c.updates.some(([, props]) => props.url));
  assert.equal(c.chromeBack, 1);
});

test("go_back with history uses the page's own history.back(), never chrome.tabs.goBack", async () => {
  const c = await started({ canGoBack: true });
  sendHost(c, { type: "go_back", id: 12 });
  await flush();
  await new Promise((r) => setTimeout(r, 500));
  assert.equal(c.wentBack, 1);
  assert.ok(c.scripts.some((x) => x.args && x.args[0] === "__historyBack"));
  assert.equal(c.chromeBack, undefined);
  assert.deepEqual(c.removedTabs, []);
});

test("go_to updates the tab url", async () => {
  const c = await started();
  sendHost(c, { type: "go_to", id: 13, url: "https://shop.test/checkout" });
  await flush();
  await new Promise((r) => setTimeout(r, 500));
  assert.deepEqual(c.updates.at(-1), [1, { url: "https://shop.test/checkout" }]);
  assert.equal(lastReply(c).url, "https://shop.test/checkout");
});

test("host panel messages are forwarded to the panel", async () => {
  const c = await started();
  for (const m of [
    { type: "narrate", text: "hi" }, { type: "ask", id: 1, question: "q", options: [] },
    { type: "confirm", id: 2, message: "m" }, { type: "wait_for_user", id: 3, instructions: "i" },
    { type: "status", cost_usd: 1, total_usd: 2, limit_usd: 3 },
    { type: "finished", status: "done", summary: "s", cost_usd: 1, total_usd: 2 },
    { type: "error", message: "boom" },
  ]) {
    sendHost(c, m);
    assert.deepEqual(c.panel.sent.at(-1), m);
  }
});

test("panel answers and stop are forwarded to the host", async () => {
  const c = await started();
  const msgs = [
    { type: "answer", id: 1, text: "x" }, { type: "confirm_result", id: 2, allowed: true },
    { type: "user_done", id: 3 }, { type: "stop" },
  ];
  for (const m of msgs) {
    c.panel.onMessage.fire(m);
    assert.deepEqual(c.native.sent.at(-1), m);
  }
});

test("panel disconnect disconnects the native port", async () => {
  const c = await started();
  c.panel.onDisconnect.fire(c.panel);
  assert.equal(c.native.disconnected, true);
});

test("an unexpected native disconnect is reported to the panel", async () => {
  const c = await started();
  c.lastError = { message: "Native host has exited." };
  c.native.onDisconnect.fire(c.native);
  assert.deepEqual(c.panel.sent.at(-1), {
    type: "finished", status: "error", summary: "The agent stopped unexpectedly: Native host has exited.",
  });
});

test("start on a non-http tab is refused", async () => {
  const c = await load();
  c.panel.onMessage.fire({ type: "start", goal: "g", tabId: 1, url: "chrome://newtab/" });
  await flush();
  assert.equal(c.native, null);
  assert.equal(c.panel.sent.at(-1).type, "finished");
});

test("a tab created during the permission wait is not adopted", async () => {
  const c = await started({ granted: [] });
  c.tabs_[9] = { id: 9, url: "https://shop.test/popup", status: "complete" };
  sendHost(c, { type: "scroll", id: 20, direction: "down" });
  await flush();
  c.chrome.tabs.onCreated.fire({ id: 9, openerTabId: 1 });
  c.granted.add("https://shop.test");
  c.panel.onMessage.fire({ type: "permission_result", origin: "https://shop.test", granted: true });
  await flush();
  await new Promise((r) => setTimeout(r, 400));
  const r = lastReply(c);
  assert.equal(r.opened_new_tab, false);
  assert.equal(r.url, "https://shop.test/cart");
});

test("a native disconnect after finished is not reported again", async () => {
  const c = await started();
  sendHost(c, { type: "finished", status: "done", summary: "s", cost_usd: 0, total_usd: 0 });
  c.native.onDisconnect.fire(c.native);
  assert.equal(c.panel.sent.filter((m) => m.type === "finished").length, 1);
});

test("an unexpected disconnect without lastError says unknown reason", async () => {
  const c = await started();
  c.native.onDisconnect.fire(c.native);
  assert.equal(c.panel.sent.at(-1).summary, "The agent stopped unexpectedly: unknown reason");
});

test("stop during a permission wait: no page call, no reply", async () => {
  const c = await started({ granted: [] });
  sendHost(c, { type: "snapshot", id: 30, max_chars: 10 });
  await flush();
  c.panel.onMessage.fire({ type: "stop" });
  await flush();
  assert.equal(lastReply(c), undefined);
  assert.ok(!c.scripts.some((s) => s.args && s.args[0] === "snapshot"));
});

test("an overlapping command gets busy", async () => {
  const c = await started({ granted: [] });
  sendHost(c, { type: "snapshot", id: 31, max_chars: 10 });
  await flush();
  sendHost(c, { type: "pageInfo", id: 32 });
  await flush();
  const r = lastReply(c);
  assert.equal(r.id, 32);
  assert.equal(r.error_kind, "page");
  assert.equal(r.error, "busy");
});

test("the permission wait times out", async () => {
  const c = await started({ granted: [] });
  c.mod.settings.permissionTimeoutMs = 50;
  sendHost(c, { type: "snapshot", id: 33, max_chars: 10 });
  await new Promise((r) => setTimeout(r, 150));
  const r = lastReply(c);
  assert.equal(r.error_kind, "action");
  assert.equal(r.error, "the user didn't answer in time about https://shop.test, so the agent can't read or act there. "
    + "Use go_back, or wait_for_user if the user needs to do something here.");
  assert.equal(c.mod.settings.permissionTimeoutMs, 50);
  c.mod.settings.permissionTimeoutMs = 25000;
});

test("F5: an expired permission wait withdraws the panel's prompt", async () => {
  const c = await started({ granted: [] });
  c.mod.settings.permissionTimeoutMs = 50;
  sendHost(c, { type: "snapshot", id: 34, max_chars: 10 });
  await new Promise((r) => setTimeout(r, 150));
  const asks = c.panel.sent.filter((m) => m.type === "permission" || m.type === "permission_cancel");
  assert.deepEqual(asks, [
    { type: "permission", origin: "https://shop.test" },
    { type: "permission_cancel", origin: "https://shop.test" },
  ]);
});

test("F5: an answered permission prompt is not withdrawn", async () => {
  const c = await started({ granted: [] });
  c.mod.settings.permissionTimeoutMs = 100;
  sendHost(c, { type: "snapshot", id: 35, max_chars: 10 });
  await flush();
  c.granted.add("https://shop.test");
  c.panel.onMessage.fire({ type: "permission_result", origin: "https://shop.test", granted: true });
  await new Promise((r) => setTimeout(r, 200));
  assert.equal(lastReply(c).ok, true);
  assert.ok(!c.panel.sent.some((m) => m.type === "permission_cancel"));
});

test("go_back from the start tab never leaves it for a foreign opener", async () => {
  const c = await started({ canGoBack: false });
  c.tabs_[1].openerTabId = 4;
  c.tabs_[4] = { id: 4, url: "https://mail.test/", status: "complete" };
  sendHost(c, { type: "go_back", id: 40 });
  await new Promise((r) => setTimeout(r, 500));
  assert.deepEqual(c.removedTabs, []);
  assert.deepEqual(c.updates, []);
  assert.equal(lastReply(c).url, "https://shop.test/cart");
});

test("a missing window.__agent is a page error, not success", async () => {
  const c = await started({ pageResult: { __missing: true } });
  sendHost(c, { type: "scroll", id: 41, direction: "down" });
  await new Promise((r) => setTimeout(r, 500));
  const r = lastReply(c);
  assert.equal(r.ok, false);
  assert.equal(r.error_kind, "page");
});

test("a non-object action result is a page error", async () => {
  const c = await started({ pageResult: "str" });
  sendHost(c, { type: "scroll", id: 42, direction: "down" });
  await new Promise((r) => setTimeout(r, 500));
  assert.equal(lastReply(c).error_kind, "page");
});

test("only the extension's own side panel page may connect", async () => {
  const c = await load();
  for (const sender of [{ url: "https://evil.test/" }, { url: "chrome-extension://abc/sidepanel.html", tab: { id: 2 } }, undefined]) {
    const p = c.mkPort();
    p.name = "panel";
    p.sender = sender;
    c.chrome.runtime.onConnect.fire(p);
    assert.equal(p.disconnected, true);
  }
});

test("go_to an account page is refused and ensureInjected is skipped for go_to", async () => {
  const c = await started();
  sendHost(c, { type: "go_to", id: 43, url: "https://shop.test/account/x" });
  await flush();
  assert.equal(lastReply(c).error_kind, "action");
  sendHost(c, { type: "go_to", id: 44, url: "https://shop.test/ok" });
  await new Promise((r) => setTimeout(r, 400));
  assert.ok(!c.scripts.some((s) => s.files));
});

test("go_to runs no injection or page script at all", async () => {
  const c = await started();
  c.injected = false;
  sendHost(c, { type: "go_to", id: 45, url: "https://shop.test/ok" });
  await new Promise((r) => setTimeout(r, 400));
  assert.equal(c.scripts.length, 0);
  assert.equal(lastReply(c).ok, true);
});

test("go_back from an adopted tab returns to its opener and closes it", async () => {
  const c = await started({
    canGoBack: false,
    onPageCall: (cc, inj) => {
      if (inj.args[0] === "scroll") cc.chrome.tabs.onCreated.fire({ id: 9, openerTabId: 1 });
    },
  });
  c.tabs_[9] = { id: 9, url: "https://shop.test/pop", status: "complete", openerTabId: 1 };
  await c.mod.runCommand({ type: "scroll", id: 50, direction: "down" });
  sendHost(c, { type: "go_back", id: 51 });
  await new Promise((r) => setTimeout(r, 500));
  assert.deepEqual(c.removedTabs, [9]);
  assert.deepEqual(c.updates.at(-1), [1, { active: true }]);
  assert.equal(lastReply(c).url, "https://shop.test/cart");
});

const gate = () => { let release; const p = new Promise((r) => { release = r; }); return { p, release }; };
async function adoptedSetup(extra = {}) {
  const c = await started({
    canGoBack: false,
    onPageCall: (cc, inj) => {
      if (inj.args[0] === "scroll") cc.chrome.tabs.onCreated.fire({ id: 9, openerTabId: 1 });
    },
    ...extra,
  });
  c.tabs_[9] = { id: 9, url: "https://shop.test/pop", status: "complete", openerTabId: 1 };
  await c.mod.runCommand({ type: "scroll", id: 50, direction: "down" });
  return c;
}

test("A: stop during go_back's wait makes no tab change", async () => {
  const g = gate();
  const c = await adoptedSetup({ onBack: () => g.p });
  sendHost(c, { type: "go_back", id: 60 });
  await flush();
  c.panel.onMessage.fire({ type: "stop" });
  g.release();
  await new Promise((r) => setTimeout(r, 100));
  assert.deepEqual(c.removedTabs, []);
  assert.deepEqual(c.updates, []);
  assert.equal(c.wentBack, undefined);
});

test("A: a new start during go_back's wait keeps the new run's tab", async () => {
  const g = gate();
  const c = await adoptedSetup({ onBack: () => g.p });
  sendHost(c, { type: "go_back", id: 61 });
  await flush();
  c.tabs_[2] = { id: 2, url: "https://shop.test/two", status: "complete" };
  c.panel.onMessage.fire({ type: "start", goal: "g", tabId: 2, url: "https://shop.test/two" });
  g.release();
  await new Promise((r) => setTimeout(r, 100));
  assert.deepEqual(c.removedTabs, []);
  assert.deepEqual(c.updates, []);
  sendHost(c, { type: "pageInfo", id: 62 });
  await flush();
  assert.equal(lastReply(c).url, "https://shop.test/two");
});

test("A: permission prompt is not posted for a superseded run", async () => {
  const g = gate();
  const c = await started({ granted: [] });
  c.chrome.permissions.contains = async (q) => { await g.p; return false; };
  sendHost(c, { type: "snapshot", id: 63, max_chars: 1 });
  await flush();
  c.panel.onMessage.fire({ type: "stop" });
  g.release();
  await flush();
  assert.ok(!c.panel.sent.some((m) => m.type === "permission"));
});

test("B: a tab opened during settle is adopted", async () => {
  const c = await started({
    onPageCall: (cc, inj) => {
      if (inj.args[0] === "scroll") setTimeout(() => cc.chrome.tabs.onCreated.fire({ id: 9, openerTabId: 1 }), 100);
    },
  });
  c.tabs_[9] = { id: 9, url: "https://shop.test/late", status: "complete" };
  const r = await c.mod.runCommand({ type: "scroll", id: 70, direction: "down" });
  assert.equal(r.opened_new_tab, true);
  assert.equal(r.url, "https://shop.test/late");
});

test("C: the page moving to an account page during the permission wait is refused", async () => {
  const c = await started({ granted: [] });
  sendHost(c, { type: "snapshot", id: 71, max_chars: 1 });
  await flush();
  c.tabs_[1].url = "https://shop.test/account/x";
  c.granted.add("https://shop.test");
  c.panel.onMessage.fire({ type: "permission_result", origin: "https://shop.test", granted: true });
  await flush();
  const r = lastReply(c);
  assert.equal(r.error_kind, "action");
  assert.equal(r.error, FORBIDDEN);
  assert.ok(!c.scripts.some((s) => s.args && s.args[0] === "snapshot"));
});

test("C: an origin change during the permission wait is refused", async () => {
  const c = await started({ granted: [] });
  sendHost(c, { type: "snapshot", id: 72, max_chars: 1 });
  await flush();
  c.tabs_[1].url = "https://other.test/";
  c.granted.add("https://shop.test");
  c.panel.onMessage.fire({ type: "permission_result", origin: "https://shop.test", granted: true });
  await flush();
  assert.equal(lastReply(c).error_kind, "action");
  assert.ok(!c.scripts.some((s) => s.args && s.args[0] === "snapshot"));
});

test("D: a command after stop is refused without a page call", async () => {
  const c = await started();
  c.panel.onMessage.fire({ type: "stop" });
  sendHost(c, { type: "snapshot", id: 73, max_chars: 1 });
  await flush();
  const r = lastReply(c);
  assert.equal(r.error_kind, "action");
  assert.equal(r.error, "the run was stopped");
  assert.equal(c.scripts.length, 0);
});

test("E: the default permission wait is 15 s", async () => {
  const c = await load();
  assert.equal(c.mod.settings.permissionTimeoutMs, 15000);
});

test("F: a stale command's finally does not clear the new run's acting flag", async () => {
  const g1 = gate();
  const g2 = gate();
  const gates = [g1, g2];
  let n = 0;
  const c = await started({
    onPageCall: (cc, inj) => { if (inj.args[0] === "scroll") return gates[n++].p; },
  });
  sendHost(c, { type: "scroll", id: 80, direction: "down" });
  await flush();
  c.panel.onMessage.fire({ type: "stop" });
  c.tabs_[2] = { id: 2, url: "https://shop.test/two", status: "complete" };
  c.tabs_[9] = { id: 9, url: "https://shop.test/pop", status: "complete" };
  c.panel.onMessage.fire({ type: "start", goal: "g", tabId: 2, url: "https://shop.test/two" });
  sendHost(c, { type: "scroll", id: 81, direction: "down" });
  await flush();
  g1.release();
  await flush();
  c.chrome.tabs.onCreated.fire({ id: 9, openerTabId: 2 });
  g2.release();
  await new Promise((r) => setTimeout(r, 500));
  const r = lastReply(c);
  assert.equal(r.id, 81);
  assert.equal(r.opened_new_tab, true);
});

test("F1: host messages go to the panel that started the run, not a later one", async () => {
  const c = await started();
  const other = connectPanel(c);
  sendHost(c, { type: "narrate", text: "hi" });
  sendHost(c, { type: "status", cost_usd: 1, total_usd: 2, limit_usd: 3 });
  assert.deepEqual(c.panel.sent.slice(-2), [
    { type: "narrate", text: "hi" }, { type: "status", cost_usd: 1, total_usd: 2, limit_usd: 3 },
  ]);
  assert.deepEqual(other.sent, []);
});

test("F1: closing another panel does not end the run; closing the starting panel does", async () => {
  const c = await started();
  const other = connectPanel(c);
  other.onDisconnect.fire(other);
  assert.equal(c.native.disconnected, false);
  sendHost(c, { type: "snapshot", id: 1, max_chars: 1 });
  await flush();
  assert.equal(lastReply(c).ok, true);
  c.panel.onDisconnect.fire(c.panel);
  assert.equal(c.native.disconnected, true);
});

test("F1: during a run, messages from another panel are ignored", async () => {
  const c = await started({ granted: [] });
  const other = connectPanel(c);
  for (const m of [{ type: "stop" }, { type: "answer", id: 1, text: "x" },
    { type: "confirm_result", id: 2, allowed: true }, { type: "user_done", id: 3 }]) {
    other.onMessage.fire(m);
  }
  assert.deepEqual(c.native.sent.map((m) => m.type), ["start"]);
  sendHost(c, { type: "snapshot", id: 4, max_chars: 1 });
  await flush();
  assert.deepEqual(c.panel.sent.at(-1), { type: "permission", origin: "https://shop.test" });
  c.granted.add("https://shop.test");
  other.onMessage.fire({ type: "permission_result", origin: "https://shop.test", granted: true });
  await flush();
  assert.equal(lastReply(c), undefined); // the other panel can't answer the prompt
  c.panel.onMessage.fire({ type: "permission_result", origin: "https://shop.test", granted: true });
  await flush();
  assert.equal(lastReply(c).ok, true); // and its stop didn't stop the run
});

test("F1: a start from another panel takes the run over and tells the old panel", async () => {
  const c = await started();
  const oldNative = c.native;
  const other = connectPanel(c);
  other.onMessage.fire({ type: "start", goal: "g2", tabId: 1, url: "https://shop.test/cart" });
  await flush();
  assert.equal(oldNative.disconnected, true);
  assert.equal(c.panel.sent.at(-1).type, "finished");
  sendHost(c, { type: "narrate", text: "new run" });
  assert.deepEqual(other.sent.at(-1), { type: "narrate", text: "new run" });
  assert.notDeepEqual(c.panel.sent.at(-1), { type: "narrate", text: "new run" });
  c.panel.onDisconnect.fire(c.panel); // the old panel closing doesn't end the new run
  assert.equal(c.native.disconnected, false);
});

test("F1: a refused start is answered on the panel that asked", async () => {
  const c = await load();
  const other = connectPanel(c);
  other.onMessage.fire({ type: "start", goal: "g", tabId: 1, url: "chrome://newtab/" });
  assert.equal(other.sent.at(-1).type, "finished");
  assert.deepEqual(c.panel.sent, []);
});

test("R3-1: a stop during go_back's update means no remove", async () => {
  const c = await adoptedSetup({
    onUpdate: (cc) => { cc.panel.onMessage.fire({ type: "stop" }); },
  });
  sendHost(c, { type: "go_back", id: 90 });
  await new Promise((r) => setTimeout(r, 200));
  assert.deepEqual(c.removedTabs, []);
});

test("R3-2: the page moving to an account route during the highlight wait is refused", async () => {
  const c = await started({
    onPageCall: (cc, inj) => {
      if (inj.args[0] === "highlight") setTimeout(() => { cc.tabs_[1].url = "https://shop.test/account/x"; }, 100);
    },
  });
  sendHost(c, { type: "click", id: 91, element_id: 3 });
  await new Promise((r) => setTimeout(r, 1000));
  const r = lastReply(c);
  assert.equal(r.error_kind, "action");
  assert.equal(r.error, FORBIDDEN);
  assert.ok(!c.scripts.some((x) => x.args && x.args[0] === "click"));
});

test("R3-3: a tab adopted after settle is settled before the reply", async () => {
  const c = await started({
    onPageCall: (cc, inj) => {
      if (inj.args[0] !== "scroll") return;
      setTimeout(() => cc.chrome.tabs.onCreated.fire({ id: 9, openerTabId: 1 }), 100);
      setTimeout(() => { cc.tabs_[9].url = "https://shop.test/loaded"; cc.tabs_[9].status = "complete"; }, 500);
    },
  });
  c.tabs_[9] = { id: 9, url: "https://shop.test/blank", status: "loading" };
  const r = await c.mod.runCommand({ type: "scroll", id: 92, direction: "down" });
  assert.equal(r.opened_new_tab, true);
  assert.equal(r.url, "https://shop.test/loaded");
});

// ---- F2: hidden agent tab -------------------------------------------------

test("F2: a hidden agent tab waits 1100 ms of quiet, and the tip is sent once per run", async () => {
  const c = await started();
  c.tabs_[1].active = false;
  const [r1, ms1] = await timed(() => c.mod.runCommand({ type: "scroll", id: 1, direction: "down" }));
  assert.equal(r1.ok, true);
  assert.ok(ms1 >= 1100, `hidden tab settled after ${ms1} ms`);
  await c.mod.runCommand({ type: "scroll", id: 2, direction: "down" });
  assert.deepEqual(c.panel.sent.filter((m) => m.type === "narrate"), [{ type: "narrate", text: TIP }]);
  c.panel.onMessage.fire({ type: "start", goal: "g", tabId: 1, url: "https://shop.test/cart" });
  await flush();
  await c.mod.runCommand({ type: "snapshot", id: 3, max_chars: 1 });
  assert.equal(c.panel.sent.filter((m) => m.type === "narrate").length, 2); // once per run
});

test("F2: a visible tab keeps the 300 ms floor; a page reporting itself hidden gets 1100 ms", async () => {
  const c = await started();
  const [, visibleMs] = await timed(() => c.mod.runCommand({ type: "scroll", id: 1, direction: "down" }));
  assert.ok(visibleMs < 1000, `visible tab settled after ${visibleMs} ms`);
  assert.ok(!c.panel.sent.some((m) => m.type === "narrate"));
  c.visibility = "hidden"; // e.g. a minimised window: the tab is still its window's active tab
  const [, hiddenMs] = await timed(() => c.mod.runCommand({ type: "scroll", id: 2, direction: "down" }));
  assert.ok(hiddenMs >= 1100, `hidden page settled after ${hiddenMs} ms`);
  const check = c.scripts.find((s) => s.args && s.args[0] === "__visibility");
  assert.equal(check.world, "ISOLATED");
  assert.deepEqual(c.panel.sent.filter((m) => m.type === "narrate"), [{ type: "narrate", text: TIP }]);
});

test("F2: the run's tabs are kept from being discarded until the run finishes", async () => {
  const c = await adoptedSetup();
  assert.deepEqual(c.discardable, [[1, false], [9, false]]);
  sendHost(c, { type: "finished", status: "done", summary: "s", cost_usd: 0, total_usd: 0 });
  await flush();
  assert.deepEqual(c.discardable.slice(2).sort(), [[1, true], [9, true]]);
});

test("F2: stop restores discarding", async () => {
  const c = await started();
  c.panel.onMessage.fire({ type: "stop" });
  await flush();
  assert.deepEqual(c.discardable, [[1, false], [1, true]]);
});

test("F2: closing the panel restores discarding, and a failed update is ignored", async () => {
  const c = await started();
  delete c.tabs_[1]; // the tab is already gone: the update rejects, quietly
  c.panel.onDisconnect.fire(c.panel);
  await flush();
  assert.deepEqual(c.discardable, [[1, false], [1, true]]);
});

test("F2: an unexpected native disconnect restores discarding", async () => {
  const c = await started();
  c.native.onDisconnect.fire(c.native);
  await flush();
  assert.deepEqual(c.discardable, [[1, false], [1, true]]);
});

// ---- F3: leaving forbidden pages ------------------------------------------

test("F3: on an account page every command but go_back and go_to is refused, with advice", async () => {
  const c = await started();
  c.tabs_[1].url = "https://shop.test/account/x";
  const cmds = [
    { type: "snapshot", max_chars: 1 }, { type: "describe", element_id: 1 }, { type: "pageInfo" },
    { type: "click", element_id: 1 }, { type: "type", element_id: 1, text: "x", press_enter: false },
    { type: "select", element_id: 1, option: "a" }, { type: "scroll", direction: "down" },
  ];
  for (const [i, cmd] of cmds.entries()) {
    const r = await c.mod.runCommand({ ...cmd, id: i });
    assert.deepEqual([r.ok, r.error_kind, r.error], [false, "action", FORBIDDEN], cmd.type);
  }
  assert.equal(c.scripts.length, 0);
});

test("F3: go_back leaves an account page without touching it or asking for its origin", async () => {
  const c = await started();
  c.tabs_[1].url = "https://accounts.shop.test/login"; // an origin the user never allowed
  const r = await c.mod.runCommand({ type: "go_back", id: 1 });
  assert.deepEqual([r.ok, r.url], [true, "https://shop.test/cart"]); // the last page the agent used
  assert.deepEqual(c.updates.at(-1), [1, { url: "https://shop.test/cart" }]);
  assert.equal(c.chromeBack, undefined);
  assert.equal(c.scripts.length, 0);
  assert.ok(!c.panel.sent.some((m) => m.type === "permission"));
});

test("F3: go_back from an account page returns to the last page used even with no history", async () => {
  const c = await started({ goBackThrows: true });
  c.tabs_[1].url = "https://shop.test/settings";
  const r = await c.mod.runCommand({ type: "go_back", id: 1 });
  assert.deepEqual([r.ok, r.url], [true, "https://shop.test/cart"]);
  assert.deepEqual(c.removedTabs, []);
});

test("F3: go_back from an adopted account page returns to the last page used in that tab", async () => {
  const c = await adoptedSetup({ goBackThrows: true });
  c.tabs_[9].url = "https://accounts.shop.test/x";
  const r = await c.mod.runCommand({ type: "go_back", id: 2 });
  assert.deepEqual(c.removedTabs, []);
  assert.equal(r.url, "https://shop.test/pop");
});

test("F3: go_back from an adopted tab never used and with no history returns to its opener", async () => {
  const c = await started({
    goBackThrows: true,
    onPageCall: (cc, inj) => { if (inj.args[0] === "scroll") cc.chrome.tabs.onCreated.fire({ id: 9, openerTabId: 1 }); },
  });
  c.tabs_[9] = { id: 9, url: "https://accounts.shop.test/x", status: "complete", openerTabId: 1 };
  await c.mod.runCommand({ type: "scroll", id: 50, direction: "down" }); // opens tab 9 straight onto an account page
  const r = await c.mod.runCommand({ type: "go_back", id: 2 });
  assert.deepEqual(c.removedTabs, [9]);
  assert.equal(r.url, "https://shop.test/cart");
});

test("F3: go_to from an account page may open an ordinary page, never another account page", async () => {
  const c = await started({ granted: [] });
  c.tabs_[1].url = "https://shop.test/account/x";
  const bad = await c.mod.runCommand({ type: "go_to", id: 1, url: "https://shop.test/settings" });
  assert.deepEqual([bad.ok, bad.error_kind], [false, "action"]);
  assert.deepEqual(c.updates, []);
  const good = await c.mod.runCommand({ type: "go_to", id: 2, url: "https://shop.test/ok" });
  assert.equal(good.ok, true);
  assert.equal(good.url, "https://shop.test/ok");
  assert.deepEqual(c.updates, [[1, { url: "https://shop.test/ok" }]]);
  assert.ok(!c.panel.sent.some((m) => m.type === "permission"));
  assert.equal(c.scripts.length, 0);
});

// ---- F4: overall budget per command ---------------------------------------

test("F4: a command replies within its 28 s budget even when every wait runs long", async (t) => {
  const c = await started({ granted: [] });
  c.tabs_[1].status = "loading"; // never finishes loading
  c.tabs_[9] = { id: 9, url: "https://shop.test/new", status: "loading" };
  t.mock.timers.enable({ apis: ["setTimeout", "Date"] });
  sendHost(c, { type: "click", id: 100, element_id: 3 });
  await advance(t, 14900); // the permission prompt is answered just before it expires
  c.granted.add("https://shop.test");
  c.panel.onMessage.fire({ type: "permission_result", origin: "https://shop.test", granted: true });
  await advance(t, 1100); // highlight, click; the first settle is running
  assert.ok(c.scripts.some((s) => s.args && s.args[0] === "click"));
  c.chrome.tabs.onCreated.fire({ id: 9, openerTabId: 1 }); // opened during that settle: a second settle follows
  await advance(t, 11800); // 27.8 s after receipt
  assert.equal(lastReply(c), undefined);
  await advance(t, 300); // 28.1 s: without the budget the second settle would run to 35.5 s
  const r = lastReply(c);
  assert.deepEqual([r.id, r.ok, r.url, r.opened_new_tab], [100, true, "https://shop.test/new", true]);
});

// ---- F7: per-run origin approval ------------------------------------------

test("F7: a site Chrome already allowed is still asked about once in each run", async () => {
  const c = await started({ granted: ["https://shop.test", "https://other.test"] });
  const asks = () => c.panel.sent.filter((m) => m.type === "permission").length;
  c.tabs_[1].url = "https://other.test/page";
  sendHost(c, { type: "snapshot", id: 1, max_chars: 1 });
  await flush();
  assert.deepEqual(c.panel.sent.at(-1), { type: "permission", origin: "https://other.test" });
  assert.equal(lastReply(c), undefined);
  c.panel.onMessage.fire({ type: "permission_result", origin: "https://other.test", granted: true });
  await flush();
  assert.equal(lastReply(c).ok, true);
  sendHost(c, { type: "snapshot", id: 2, max_chars: 1 });
  await flush();
  assert.deepEqual([lastReply(c).id, lastReply(c).ok, asks()], [2, true, 1]);
  // A new run starts with only its start site approved.
  c.tabs_[1].url = "https://shop.test/cart";
  c.panel.onMessage.fire({ type: "start", goal: "g", tabId: 1, url: "https://shop.test/cart" });
  await flush();
  sendHost(c, { type: "snapshot", id: 3, max_chars: 1 });
  await flush();
  assert.deepEqual([lastReply(c).id, lastReply(c).ok, asks()], [3, true, 1]);
  c.tabs_[1].url = "https://other.test/page";
  sendHost(c, { type: "snapshot", id: 4, max_chars: 1 });
  await flush();
  assert.equal(asks(), 2);
  c.panel.onMessage.fire({ type: "stop" });
});

test("F7: Allow is re-checked with Chrome before the site is approved", async () => {
  const c = await started();
  c.tabs_[1].url = "https://other.test/page";
  sendHost(c, { type: "snapshot", id: 1, max_chars: 1 });
  await flush();
  c.panel.onMessage.fire({ type: "permission_result", origin: "https://other.test", granted: true }); // Chrome disagrees
  await flush();
  assert.equal(lastReply(c).error, "the tab is on https://other.test, which the user didn't allow in this run, so the agent can't read or act there. "
    + "Use go_back, or wait_for_user if the user needs to do something here.");
  sendHost(c, { type: "snapshot", id: 2, max_chars: 1 });
  await flush();
  assert.equal(c.panel.sent.filter((m) => m.type === "permission").length, 2);
  c.panel.onMessage.fire({ type: "stop" });
});

// ---- F8: a page element named __agent -------------------------------------

test("F8: an element with id __agent is not mistaken for page_tools", async () => {
  const c = await started();
  await c.mod.runCommand({ type: "pageInfo", id: 1 });
  const check = c.scripts.find((s) => s.args && s.args[0] === "__check");
  const call = c.scripts.find((s) => s.args && s.args[0] === "pageInfo");
  const saved = globalThis.window;
  try {
    globalThis.window = { __agent: { tagName: "DIV", id: "__agent" } }; // what <div id="__agent"> exposes
    assert.equal(check.func(...check.args), false);
    assert.deepEqual(call.func(...call.args), { __missing: true });
    globalThis.window = { __agent: { snapshot() {}, pageInfo: (...a) => ["info", a] } };
    assert.equal(check.func(...check.args), true);
    assert.deepEqual(call.func(...call.args), ["info", []]);
  } finally {
    if (saved === undefined) delete globalThis.window; else globalThis.window = saved;
  }
});

// ---- F9: page calls time out ----------------------------------------------

test("F9: a page that never answers gets a page error after 20 s, and the worker is free again", async (t) => {
  const c = await started({
    onPageCall: (cc, inj) => (inj.args[0] === "snapshot" ? new Promise(() => {}) : undefined),
  });
  t.mock.timers.enable({ apis: ["setTimeout", "Date"] });
  sendHost(c, { type: "snapshot", id: 1, max_chars: 1 });
  await advance(t, 19900);
  assert.equal(lastReply(c), undefined);
  await advance(t, 200);
  const r = lastReply(c);
  assert.deepEqual([r.id, r.ok, r.error_kind, r.error, r.url],
    [1, false, "page", "the page did not respond", "https://shop.test/cart"]);
  sendHost(c, { type: "pageInfo", id: 2 });
  await advance(t, 100);
  assert.deepEqual([lastReply(c).id, lastReply(c).ok], [2, true]);
});

test("F9: a page timeout after stop sends nothing", async (t) => {
  const c = await started({
    onPageCall: (cc, inj) => (inj.args[0] === "snapshot" ? new Promise(() => {}) : undefined),
  });
  t.mock.timers.enable({ apis: ["setTimeout", "Date"] });
  sendHost(c, { type: "snapshot", id: 1, max_chars: 1 });
  await advance(t, 100);
  c.panel.onMessage.fire({ type: "stop" });
  await advance(t, 20100);
  assert.equal(lastReply(c), undefined);
});
