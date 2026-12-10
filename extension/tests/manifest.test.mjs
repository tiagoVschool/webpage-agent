import { test } from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";

const manifest = JSON.parse(readFileSync(new URL("../manifest.json", import.meta.url), "utf8"));
const config = readFileSync(new URL("../../webpage_agent/config.py", import.meta.url), "utf8");

test("manifest key derives the EXTENSION_ID in config.py", () => {
  const hex = createHash("sha256").update(Buffer.from(manifest.key, "base64")).digest("hex").slice(0, 32);
  const id = [...hex].map((c) => String.fromCharCode(97 + parseInt(c, 16))).join("");
  const m = config.match(/^EXTENSION_ID = "([a-p]{32})"/m);
  assert.ok(m, "EXTENSION_ID not found in config.py");
  assert.equal(id, m[1]);
});

test("manifest shape", () => {
  assert.equal(manifest.manifest_version, 3);
  assert.deepEqual(manifest.permissions, ["sidePanel", "nativeMessaging", "scripting", "tabs", "storage"]);
  assert.deepEqual(manifest.optional_host_permissions, ["<all_urls>"]);
  assert.equal("host_permissions" in manifest, false);
  assert.deepEqual(manifest.background, { service_worker: "background.js", type: "module" });
  assert.equal(manifest.side_panel.default_path, "sidepanel.html");
});
