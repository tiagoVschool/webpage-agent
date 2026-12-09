import { test } from "node:test";
import assert from "node:assert/strict";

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
    pageResult: opts.pageResult ?? { text: "SNAP" },
    injected: true,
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
        if (inj.args && inj.args[0] === "__canGoBack") await opts.onBack?.(c);
        if (inj.args && inj.args[0] === "__canGoBack") return [{ result: opts.canGoBack ?? false }];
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
      async update(id, props) { await opts.onUpdate?.(c, id, props); c.updates.push([id, props]); if (props.url) c.tabs_[id].url = props.url; return c.tabs_[id]; },
      async goBack(id) { c.wentBack = id; },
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
  assert.deepEqual(call.args, ["snapshot", [500]]);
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
  assert.equal(r.error, "permission denied for https://shop.test");
});

test("account pages are refused without prompting", async () => {
  const c = await started({ granted: [] });
  c.tabs_[1].url = "https://shop.test/account/orders";
  sendHost(c, { type: "snapshot", id: 4, max_chars: 10 });
  await flush();
  const r = lastReply(c);
  assert.equal(r.error_kind, "action");
  assert.equal(r.error, "this page is an account or settings page; the agent may not act here");
  assert.ok(!c.panel.sent.some((m) => m.type === "permission"));
});

test("a page_tools failure becomes an action error", async () => {
  const c = await started({ pageResult: { ok: false, error: "element 3 is disabled" } });
  sendHost(c, { type: "click", id: 5, element_id: 3 });
  await flush();
  await new Promise((r) => setTimeout(r, 1200));
  const r = lastReply(c);
  const click = c.scripts.find((s) => s.args && s.args[0] === "click");
  assert.deepEqual(click.args, ["click", [3]]);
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

test("go_back with history uses chrome.tabs.goBack", async () => {
  const c = await started({ canGoBack: true });
  sendHost(c, { type: "go_back", id: 12 });
  await flush();
  await new Promise((r) => setTimeout(r, 500));
  assert.equal(c.wentBack, 1);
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
  assert.equal(r.error, "permission not granted in time for https://shop.test");
  assert.equal(c.mod.settings.permissionTimeoutMs, 50);
  c.mod.settings.permissionTimeoutMs = 25000;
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
  assert.equal(r.error, "this page is an account or settings page; the agent may not act here");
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

test("G: closing a non-current panel does not end the run", async () => {
  const c = await started();
  const p2 = c.mkPort();
  p2.name = "panel";
  p2.sender = { url: "chrome-extension://abc/sidepanel.html" };
  c.chrome.runtime.onConnect.fire(p2);
  c.panel.onDisconnect.fire(c.panel);
  assert.equal(c.native.disconnected, false);
  p2.onDisconnect.fire(p2);
  assert.equal(c.native.disconnected, true);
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
  assert.equal(r.error, "this page is an account or settings page; the agent may not act here");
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
