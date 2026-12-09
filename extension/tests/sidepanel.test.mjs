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

test("stop clears the pending prompt and posts stop", () => {
  const calls = [];
  stopRun({ post: (m) => calls.push(m), clearPrompt: () => calls.push("clear") });
  assert.deepEqual(calls, ["clear", { type: "stop" }]);
});
