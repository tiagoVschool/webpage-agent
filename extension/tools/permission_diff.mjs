// Flags pull requests that change what the extension may do.
// Usage: node extension/tools/permission_diff.mjs BASE_MANIFEST HEAD_MANIFEST [--approved]
// Exit 0: nothing changed, or the change is approved. Exit 1: an unapproved change. Exit 2: bad input.
import { appendFileSync, readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

// Manifest keys that widen what the extension can reach, or change who can talk to it.
export const WATCHED = [
  "permissions",
  "optional_permissions",
  "host_permissions",
  "optional_host_permissions",
  "content_scripts",
  "externally_connectable",
  "web_accessible_resources",
  "content_security_policy",
  "key",
  "oauth2",
  "declarative_net_request",
  "chrome_url_overrides",
];

const LISTS = new Set(["permissions", "optional_permissions", "host_permissions", "optional_host_permissions"]);

// JSON with object keys sorted, so reordering keys is not reported as a change.
function canonical(value) {
  if (Array.isArray(value)) return `[${value.map(canonical).join(",")}]`;
  if (value && typeof value === "object") {
    return `{${Object.keys(value).sort().map((k) => `${JSON.stringify(k)}:${canonical(value[k])}`).join(",")}}`;
  }
  return JSON.stringify(value) ?? "undefined";
}

function short(value) {
  const text = value === undefined ? "(none)" : canonical(value);
  return text.length > 80 ? `${text.slice(0, 77)}...` : text;
}

/** One line per change: "+ key: item", "- key: item" or "~ key: before -> after". */
export function diffPermissions(base, head) {
  const changes = [];
  for (const key of WATCHED) {
    const before = base?.[key];
    const after = head?.[key];
    const lists = LISTS.has(key) && [before, after].every((v) => v === undefined || Array.isArray(v));
    if (lists) {
      const was = new Set(before ?? []);
      const now = new Set(after ?? []);
      for (const item of now) if (!was.has(item)) changes.push(`+ ${key}: ${item}`);
      for (const item of was) if (!now.has(item)) changes.push(`- ${key}: ${item}`);
    } else if (canonical(before) !== canonical(after)) {
      changes.push(`~ ${key}: ${short(before)} -> ${short(after)}`);
    }
  }
  return changes;
}

export function main(argv, summaryFile = process.env.GITHUB_STEP_SUMMARY) {
  const files = argv.filter((a) => !a.startsWith("--"));
  if (files.length !== 2) {
    console.log("usage: node extension/tools/permission_diff.mjs BASE_MANIFEST HEAD_MANIFEST [--approved]");
    return 2;
  }
  let base, head;
  try {
    [base, head] = files.map((f) => JSON.parse(readFileSync(f, "utf8")));
  } catch (err) {
    console.log(`Can't read a manifest: ${err.message}`);
    return 2;
  }
  const changes = diffPermissions(base, head);
  const approved = argv.includes("--approved");
  const list = "```diff\n" + changes.join("\n") + "\n```";
  let report;
  if (changes.length === 0) {
    report = "Extension permissions are unchanged.";
  } else if (approved) {
    report = `Extension permissions changed, approved with the permissions-approved label:\n\n${list}`;
  } else {
    report = `Extension permissions changed:\n\n${list}\n\nA person has to review this. If the change is intended, ` +
      "add the label permissions-approved to the pull request, and this check runs again. " +
      "New commits remove the label, so add it again after reviewing them.";
  }
  console.log(report);
  if (summaryFile) appendFileSync(summaryFile, report + "\n");
  return changes.length > 0 && !approved ? 1 : 0;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  process.exitCode = main(process.argv.slice(2));
}
