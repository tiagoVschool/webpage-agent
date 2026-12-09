import { test } from "node:test";
import assert from "node:assert/strict";
import {
  startDecision, originOf, needsPermission, routeHostMessage, isForbiddenUrl,
} from "../lib/run_state.js";

test("startDecision accepts http(s) only", () => {
  assert.deepEqual(startDecision("https://open.spotify.com/"), { ok: true });
  assert.deepEqual(startDecision("http://127.0.0.1:8000/"), { ok: true });
  for (const url of ["chrome://newtab/", "about:blank", "file:///x", "", undefined, "not a url"]) {
    const d = startDecision(url);
    assert.equal(d.ok, false, String(url));
    assert.equal(d.message, "Open the site you want to use in this tab, then press Start");
  }
});

test("originOf is scheme + host + port", () => {
  assert.equal(originOf("https://open.spotify.com/a/b?q=1"), "https://open.spotify.com");
  assert.equal(originOf("http://127.0.0.1:8000/cart.html"), "http://127.0.0.1:8000");
  assert.equal(originOf("https://example.com:443/x"), "https://example.com");
});

test("needsPermission: same origin granted, subdomain is not", () => {
  const granted = ["https://open.spotify.com"];
  assert.equal(needsPermission("https://open.spotify.com/x", granted), false);
  assert.equal(needsPermission("https://www.spotify.com/", granted), true);
  assert.equal(needsPermission("http://open.spotify.com/", granted), true);
  assert.equal(needsPermission("https://open.spotify.com/", []), true);
});

test("routeHostMessage", () => {
  for (const t of ["snapshot", "describe", "pageInfo", "click", "type", "select", "scroll", "go_back", "go_to"]) {
    assert.equal(routeHostMessage({ type: t }), "command", t);
  }
  for (const t of ["text", "url"]) assert.equal(routeHostMessage({ type: t }), "unknown", t); // not commands
  for (const t of ["narrate", "ask", "confirm", "wait_for_user"]) {
    assert.equal(routeHostMessage({ type: t }), "panel", t);
  }
  assert.equal(routeHostMessage({ type: "error", message: "x" }), "panel");
  assert.equal(routeHostMessage({ type: "status" }), "status");
  assert.equal(routeHostMessage({ type: "finished" }), "finished");
  assert.equal(routeHostMessage({ type: "bogus" }), "unknown");
  assert.equal(routeHostMessage({}), "unknown");
  assert.equal(routeHostMessage(null), "unknown");
});

const FORBIDDEN_CASES = [
  ["https://www.spotify.com/us/account/overview/", true],
  ["https://open.spotify.com/preferences", true],
  ["https://accounts.spotify.com/", true],
  ["https://open.spotify.com/playlist/abc", false],
  ["http://127.0.0.1:8000/cart.html", false],
  ["https://example.com/accountants", false],
  ["https://x.com/%61ccount", true],
  ["https://x.com/Account/overview", true],
  ["https://x.com/account;jsessionid=1", true],
  ["https://x.com/settings.html", true],
  ["https://x.com/account-settings", true],
  ["not a url", false],
  ["https://x.com/%61ccount%zz", true],
  ["https://x.com/%61ccount%ff", true],
  ["https://x.com/%zzaccount", false],
  ["https://x.com/x/../account", true],
  ["https://x.com/account/../x", false],
];
for (const [url, expected] of FORBIDDEN_CASES) {
  test(`isForbiddenUrl ${url}`, () => assert.equal(isForbiddenUrl(url), expected));
}
