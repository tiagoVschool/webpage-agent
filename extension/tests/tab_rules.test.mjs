import { test } from "node:test";
import assert from "node:assert/strict";
import { shouldAdoptTab, goBackTarget, settleDone } from "../lib/tab_rules.js";

test("shouldAdoptTab only for the agent's own action's opener", () => {
  assert.equal(shouldAdoptTab({ acting: true, openerTabId: 5, agentTabId: 5 }), true);
  assert.equal(shouldAdoptTab({ acting: true, openerTabId: 6, agentTabId: 5 }), false);
  assert.equal(shouldAdoptTab({ acting: false, openerTabId: 5, agentTabId: 5 }), false);
  assert.equal(shouldAdoptTab({ acting: true, openerTabId: undefined, agentTabId: 5 }), false);
});

test("goBackTarget", () => {
  assert.equal(goBackTarget({ canGoBack: true, openerTabId: 1, openerExists: true }), "history");
  assert.equal(goBackTarget({ canGoBack: false, openerTabId: 1, openerExists: true }), "opener");
  assert.equal(goBackTarget({ canGoBack: false, openerTabId: 1, openerExists: false }), "stay");
  assert.equal(goBackTarget({ canGoBack: false, openerTabId: undefined, openerExists: true }), "stay");
});

test("settleDone", () => {
  assert.equal(settleDone({ status: "complete", msSinceLastEvent: 300 }), true);
  assert.equal(settleDone({ status: "complete", msSinceLastEvent: 299 }), false);
  assert.equal(settleDone({ status: "loading", msSinceLastEvent: 5000 }), false);
  assert.equal(settleDone({ status: "complete", msSinceLastEvent: 5000, pending: true }), false); // not committed yet
});

test("settleDone with a raised quiet floor (hidden tab)", () => {
  assert.equal(settleDone({ status: "complete", msSinceLastEvent: 1099, quietMs: 1100 }), false);
  assert.equal(settleDone({ status: "complete", msSinceLastEvent: 1100, quietMs: 1100 }), true);
});
