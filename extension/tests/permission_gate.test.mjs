import { test } from "node:test";
import assert from "node:assert/strict";
import { CONTEXT, decide, findApproval, main } from "../tools/permission_gate.mjs";

const SHA = "a".repeat(40);
const OTHER = "b".repeat(40);
const BASE = "c".repeat(40);
const CHANGE = ["+ permissions: cookies"];
const byOwner = (body) => ({ author_association: "OWNER", user: { login: "maintainer" }, body });

test("no permission change: success, whatever the comments say", () => {
  assert.equal(decide([], SHA, []).state, "success");
});

test("a change nobody approved fails, and says how to approve this commit", () => {
  const d = decide(CHANGE, SHA, []);
  assert.equal(d.state, "failure");
  assert.ok(d.description.includes(`/approve-permissions ${SHA}`));
  assert.ok(d.description.length <= 140);
});

test("a maintainer's approval of this exact commit passes, on a line of its own", () => {
  const d = decide(CHANGE, SHA, [byOwner(`Checked the new permission.\r\n/approve-permissions ${SHA}\r\n`)]);
  assert.equal(d.state, "success");
  assert.match(d.description, /maintainer/);
});

test("approvals that don't count", () => {
  const cases = {
    "another commit": [byOwner(`/approve-permissions ${OTHER}`)],
    "a short SHA": [byOwner(`/approve-permissions ${SHA.slice(0, 12)}`)],
    "not on its own line": [byOwner(`please /approve-permissions ${SHA}`)],
    "extra words after it": [byOwner(`/approve-permissions ${SHA} later`)],
    "a contributor": [{ ...byOwner(`/approve-permissions ${SHA}`), author_association: "CONTRIBUTOR" }],
    "someone unrelated": [{ ...byOwner(`/approve-permissions ${SHA}`), author_association: "NONE" }],
    "an empty comment": [{ author_association: "OWNER", user: { login: "maintainer" } }],
  };
  for (const [name, comments] of Object.entries(cases)) {
    assert.equal(decide(CHANGE, SHA, comments).state, "failure", name);
  }
});

test("findApproval refuses anything but a full SHA", () => {
  assert.throws(() => findApproval([], "abc"));
  assert.throws(() => findApproval([], `${SHA}|.*`));
});

// main() with gh and git faked.
function fake({ pr = { state: "open", head: { sha: SHA }, base: { ref: "main" } }, comments = [], manifests = {},
  missing = [] } = {}) {
  const calls = [];
  const run = (cmd, args) => {
    calls.push([cmd, ...args]);
    const joined = args.join(" ");
    if (cmd === "gh" && joined === "api repos/o/r/pulls/7") return JSON.stringify(pr);
    if (cmd === "gh" && joined === "api --paginate --slurp repos/o/r/issues/7/comments") return JSON.stringify([comments]);
    if (cmd === "gh" && args[1] === "--method") return "{}";
    if (cmd === "git" && args[0] === "cat-file") {
      if (missing.includes(args[2])) throw new Error("missing");
      return "";
    }
    if (cmd === "git" && args[0] === "fetch") return "";
    if (cmd === "git" && args[0] === "merge-base") return `${BASE}\n`;
    if (cmd === "git" && args[0] === "show") return JSON.stringify(manifests[args[1].split(":")[0]]);
    throw new Error(`unexpected call: ${cmd} ${joined}`);
  };
  const posted = () => calls.filter(([cmd, , flag]) => cmd === "gh" && flag === "--method");
  return { run, calls, posted };
}
const opts = (f) => ({ run: f.run, env: {}, log: () => {} });
const before = { [BASE]: { permissions: ["tabs"] } };
const after = { ...before, [SHA]: { permissions: ["tabs", "cookies"] } };

test("main: a change nobody approved sets a failure status on the head commit", () => {
  const f = fake({ manifests: after });
  assert.equal(main(["o/r", "7"], opts(f)), 1);
  const [call] = f.posted();
  assert.ok(call.includes(`repos/o/r/statuses/${SHA}`));
  assert.ok(call.includes("state=failure"));
  assert.ok(call.includes(`context=${CONTEXT}/main`));
});

test("main: the status names the base branch, so a result against another base can't satisfy main's rule", () => {
  const f = fake({ pr: { state: "open", head: { sha: SHA }, base: { ref: "release" } }, manifests: after,
    comments: [byOwner(`/approve-permissions ${SHA}`)] });
  assert.equal(main(["o/r", "7"], opts(f)), 0);
  const [call] = f.posted();
  assert.ok(call.includes(`context=${CONTEXT}/release`));
  assert.ok(!call.includes(`context=${CONTEXT}/main`));
});

test("main: a pull request without a base branch sets no status", () => {
  const f = fake({ pr: { state: "open", head: { sha: SHA }, base: {} }, manifests: after });
  assert.throws(() => main(["o/r", "7"], opts(f)));
  assert.equal(f.posted().length, 0);
});

test("main: an approval of the head commit sets success", () => {
  const f = fake({ manifests: after, comments: [byOwner(`/approve-permissions ${SHA}`)] });
  assert.equal(main(["o/r", "7"], opts(f)), 0);
  assert.ok(f.posted()[0].includes("state=success"));
});

test("main: no permission change sets success without any approval", () => {
  const f = fake({ manifests: { [BASE]: { permissions: ["tabs"] }, [SHA]: { permissions: ["tabs"], name: "x" } } });
  assert.equal(main(["o/r", "7"], opts(f)), 0);
  assert.ok(f.posted()[0].includes("state=success"));
});

test("main: a closed pull request sets no status", () => {
  const f = fake({ pr: { state: "closed", head: { sha: SHA }, base: { ref: "main" } } });
  assert.equal(main(["o/r", "7"], opts(f)), 0);
  assert.equal(f.posted().length, 0);
});

test("main: fetches the pull request's commits only when they are missing", () => {
  const present = fake({ manifests: after });
  main(["o/r", "7"], opts(present));
  assert.equal(present.calls.some(([, sub]) => sub === "fetch"), false);
  const absent = fake({ manifests: after, missing: [`${SHA}^{commit}`] });
  main(["o/r", "7"], opts(absent));
  assert.ok(absent.calls.some((c) => c[1] === "fetch" && c.includes("+refs/pull/7/head:refs/remotes/pull/7")));
});

test("main: a deleted manifest counts as removing every permission", () => {
  const f = fake({ manifests: before, missing: [`${SHA}:extension/manifest.json`] });
  assert.equal(main(["o/r", "7"], opts(f)), 1);
  assert.ok(f.posted()[0].includes("state=failure"));
});

test("main: an unreadable manifest stops the gate before it sets any status", () => {
  const f = fake({ manifests: before }); // the head manifest exists but git show returns nothing usable
  assert.throws(() => main(["o/r", "7"], opts(f)));
  assert.equal(f.posted().length, 0);
});

test("main: bad arguments set no status", () => {
  const f = fake();
  assert.equal(main(["o/r; rm -rf /", "7"], opts(f)), 2);
  assert.equal(main(["o/r", "7x"], opts(f)), 2);
  assert.equal(f.calls.length, 0);
});
