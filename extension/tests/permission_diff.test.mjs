import { test } from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { diffPermissions, WATCHED } from "../tools/permission_diff.mjs";

const manifest = JSON.parse(readFileSync(new URL("../manifest.json", import.meta.url), "utf8"));
const tool = fileURLToPath(new URL("../tools/permission_diff.mjs", import.meta.url));
const withChanges = (changes) => ({ ...structuredClone(manifest), ...changes });
const plusCookies = () => withChanges({ permissions: [...manifest.permissions, "cookies"] });

test("no change: the real manifest against a copy of itself", () => {
  assert.deepEqual(diffPermissions(manifest, structuredClone(manifest)), []);
});

test("no change: reordered permissions or reordered object keys", () => {
  assert.deepEqual(diffPermissions(manifest, withChanges({ permissions: [...manifest.permissions].reverse() })), []);
  const a = { externally_connectable: { ids: ["x"], matches: ["https://a/*"] } };
  const b = { externally_connectable: { matches: ["https://a/*"], ids: ["x"] } };
  assert.deepEqual(diffPermissions(a, b), []);
});

test("no change: keys that grant nothing (name, version, description)", () => {
  assert.deepEqual(diffPermissions(manifest, withChanges({ name: "x", version: "9.9.9", description: "y" })), []);
});

test("added and removed permissions are listed one per line", () => {
  const head = withChanges({ permissions: [...manifest.permissions.filter((p) => p !== "tabs"), "cookies"] });
  assert.deepEqual(diffPermissions(manifest, head), ["+ permissions: cookies", "- permissions: tabs"]);
});

test("a new host_permissions key is flagged", () => {
  assert.deepEqual(diffPermissions(manifest, withChanges({ host_permissions: ["<all_urls>"] })),
    ["+ host_permissions: <all_urls>"]);
});

test("watches every key that grants access or changes who can connect", () => {
  for (const key of ["permissions", "optional_permissions", "host_permissions", "optional_host_permissions",
    "content_scripts", "externally_connectable", "web_accessible_resources", "content_security_policy", "key"]) {
    assert.ok(WATCHED.includes(key), key);
  }
});

test("every watched key is flagged when it appears", () => {
  for (const key of WATCHED) {
    const changes = diffPermissions({}, { [key]: key === "key" ? "abc" : ["x"] });
    assert.equal(changes.length, 1, key);
    assert.match(changes[0], new RegExp(`^[+~] ${key}: `), key);
  }
});

test("a changed extension key (which changes the extension ID) is flagged", () => {
  const [change] = diffPermissions(manifest, withChanges({ key: "AAAA" }));
  assert.match(change, /^~ key: /);
});

function run(base, head, ...flags) {
  const dir = mkdtempSync(join(tmpdir(), "permission-diff-"));
  try {
    const paths = [["base.json", base], ["head.json", head]].map(([name, data]) => {
      const path = join(dir, name);
      writeFileSync(path, typeof data === "string" ? data : JSON.stringify(data));
      return path;
    });
    return spawnSync(process.execPath, [tool, ...paths, ...flags],
      { encoding: "utf8", env: { ...process.env, GITHUB_STEP_SUMMARY: "" } });
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

test("CLI: exit 0 when nothing changed", () => {
  const r = run(manifest, manifest);
  assert.equal(r.status, 0);
  assert.match(r.stdout, /unchanged/);
});

test("CLI: exit 1 for an unapproved change, saying how to approve it", () => {
  const r = run(manifest, plusCookies());
  assert.equal(r.status, 1);
  assert.match(r.stdout, /\+ permissions: cookies/);
  assert.match(r.stdout, /permissions-approved/);
});

test("CLI: exit 0 for an approved change, still listing it", () => {
  const r = run(manifest, plusCookies(), "--approved");
  assert.equal(r.status, 0);
  assert.match(r.stdout, /\+ permissions: cookies/);
});

test("CLI: exit 2 for a manifest that isn't JSON", () => {
  assert.equal(run(manifest, "not json").status, 2);
});
