// Sets the "extension-permissions/<base branch>" commit status on a pull request's latest commit.
// Usage: node extension/tools/permission_gate.mjs OWNER/REPO PR_NUMBER
//
// Statuses belong to a commit, not a pull request, so the status name includes the base branch:
// a result against one base can't satisfy another base's branch rule.
// Runs in CI from the base branch (see .github/workflows/permissions.yml). It reads the pull
// request's manifest as data and never runs its code. It decides from the pull request's live
// state, not from the event that started it, so event order and cancelled runs can't approve
// a commit. A maintainer approves a permission change for one exact commit by commenting
// "/approve-permissions <full commit SHA>" on its own line.
import { execFileSync } from "node:child_process";
import { appendFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
import { diffPermissions } from "./permission_diff.mjs";

export const CONTEXT = "extension-permissions";
const APPROVERS = new Set(["OWNER", "MEMBER", "COLLABORATOR"]);
const FULL_SHA = /^[0-9a-f]{40}$/;

/** The first maintainer comment with a line that reads exactly "/approve-permissions <sha>". */
export function findApproval(comments, sha) {
  if (!FULL_SHA.test(sha)) throw new Error(`not a full commit SHA: ${sha}`);
  const line = new RegExp(`^/approve-permissions[ \\t]+${sha}[ \\t]*\\r?$`, "m");
  return comments.find((c) => APPROVERS.has(c.author_association) && line.test(c.body ?? "")) ?? null;
}

/** The commit status for a head commit, from its permission changes and the pull request's comments. */
export function decide(changes, sha, comments) {
  if (changes.length === 0) return { state: "success", description: "No change to what the extension may do." };
  const approval = findApproval(comments, sha);
  if (approval) {
    return { state: "success", description: `Permission change approved for this commit by ${approval.user?.login ?? "a maintainer"}.` };
  }
  return { state: "failure", description: `Permission change needs approval: comment /approve-permissions ${sha}` };
}

function runCommand(cmd, args) {
  return execFileSync(cmd, args, { encoding: "utf8", stdio: ["ignore", "pipe", "pipe"], maxBuffer: 64 * 1024 * 1024 });
}

export function main(argv, { run = runCommand, env = process.env, log = console.log } = {}) {
  const [repo, number] = argv;
  if (!/^[\w.-]+\/[\w.-]+$/.test(repo ?? "") || !/^\d+$/.test(number ?? "")) {
    log("usage: node extension/tools/permission_gate.mjs OWNER/REPO PR_NUMBER");
    return 2;
  }
  const api = (...args) => JSON.parse(run("gh", ["api", ...args]));
  const pr = api(`repos/${repo}/pulls/${number}`);
  if (pr.state !== "open") {
    log(`Pull request #${number} is ${pr.state}, so there is nothing to check.`);
    return 0;
  }
  const sha = pr.head.sha;
  if (!FULL_SHA.test(sha)) throw new Error(`unexpected head SHA: ${sha}`);
  if (typeof pr.base?.ref !== "string" || pr.base.ref === "") throw new Error("pull request has no base branch");
  const context = `${CONTEXT}/${pr.base.ref}`;

  const exists = (spec) => {
    try {
      run("git", ["cat-file", "-e", spec]);
      return true;
    } catch {
      return false;
    }
  };
  // The pull request's commits are fetched as data. Nothing from them runs.
  if (!exists(`${sha}^{commit}`)) {
    run("git", ["fetch", "--no-tags", "origin", `+refs/pull/${number}/head:refs/remotes/pull/${number}`]);
  }
  const mergeBase = run("git", ["merge-base", `refs/remotes/origin/${pr.base.ref}`, sha]).trim();
  // A missing manifest counts as empty; any other failure stops the gate before it sets a status.
  const manifest = (rev) => (exists(`${rev}:extension/manifest.json`)
    ? JSON.parse(run("git", ["show", `${rev}:extension/manifest.json`]))
    : {});
  const changes = diffPermissions(manifest(mergeBase), manifest(sha));
  const comments = api("--paginate", "--slurp", `repos/${repo}/issues/${number}/comments`).flat();
  const { state, description } = decide(changes, sha, comments);

  const target = env.GITHUB_SERVER_URL && env.GITHUB_RUN_ID
    ? ["-f", `target_url=${env.GITHUB_SERVER_URL}/${repo}/actions/runs/${env.GITHUB_RUN_ID}`]
    : [];
  run("gh", ["api", "--method", "POST", `repos/${repo}/statuses/${sha}`, "-f", `state=${state}`,
    "-f", `context=${context}`, "-f", `description=${description.slice(0, 140)}`, ...target]);

  const list = changes.length ? "\n\n```diff\n" + changes.join("\n") + "\n```" : "";
  const report = `${context}: ${state} on ${sha.slice(0, 12)}. ${description}${list}`;
  log(report);
  if (env.GITHUB_STEP_SUMMARY) appendFileSync(env.GITHUB_STEP_SUMMARY, report + "\n");
  return state === "success" ? 0 : 1;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  try {
    process.exitCode = main(process.argv.slice(2));
  } catch (err) {
    console.error(`The permission gate stopped without setting a status: ${err.message}`);
    process.exitCode = 2;
  }
}
