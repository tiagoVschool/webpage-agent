# Side panel redesign: plan

**Spec:** `docs/superpowers/specs/2026-12-13-side-panel-redesign-design.md`

**Files:** `extension/background.js`, `extension/sidepanel.html`, `extension/sidepanel.css`, `extension/sidepanel.js`, `extension/tests/background.test.mjs`, `extension/tests/sidepanel.test.mjs`, `README.md`.

## Task 1: the worker tells the panel the agent's site

- Test (background.test.mjs): after start on `https://shop.test/cart`, a command answered on `https://other.test/x` sends the panel `{type: "site", origin: "https://other.test"}` once; a second command on the same origin sends nothing more; nothing is sent for the start origin.
- Code: `let lastSite` reset to the start origin in `startRun`; in `runCommand`'s `withUrl`, when `alive()` and the url's origin differs, send it with `toPanel`.

## Task 2: panel helpers

Replace `formatCost` with:

- `formatUsage(run, total, limit) -> {run, total, limit}`: `"$0.31"`, `"$1.27"`, `"Limit: $20.00 in total"`; `"—"` for a missing number, `""` for an unknown limit.
- `endView(status) -> {state, text, label}`: `finished` → done / Done / Finished; `aborted` or `stopped` → ready / Stopped / Stopped; anything else → fail / Didn't finish / Didn't finish.
- `statusLine({active, stopping, waiting, ended}) -> {state, text}`: Stopping…, Waiting for you, Working, the ended view, or Ready.
- `siteLabel(url) -> string`: the hostname of an http(s) URL or origin, else `""`.

Tests for each in sidepanel.test.mjs.

## Task 3: markup, styles and wiring

- sidepanel.html/css per the spec. Ids kept: goal, start, stop, notice, prompt, log, summary. New: status, status-text, site, menu, usage, cost-run, cost-total, cost-limit, goal-text, hint, result, result-label, activity.
- sidepanel.js: `renderStatus()` after every state change; `setActive` swaps the goal box for the goal text and Start for Stop; prompts get a kind label, hide once answered and set "Waiting for you" while shown; `site` and `status` messages update the status line and the Usage box; `finished` fills the result card.
- Fake-DOM tests: status text through a run (Ready → Working → Waiting for you → Working → Done), the site follows `site` messages, the ⋯ menu toggles and closes on Escape, the cost appears only in the Usage box, the result card label per status. Existing tests keep passing (the fake DOM creates unknown ids on demand).

## Task 4: docs and checks

- README: the cost line sentence now points to the ⋯ menu.
- Both suites pass; the real panel is rendered in a browser with a stubbed `chrome` and checked in each state.
