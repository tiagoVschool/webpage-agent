import { test } from "node:test";
import assert from "node:assert/strict";
import { formatUsage, endView, statusLine, siteLabel, askChoices, startFlow, permissionFlow, deniedMessage, createStarter, stopRun } from "../sidepanel.js";

test("formatUsage formats numbers and numeric strings", () => {
  assert.deepEqual(formatUsage("0.31", 1.27, "20"), { run: "$0.31", total: "$1.27", limit: "Limit: $20.00 in total" });
  assert.deepEqual(formatUsage(0, 0, 25), { run: "$0.00", total: "$0.00", limit: "Limit: $25.00 in total" });
  assert.equal(formatUsage(0.005, 2, 20).run, "$0.01");
});

test("endView names how a run ended", () => {
  assert.deepEqual(endView("finished"), { state: "done", text: "Done", label: "Finished" });
  for (const s of ["aborted", "stopped"]) assert.deepEqual(endView(s), { state: "ready", text: "Stopped", label: "Stopped" });
  for (const s of ["error", "run_budget", "total_budget", "step_limit", "api_error", undefined]) {
    assert.deepEqual(endView(s), { state: "fail", text: "Didn't finish", label: "Didn't finish" });
  }
});

test("statusLine: stopping, waiting, working, how the last run ended, or ready", () => {
  const ended = endView("finished");
  assert.deepEqual(statusLine({ active: true, stopping: true, waiting: true }), { state: "work", text: "Stopping…" });
  assert.deepEqual(statusLine({ active: true, waiting: true }), { state: "wait", text: "Waiting for you" });
  assert.deepEqual(statusLine({ active: true, ended }), { state: "work", text: "Working" });
  assert.deepEqual(statusLine({ active: false, ended }), { state: "done", text: "Done" });
  assert.deepEqual(statusLine({ active: false, ended: null }), { state: "ready", text: "Ready" });
});

test("siteLabel gives the host of a web address or origin, nothing for other pages", () => {
  assert.equal(siteLabel("https://open.spotify.com/search/lofi"), "open.spotify.com");
  assert.equal(siteLabel("http://127.0.0.1:8000"), "127.0.0.1");
  for (const u of ["chrome://newtab/", "about:blank", "", undefined, "not a url"]) assert.equal(siteLabel(u), "");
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

test("formatUsage leaves out an unknown limit and never shows NaN", () => {
  assert.deepEqual(formatUsage(0.31, 1.27, undefined), { run: "$0.31", total: "$1.27", limit: "" });
  assert.deepEqual(formatUsage(undefined, "x", null), { run: "—", total: "—", limit: "" });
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
    Object.assign(this, { tagName: tag.toUpperCase(), children: [], handlers: {}, attrs: {}, textContent: "", className: "", disabled: false, hidden: false, value: "" });
  }
  setAttribute(name, value) { this.attrs[name] = String(value); }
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
  const ids = {}; // every element the panel looks up, made on first use
  const byId = (id) => (ids[id] ||= new El(["start", "stop", "menu"].includes(id) ? "button" : "div"));
  const p = { ids, ports: [], requests: [] };
  p.port = () => p.ports.at(-1);
  const docHandlers = {};
  globalThis.document = {
    getElementById: byId, createElement: (tag) => new El(tag),
    addEventListener: (type, f) => (docHandlers[type] ||= []).push(f),
  };
  p.docFire = (type, e = {}) => (docHandlers[type] || []).forEach((f) => f(e));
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

const statusOf = (p) => p.ids["status-text"].textContent;

test("the status line follows the run, and the site follows the agent", async () => {
  const p = await openPanel();
  const fire = (m) => p.port().onMessage.fire(m);
  assert.equal(statusOf(p), "Ready");
  assert.equal(p.ids.site.textContent, "· shop.test");
  await startRunIn(p);
  assert.equal(statusOf(p), "Working");
  assert.equal(p.ids.status.className, "status work");
  fire({ type: "ask", id: 5, question: "Which size?", options: ["Quart", "Gallon"] });
  assert.equal(statusOf(p), "Waiting for you");
  assert.equal(p.ids.prompt.hidden, false);
  assert.equal(buttonIn(p.ids.prompt, "Quart").className, "primary"); // the first suggestion stands out
  assert.equal(buttonIn(p.ids.prompt, "Gallon").className, "");
  buttonIn(p.ids.prompt, "Quart").click();
  assert.equal(statusOf(p), "Working");
  assert.equal(p.ids.prompt.hidden, true); // answered: the card goes, the answer stays in the activity
  fire({ type: "site", origin: "https://other.test" });
  assert.equal(p.ids.site.textContent, "· other.test");
  fire({ type: "finished", status: "finished", summary: "Bought a quart." });
  assert.equal(statusOf(p), "Done");
  assert.equal(p.ids.site.textContent, "· shop.test"); // back to the tab a new run would start on
  assert.equal(p.ids["result-label"].textContent, "Finished");
  assert.equal(p.ids.result.className, "card result done");
  assert.equal(p.ids.result.hidden, false);
});

test("during a run the goal shows as text and Stop takes Start's place", async () => {
  const p = await openPanel();
  assert.equal(p.ids.activity.hidden, true); // nothing to show before the first run
  assert.equal(p.ids.hint.hidden, false);
  await startRunIn(p);
  assert.equal(p.ids.goal.hidden, true);
  assert.equal(p.ids["goal-text"].hidden, false);
  assert.equal(p.ids["goal-text"].textContent, "make a playlist");
  assert.equal(p.ids.start.hidden, true);
  assert.equal(p.ids.stop.hidden, false);
  assert.equal(p.ids.hint.hidden, true);
  assert.equal(p.ids.activity.hidden, false);
  p.ids.stop.click();
  assert.equal(statusOf(p), "Stopping…");
  p.port().onMessage.fire({ type: "finished", status: "aborted", summary: "Stopped by the user." });
  assert.equal(statusOf(p), "Stopped");
  assert.equal(p.ids["result-label"].textContent, "Stopped");
  assert.equal(p.ids.goal.hidden, false);
  assert.equal(p.ids.goal.value, "make a playlist"); // ready to run again
  assert.equal(p.ids.start.hidden, false);
  assert.equal(p.ids.stop.hidden, true);
});

test("the cost appears only in the Usage box, which the ⋯ menu opens", async () => {
  const p = await openPanel();
  await startRunIn(p);
  p.port().onMessage.fire({ type: "status", cost_usd: 0.03, total_usd: 4.34, limit_usd: 20 });
  assert.equal(p.ids["cost-run"].textContent, "$0.03");
  assert.equal(p.ids["cost-total"].textContent, "$4.34");
  assert.equal(p.ids["cost-limit"].textContent, "Limit: $20.00 in total");
  const outside = Object.entries(p.ids).filter(([id]) => !["cost-run", "cost-total", "cost-limit"].includes(id));
  assert.ok(outside.every(([, e]) => !descendants(e).some((d) => d.textContent.includes("$"))));
  assert.equal(p.ids.usage.hidden, true);
  p.ids.menu.click();
  assert.equal(p.ids.usage.hidden, false);
  assert.equal(p.ids.menu.attrs["aria-expanded"], "true");
  p.docFire("keydown", { key: "Escape" });
  assert.equal(p.ids.usage.hidden, true);
  p.ids.menu.click();
  p.docFire("click"); // a click anywhere else
  assert.equal(p.ids.usage.hidden, true);
  assert.equal(p.ids.menu.attrs["aria-expanded"], "false");
});

test("a run that ends badly says so in the status line and the result card", async () => {
  const p = await openPanel();
  await startRunIn(p);
  p.port().onMessage.fire({ type: "finished", status: "run_budget", summary: "The spending limit for this run has been reached." });
  assert.equal(statusOf(p), "Didn't finish");
  assert.equal(p.ids.status.className, "status fail");
  assert.equal(p.ids.result.className, "card result fail");
  assert.equal(p.ids.summary.textContent, "The spending limit for this run has been reached.");
});
