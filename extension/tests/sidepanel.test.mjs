import { test } from "node:test";
import assert from "node:assert/strict";
import { formatCost, askChoices, startFlow, permissionFlow, deniedMessage, createStarter, stopRun } from "../sidepanel.js";

test("formatCost formats numbers and numeric strings", () => {
  assert.equal(formatCost("0.31", 1.27, "20"), "$0.31 this run · $1.27/$20.00");
  assert.equal(formatCost(0, 0, 25), "$0.00 this run · $0.00/$25.00");
  assert.equal(formatCost(0.005, 2, 20), "$0.01 this run · $2.00/$20.00");
});

test("askChoices appends Something else", () => {
  assert.deepEqual(askChoices(["20", "30"]), ["20", "30", "Something else"]);
  assert.deepEqual(askChoices([]), ["Something else"]);
  assert.deepEqual(askChoices(undefined), ["Something else"]);
});

function env({ grant = true, url = "https://shop.test/cart" } = {}) {
  const e = { requests: [], posted: [], said: [] };
  e.chrome = { permissions: { async request(q) { e.requests.push(q); return grant; } } };
  e.post = (m) => e.posted.push(m);
  e.say = (t) => e.said.push(t);
  e.tab = { id: 7, url };
  return e;
}

test("start flow requests the origin permission, then posts start", async () => {
  const e = env();
  const ok = await startFlow({ chrome: e.chrome, tab: e.tab, goal: "buy it", post: e.post, say: e.say });
  assert.equal(ok, true);
  assert.deepEqual(e.requests, [{ origins: ["https://shop.test/*"] }]);
  assert.deepEqual(e.posted, [{ type: "start", goal: "buy it", tabId: 7, url: "https://shop.test/cart" }]);
});

test("denied permission posts nothing and explains", async () => {
  const e = env({ grant: false });
  const ok = await startFlow({ chrome: e.chrome, tab: e.tab, goal: "x", post: e.post, say: e.say });
  assert.equal(ok, false);
  assert.deepEqual(e.posted, []);
  assert.deepEqual(e.said, ["Webpage Agent can't run on https://shop.test without your permission."]);
  assert.equal(deniedMessage("https://shop.test"), e.said[0]);
});

test("non-site tab or missing tab: no permission request, no start", async () => {
  for (const tab of [{ id: 1, url: "chrome://extensions" }, undefined]) {
    const e = env();
    const ok = await startFlow({ chrome: e.chrome, tab, goal: "x", post: e.post, say: e.say });
    assert.equal(ok, false);
    assert.deepEqual(e.requests, []);
    assert.deepEqual(e.posted, []);
    assert.equal(e.said.length, 1);
  }
});

test("empty goal posts nothing", async () => {
  const e = env();
  assert.equal(await startFlow({ chrome: e.chrome, tab: e.tab, goal: "   ", post: e.post, say: e.say }), false);
  assert.deepEqual(e.requests, []);
  assert.deepEqual(e.posted, []);
});

test("permission request is issued synchronously (user gesture kept)", () => {
  const e = env();
  startFlow({ chrome: e.chrome, tab: e.tab, goal: "x", post: e.post, say: e.say });
  assert.equal(e.requests.length, 1); // before any await resolved
});

test("a throwing permission request counts as denied", async () => {
  const e = env();
  e.chrome.permissions.request = async () => { throw new Error("no gesture"); };
  assert.equal(await startFlow({ chrome: e.chrome, tab: e.tab, goal: "x", post: e.post, say: e.say }), false);
  assert.deepEqual(e.posted, []);
});

test("permission flow requests then reports the result", async () => {
  for (const grant of [true, false]) {
    const e = env({ grant });
    await permissionFlow({ chrome: e.chrome, origin: "https://shop.test", post: e.post });
    assert.deepEqual(e.requests, [{ origins: ["https://shop.test/*"] }]);
    assert.deepEqual(e.posted, [{ type: "permission_result", origin: "https://shop.test", granted: grant }]);
  }
});

test("permission flow reports denied if request throws", async () => {
  const e = env();
  e.chrome.permissions.request = async () => { throw new Error("x"); };
  await permissionFlow({ chrome: e.chrome, origin: "https://shop.test", post: e.post });
  assert.deepEqual(e.posted, [{ type: "permission_result", origin: "https://shop.test", granted: false }]);
});

test("formatCost omits the limit when it is unknown (never NaN)", () => {
  assert.equal(formatCost(0.31, 1.27, undefined), "$0.31 this run · $1.27");
  assert.ok(!formatCost(0.31, 1.27, undefined).includes("NaN"));
});

test("two rapid starts make one permission request and one start", async () => {
  const e = env();
  const busy = [];
  const start = createStarter({ chrome: e.chrome, getTab: () => e.tab, getGoal: () => "g", post: e.post, say: e.say, onBusy: (b) => busy.push(b) });
  const a = start();
  const b = start();
  await Promise.all([a, b]);
  assert.equal(e.requests.length, 1);
  assert.equal(e.posted.length, 1);
});

test("starter is usable again after a denied start", async () => {
  const e = env({ grant: false });
  const busy = [];
  const start = createStarter({ chrome: e.chrome, getTab: () => e.tab, getGoal: () => "g", post: e.post, say: e.say, onBusy: (b) => busy.push(b) });
  await start();
  assert.deepEqual(busy, [true, false]);
  await start();
  assert.equal(e.requests.length, 2);
});

test("starter stays busy after a successful start until released", async () => {
  const e = env();
  const busy = [];
  const start = createStarter({ chrome: e.chrome, getTab: () => e.tab, getGoal: () => "g", post: e.post, say: e.say, onBusy: (b) => busy.push(b) });
  await start();
  assert.deepEqual(busy, [true]);
});

const STOPPING = "Stopping — finishing the current step…";
const RECONNECTING = "The extension is reconnecting — try Start again in a moment.";

test("stop clears the pending prompt, says it is stopping, and posts stop", () => {
  const calls = [];
  stopRun({ post: (m) => calls.push(m), clearPrompt: () => calls.push("clear"), say: (t) => calls.push(t) });
  assert.deepEqual(calls, ["clear", STOPPING, { type: "stop" }]);
});

test("F12: Start while disconnected says so, requests nothing, and releases the guard", async () => {
  const e = env();
  const busy = [];
  let connected = false;
  const start = createStarter({
    chrome: e.chrome, getTab: () => e.tab, getGoal: () => "g", post: e.post, say: e.say,
    onBusy: (b) => busy.push(b), isConnected: () => connected,
  });
  assert.equal(await start(), false);
  assert.deepEqual(e.said, [RECONNECTING]);
  assert.deepEqual(e.requests, []);
  assert.deepEqual(e.posted, []);
  assert.notEqual(busy.at(-1), true);
  connected = true;
  assert.equal(await start(), true);
  assert.equal(e.posted.length, 1);
});

test("F12: a port lost during the permission prompt is caught before start is posted", async () => {
  const e = env();
  const busy = [];
  let connected = true;
  e.chrome.permissions.request = async (q) => { e.requests.push(q); connected = false; return true; };
  const start = createStarter({
    chrome: e.chrome, getTab: () => e.tab, getGoal: () => "g", post: e.post, say: e.say,
    onBusy: (b) => busy.push(b), isConnected: () => connected,
  });
  assert.equal(await start(), false);
  assert.deepEqual(e.said, [RECONNECTING]);
  assert.deepEqual(e.posted, []);
  assert.deepEqual(busy, [true, false]);
});

// ---- the real panel wiring, on a minimal fake DOM ---------------------------

function listeners() {
  const fns = [];
  return { addListener: (f) => fns.push(f), fire: (...a) => fns.map((f) => f(...a)) };
}

class El {
  constructor(tag) {
    Object.assign(this, { tagName: tag.toUpperCase(), children: [], handlers: {}, textContent: "", disabled: false, hidden: false, value: "" });
  }
  appendChild(c) { this.children.push(c); return c; }
  append(...cs) { cs.forEach((c) => this.appendChild(c)); }
  replaceChildren(...cs) { this.children = cs; }
  get lastElementChild() { return this.children.at(-1) ?? null; }
  addEventListener(type, f) { (this.handlers[type] ||= []).push(f); }
  click() { if (!this.disabled) (this.handlers.click || []).forEach((f) => f({})); }
  focus() {}
}
const descendants = (el) => [el, ...el.children.flatMap(descendants)];
const buttonsIn = (el) => descendants(el).filter((e) => e.tagName === "BUTTON");
const buttonIn = (el, label) => buttonsIn(el).find((b) => b.textContent === label);
const tick = () => new Promise((r) => setTimeout(r, 0));

let loads = 0;
async function openPanel() {
  const ids = Object.fromEntries(["goal", "start", "stop", "notice", "prompt", "log", "cost", "summary"]
    .map((id) => [id, new El(id === "start" || id === "stop" ? "button" : "div")]));
  const p = { ids, ports: [], requests: [] };
  p.port = () => p.ports.at(-1);
  globalThis.document = { getElementById: (id) => ids[id], createElement: (tag) => new El(tag) };
  globalThis.chrome = {
    runtime: {
      connect() {
        const port = { sent: [], onMessage: listeners(), onDisconnect: listeners(), postMessage(m) { port.sent.push(m); } };
        p.ports.push(port);
        return port;
      },
    },
    tabs: { query: async () => [{ id: 7, url: "https://shop.test/cart" }], onActivated: listeners(), onUpdated: listeners() },
    permissions: { request: async (q) => { p.requests.push(q); return true; } },
  };
  await import("../sidepanel.js?panel" + loads++);
  await tick(); // the active tab is looked up
  return p;
}

async function startRunIn(p) {
  p.ids.goal.value = "make a playlist";
  p.ids.start.click();
  await tick();
  assert.equal(p.port().sent.at(-1).type, "start");
}

test("F10: after Stop the panel says it is stopping until the run finishes", async () => {
  const p = await openPanel();
  await startRunIn(p);
  p.ids.stop.click();
  assert.equal(p.ids.notice.textContent, STOPPING);
  assert.equal(p.ids.stop.disabled, true);
  assert.deepEqual(p.port().sent.at(-1), { type: "stop" });
  p.port().onMessage.fire({ type: "narrate", text: "still busy" });
  assert.equal(p.ids.notice.textContent, STOPPING);
  p.port().onMessage.fire({ type: "finished", status: "stopped", summary: "Stopped by you." });
  assert.equal(p.ids.notice.textContent, "");
  assert.equal(p.ids.summary.textContent, "Stopped by you.");
  assert.equal(p.ids.start.disabled, false);
});

test("F12: Start while the panel is reconnecting tells the user and stays inactive", async () => {
  const p = await openPanel();
  p.ids.goal.value = "make a playlist";
  p.port().onDisconnect.fire();
  p.ids.start.click();
  await tick();
  assert.equal(p.ids.notice.textContent, RECONNECTING);
  assert.equal(p.ids.start.disabled, false);
  assert.equal(p.ids.goal.disabled, false);
  assert.deepEqual(p.requests, []);
  await new Promise((r) => setTimeout(r, 600)); // the panel reconnects
  assert.equal(p.ports.length, 2);
  p.ids.start.click();
  await tick();
  assert.equal(p.port().sent.at(-1).type, "start");
});

test("F5: permission_cancel withdraws that origin's prompt", async () => {
  const p = await openPanel();
  await startRunIn(p);
  p.port().onMessage.fire({ type: "permission", origin: "https://a.test" });
  const allow = buttonIn(p.ids.prompt, "Allow");
  assert.ok(allow);
  p.port().onMessage.fire({ type: "permission_cancel", origin: "https://b.test" }); // another origin: kept
  assert.equal(buttonIn(p.ids.prompt, "Allow"), allow);
  p.port().onMessage.fire({ type: "permission_cancel", origin: "https://a.test" });
  assert.deepEqual(buttonsIn(p.ids.prompt), []);
  assert.equal(allow.disabled, true);
  allow.click(); // a stale click does nothing
  assert.ok(!p.port().sent.some((m) => m.type === "permission_result"));
});

test("answered prompts stay in the log, once each, after the run ends", async () => {
  const p = await openPanel();
  await startRunIn(p);
  const fire = (m) => p.port().onMessage.fire(m);
  fire({ type: "confirm", id: 4, message: 'About to click "Remove" on page "Test". Allow?' });
  const allow = buttonIn(p.ids.prompt, "Allow");
  allow.handlers.click.forEach((f) => f({})); // a double click (both events already queued) answers once
  allow.handlers.click.forEach((f) => f({}));
  assert.equal(p.port().sent.filter((m) => m.type === "confirm_result").length, 1);
  fire({ type: "ask", id: 5, question: "Which size?", options: ["Quart"] });
  buttonIn(p.ids.prompt, "Quart").click();
  fire({ type: "ask", id: 6, question: "Which milk?", options: [] });
  const text = descendants(p.ids.prompt).find((e) => e.tagName === "INPUT");
  text.value = "  oat  ";
  text.handlers.keydown.forEach((f) => f({ key: "Enter" }));
  fire({ type: "wait_for_user", id: 7, instructions: "Sign in, then continue." });
  buttonIn(p.ids.prompt, "I'm done").click();
  fire({ type: "permission", origin: "https://a.test" });
  buttonIn(p.ids.prompt, "Deny").click();
  fire({ type: "finished", status: "done", summary: "Done." });
  assert.deepEqual(p.ids.log.children.map((li) => li.textContent), [
    'About to click "Remove" on page "Test". Allow? You chose Allow.',
    'Which size? You answered "Quart".',
    'Which milk? You answered "oat".',
    'Sign in, then continue. You clicked "I\'m done".',
    "The agent wants to continue on https://a.test — Allow? You chose Deny.",
  ]);
});

test("the log records what came of Allow on a site prompt, not just the click", async () => {
  const p = await openPanel();
  await startRunIn(p);
  const fire = (m) => p.port().onMessage.fire(m);
  const lines = () => p.ids.log.children.map((li) => li.textContent);
  globalThis.chrome.permissions.request = async () => true;
  fire({ type: "permission", origin: "https://a.test" });
  buttonIn(p.ids.prompt, "Allow").click();
  await tick();
  globalThis.chrome.permissions.request = async () => false; // the user declines Chrome's own dialog
  fire({ type: "permission", origin: "https://b.test" });
  buttonIn(p.ids.prompt, "Allow").click();
  await tick();
  let answer;
  globalThis.chrome.permissions.request = () => new Promise((r) => { answer = r; });
  fire({ type: "permission", origin: "https://c.test" });
  buttonIn(p.ids.prompt, "Allow").click();
  fire({ type: "permission_cancel", origin: "https://c.test" }); // the worker stopped waiting first
  answer(true);
  await tick();
  assert.deepEqual(lines(), [
    "The agent wants to continue on https://a.test — Allow? You chose Allow.",
    "The agent wants to continue on https://b.test — Allow? Not allowed: Chrome's permission was declined.",
    "The agent wants to continue on https://c.test — Allow? You chose Allow, but the agent had already stopped waiting.",
  ]);
});

test("F5: permission_cancel leaves another kind of prompt alone", async () => {
  const p = await openPanel();
  await startRunIn(p);
  p.port().onMessage.fire({ type: "confirm", id: 4, message: "Remove the song?" });
  p.port().onMessage.fire({ type: "permission_cancel", origin: "https://a.test" });
  assert.ok(buttonIn(p.ids.prompt, "Allow"));
  assert.ok(buttonIn(p.ids.prompt, "Deny"));
});
