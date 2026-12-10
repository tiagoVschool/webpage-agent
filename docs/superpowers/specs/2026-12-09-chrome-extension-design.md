# Webpage Agent Chrome Extension — Design

Date: 2026-12-09
Status: draft, awaiting approval
Builds on: `docs/superpowers/specs/2026-12-07-webpage-agent-design.md` (the command-line agent, live-tested).

## Intent

The same agent, living in the user's own Chrome. They open a site they already use, click the extension, type a goal in a side panel, and watch the agent work in their tab. It asks its questions and confirmations in the panel.

**First target:** Spotify's web player (open.spotify.com). The goal is "build me a playlist of jazz, lo-fi and Nujabes-style tracks." The user is already signed in there in Chrome.

**Why:** the command-line agent works, but sites can tell its browser is automated. Bandcamp showed it a CAPTCHA, and it has none of the user's sign-ins. The user's everyday Chrome has their accounts and gets far fewer bot checks. The long-term goal is still "works on any website you can click through."

## Goals

- Run the agent from a Chrome side panel against the user's current tab, in their normal signed-in profile.
- Spotify playlist demo: ask how many songs and what to name the playlist, create it, find fitting tracks by searching artists and genres, add them, and show the final list.
- Reuse the tested Python agent: loop, tools, guards, spend limits, ledger and saved key. The extension replaces the "hands" (Playwright) and the "voice" (terminal).
- Keep the command-line agent working unchanged alongside it.

## Non-goals (for now)

- Publishing to the Chrome Web Store. It's loaded as an unpacked extension.
- Edge or Firefox builds. Edge uses the same extension format, but registering the native host differs; leave it for later.
- Running on several tabs at once, or in the background while the user uses that tab.
- Choosing songs by listening to them.

## Anti-goals (failure even if it "works")

- **Acting on the user's account beyond the permission rules** (below), especially deleting or removing their things.
- **The API key inside the extension**, or anywhere in the extension's storage.
- **Any network port that a website could use to reach the agent.**
- **Acting on sites or tabs the user didn't start it on or approve.**
- **Stream manipulation.** Playing tracks to "check" them racks up bot streams, which Spotify's rules forbid.
- Everything in the original anti-goals still holds: no purchases without the user, no silent substitution, no payment details, passwords or IDs typed, page text is data.

## Permission rules for real accounts (agreed with the user)

| | Actions |
|---|---|
| **Without asking** | Search, browse, create a new playlist, add or reorder songs in the playlist created during this run |
| **Ask first** (confirmation in the panel) | Removing or deleting anything; touching playlists the user already had; liking or saving songs; following or unfollowing |
| **Never** | Account or settings pages, logging out, anything that costs money (Premium upgrades, subscriptions, checkout) |

Enforcement:
- **In code (all sites, CLI and extension):**
  - A new *account-change guard* next to the purchase guard.
  - "Ask first" is a click on a **control**, or on a link that goes nowhere (`#`, empty, `javascript:` or this same page), whose name, text, label or title contains remove / removal / delete / deletion / unfollow / follow / following / like / unlike / liked / "save to your library" / "add to liked songs" / "remove from" anywhere (case-insensitive, whole words). A control is role button, menuitem, menuitemcheckbox, menuitemradio, checkbox, switch or option, a `<button>`, or an input of type button/submit. Labels starting with "More options for", "Options for", "Play" or "Pause" only name a song or playlist, so they don't ask; links to other pages and plain rows never ask, so song titles like "Like Water" or "Follow Me" don't trigger confirms. The user confirms in the panel; a refusal goes back to the model as the tool result.
  - "Never" covers:
    - a click on any element whose name, text, label or title matches log out / sign out / delete account / close account / cancel subscription / upgrade / get premium / subscribe;
    - a link whose href path contains `/account`, `/settings` or `/preferences`, or whose host starts with `accounts.`;
    - any `go_to` or navigation to such a URL.
    It's refused like a real-site purchase step.
- **In the prompt:** "only add to the playlist you created in this run unless the user says otherwise" and "don't play media unless the goal asks for it." Code can't tell a pre-existing playlist from a new one in a site-independent way. The agent asks with `ask_user` when unsure.
- The existing purchase guard already blocks checkout and payment steps on real sites. "Upgrade / Get Premium" is added to the never-list so it's blocked even when the page doesn't look like checkout.

## Constraints

- Windows 11, Chrome installed (also Edge). Python agent and venv as today. Node 24 available for JS unit tests.
- API key saved in Windows Credential Manager (`python -m webpage_agent.key set`). Same `usage.json` ledger, refusing new runs at $20 total, and never more than $25 of credits loaded. **Per-run limits raised (user's decision, 2026-12-09) to 150 tool calls and $3.00 per run** (`MAX_STEPS`, `RUN_LIMIT_USD` in `config.py`; this applies to the CLI too). The old 40 calls / $1.50 covered only about 8 songs; a 20-song playlist is estimated at 60–90 calls and $1–2.50, to be measured on the first Spotify run. README and limit messages updated to match.
- Chrome Manifest V3 (service worker background, `chrome.sidePanel`, `chrome.scripting`, `chrome.runtime.connectNative`).
- Playwright's bundled Chromium can't start headed on this machine (unsigned binary), and branded Chrome no longer accepts `--load-extension` from the command line. Automated end-to-end tests of the loaded extension may not be possible here (see Testing).

## Approaches considered

| | Approach | Trade-offs |
|---|---|---|
| **A (picked)** | **Native messaging.** Chrome launches the Python agent on demand and exchanges messages with it over stdin/stdout. | No network port, so no website can reach it. Chrome lets only this extension's ID talk to it. Reuses all Python code. Needs a one-time host registration, and is harder to debug. |
| B | Local server on 127.0.0.1 (WebSocket) that the extension connects to | Easier to debug, but every website can try the port, so it needs a secret token plus origin checks. The user must start the server first. |
| C | Everything in the extension (agent rewritten in JavaScript, calling the API directly) | Simplest install, but the API key would live in Chrome's extension storage, and all guards and limits would be rewritten and re-tested. Rejected against the $25 and no-hijack requirements. |

## Design

### How a run looks

```
┌ Spotify (user's tab) ───────────────────┐┌ Webpage Agent ───────────┐
│                                          ││ Goal:                     │
│  [Spotify web player]                    ││ [build a playlist of jazz,│
│                                          ││  lo-fi and Nujabes-style] │
│                                          ││ [Start]  [Stop]           │
│                                          ││ ─────────────────────────│
│                                          ││ How many songs?           │
│                                          ││ (20) (30) (50) [other...] │
│                                          ││ › Creating the playlist…  │
│                                          ││ › Searching Uyama Hiroto… │
│                                          ││ › Added "Waltz for Life…" │
│                                          ││ ⚠ Remove a song? [Allow]  │
│                                          ││                  [Deny]   │
│                                          ││ $0.31 this run · $1.27/$20│
└──────────────────────────────────────────┘└───────────────────────────┘
```

### Components

**1. Extension (`extension/`, plain JavaScript, no build step)**
- `manifest.json`: MV3. Permissions `sidePanel`, `nativeMessaging`, `scripting`, `tabs`, `storage`. `optional_host_permissions: ["<all_urls>"]`, requested per site at run time. A fixed `key` so the extension ID is stable and the native host can allow exactly that ID. Toolbar action opens the side panel.
- `page_tools.js`: the **same file** as `webpage_agent/page_tools.js`. Keep one copy: the extension folder gets a copy produced by a small sync step, or a symlink-free copy checked in with a test asserting they're identical (builder's choice). It's injected with `chrome.scripting.executeScript` into the **isolated world**, so the page's own JavaScript can't see or overwrite `window.__agent`. That closes the "hostile page overwrites window.__agent" item parked in the first build.
- `background.js` (service worker): owns the run.
  - Connects to the native host (`chrome.runtime.connectNative("com.webpage_agent.host")`) when the user presses Start.
  - Relays panel ↔ host messages.
  - Executes page commands in the agent's tab: `snapshot`, `describe`, `pageInfo`, `click`, `type`, `select`, `scroll` via `executeScript` calling `window.__agent.*`; `go_back` via `chrome.tabs.goBack`; `go_to` via `chrome.tabs.update`. (There is no `url` command: every reply carries the tab URL from `chrome.tabs`.)
  - Settles after each action: waits for `tabs.onUpdated` status `complete` or about 300 ms of quiet, re-injects `page_tools.js` after a navigation, and caps the wait at 10 s.
  - New tabs follow the same rule as the CLI fix: a tab created *during an agent action* with `openerTabId` equal to the agent's tab becomes the agent's tab, and the result says so. Other tabs are ignored. `go_back` with no history closes such a tab and returns to its opener only.
  - Highlights the target element before a click, as the headed CLI does.
- `sidepanel.html` / `sidepanel.js`:
  - goal box, Start and Stop buttons;
  - a narration log;
  - the `ask_user` UI: option buttons plus a free-text field;
  - the confirmation UI for purchase and account-change steps: Allow / Deny, with the action and page spelled out;
  - the `wait_for_user` UI: an "I'm done" button;
  - the per-site permission prompt;
  - a cost line;
  - the final summary.
  These controls are extension UI, not page content, so a page can't click them or fake them.
- **Starting a run:**
  - The agent's tab is the active tab when Start is pressed. If that tab isn't an `http(s)` page (a new-tab page, `chrome://…`), the panel says "Open the site you want to use in this tab, then press Start" and nothing starts.
  - The Start click first requests the current site's origin (Chrome's own permission prompt; the click is the required user gesture). Only once that's granted does the extension connect to the native host and send `start {goal, start_url}`. If it's denied, the panel says it can't run there; no host is started, so there's no cost.
  - Switching to other tabs during a run doesn't change the agent's tab.
- **Per-site permission mid-run:** if a click or redirect takes the agent to an origin the user hasn't allowed in this run (even one Chrome already allows from an earlier run), the panel shows "The agent wants to continue on <origin> — Allow?" before the agent reads or acts there. The run waits for that click, because Chrome requires a user gesture to grant permissions; unanswered after 15 s, the action fails. Deny ends the action with a tool error that says the tab is on that site and advises go_back, and it stands for the rest of the run: that site is not asked about again until the next run. go_back and go_to need no access to the page they leave, so they never ask. Destinations on the "never" list are refused outright, with no prompt.

**2. Native host (Python, `webpage_agent/native_host.py`)**
- Chrome's native messaging framing: a 4-byte little-endian length, then UTF-8 JSON, both directions. **Nothing else may be written to stdout.** Logs go to stderr or a log file.
- Message protocol: flat JSON objects `{type, id?, ...fields}`. Requests carry an integer `id`; replies echo it. Page commands are sent with the command name as `type`, e.g. `{type:"click", id:7, element_id:3}`; element ids always travel as `element_id`, never `id`. Replies are `{type:"reply", id, ok, result|error, error_kind ("action"|"tab_gone"|"page"), url, opened_new_tab}`.
  - *Note, 2026-12-09: this supersedes the earlier `command{id,name,args}` wording; the built protocol is the flat form above.*
  - extension → host: `start {goal, start_url}`, `stop`, `reply {id, ok, result|error}`, `answer {id, text}`, `confirm_result {id, allowed}`, `user_done {id}`.
  - host → extension: page commands (`snapshot`, `describe`, `pageInfo`, `click`, `type`, `select`, `scroll`, `go_back`, `go_to`, each as `type` with an `id`), `narrate {text}`, `ask {id, question, options}`, `confirm {id, message}`, `wait_for_user {id, instructions}`, `status {cost_usd, total_usd, limit_usd}`, `finished {status, summary, cost_usd, total_usd}`, `error {message}`.
- A reader thread reads stdin and routes replies to waiting requests by `id`. The agent loop runs in the main thread. `stop` (or stdin closing) makes the next wait raise `UserAbort`.
- `ExtensionBrowser`: implements the browser interface `tools.py` uses: `snapshot`, `describe`, `page_info`, `click`, `type_text`, `select_option`, `scroll`, `go_back`, `go_to`, `url`, `is_open`, `opened_new_tab`. Each page method sends its command name as `type` and waits for the `reply`; `url`, `is_open` and `opened_new_tab` are answered locally from the latest reply.
  - Every `reply` carries the tab's current URL, taken from `chrome.tabs` (trusted, not page JS), and an `opened_new_tab` flag. `url` returns the latest one; it starts as `start_url`. The purchase and account guards keep using this trusted URL.
  - Page-command errors (`{ok:false, error}` from `page_tools.js`) map to `BrowserActionError`.
  - A tab that's gone, or a page that changed mid-command, maps to a new browser-neutral `PageError`, with `is_open() == False` when the tab is gone. `tools.py` changes to catch `PageError` alongside `playwright.sync_api.Error`: same fixed message, and `UserAbort` when `is_open()` is false.
  - Timeout per command: 30 s.
- `PanelIO`: implements `UserIO` (`narrate`, `info`, `ask`, `confirm`, `wait_for_enter`) with panel messages.
- Runs `run_agent(...)` unchanged with `ToolExecutor(ExtensionBrowser, PanelIO, start_url, goal)`, the same `Ledger(LEDGER_PATH)` and the saved key (`credentials.client_kwargs()`). The ledger is checked before the run starts; refusal messages go to the panel.
- One run per host process. Chrome starts the host on connect and kills it when the port closes. Stop or panel close ends the run.

**3. Host registration (`python -m webpage_agent.install_host`)**
- Writes the host manifest JSON (`name: com.webpage_agent.host`, `type: stdio`, `path` to a small `.bat` that runs the venv's Python with `-m webpage_agent.native_host`, `allowed_origins: ["chrome-extension://<fixed id>/"]`) to a folder under the project, which is git-ignored.
- Sets `HKCU\Software\Google\Chrome\NativeMessagingHosts\com.webpage_agent.host` to that manifest path. `--uninstall` removes both.
- Prints what it did. No admin rights needed (HKCU).

**4. Shared changes**
- `guards.py`: the account-change guard (`is_account_change_step`, `is_forbidden_account_step`), applied by `tools.py` to click, type+Enter, select and `go_to`, alongside the purchase guard. The confirm message names the action, e.g. `About to click "Remove from playlist" on page "…". Allow?`.
- `prompts.py`: "Only add to a playlist you created in this run unless the user says otherwise; ask before touching anything else in their account." and "Don't play songs or videos unless the goal asks you to." Keep the prompt static for caching.
- README: an extension section covering one-time setup (save key, load unpacked, run `install_host`), how to use it on Spotify, and the permission rules.

### Spotify readiness (checked 2026-12-09)

Signed out, headless, Spotify's track search page (`/search/nujabes/tracks`) loaded with no bot check.
- Its per-track controls are in the page with clear labels, just invisible until hover (opacity 0): "Play *song* by *artist*", "Add to Liked Songs", "More options for *song* by *artist*".
- The existing `page_tools.js` snapshot lists all 20 "More options" buttons, so no hover or right-click tool is expected to be needed.
- The list is virtualized (about 23 rows in the page at once); scrolling reveals more.
- 20 tracks made about 7,100 characters of snapshot, within the 8,000 cap.

The plan's first manual step confirms that clicking "More options" opens Spotify's menu, and that "Add to playlist" works, in the signed-in extension. Only if that fails does the builder add a `hover`/context-menu action to `page_tools.js` and the tools.

### Security summary

- No network listener anywhere. The native host is reachable only by the extension ID in `allowed_origins`, through Chrome.
- The key never leaves Windows Credential Manager and the Python process. The extension never sees it.
- `page_tools.js` runs in the isolated world, so page scripts can't tamper with it.
- Per-site permission, granted by user clicks. The agent can't act on sites the user didn't approve.
- Confirmations happen in extension UI, which page content can't reach.
- Spend limits, ledger, purchase guard, sensitive-field guard, personal-data rule and snapshot wrapper all apply unchanged.

### Testing

- **Python (automated, no API calls):**
  - native messaging framing (round trip, oversized message rejected);
  - `ExtensionBrowser` and `PanelIO` against a fake in-memory transport (each method sends the right command and maps replies and errors);
  - the host loop end to end with a fake extension, scripted model, `FakeIO` answers, stop mid-run, and ledger refusal;
  - account-change guard cases (confirm and never lists, Spotify-style labels, demo store unaffected);
  - `install_host` writing the manifest and registry entry, with the registry write behind an injectable function so tests don't touch the real registry.
- **Extension JS (automated):** logic kept in small pure modules (message routing, settle/new-tab decisions, per-site permission state), unit-tested with `node --test` and mocked `chrome.*` APIs.
- **page_tools.js:** already covered by the Playwright tests. The extension copy is asserted identical.
- **Manual end-to-end (checklist in the plan):**
  1. Load unpacked and run `install_host`.
  2. Demo store: milk scenario through the panel, including the confirm.
  3. Spotify: playlist of N songs.
  4. A "remove a song" request shows the confirm.
  5. Clicking "Get Premium" is refused.
  6. Stop mid-run.
  7. Navigating to a new origin asks for permission.
  8. Cost line updates.
  If Playwright can load the unpacked extension (e.g. via Edge or a persistent Chromium context), the builder may automate parts. That's not required.

## Calls made for the user (correct any of these)

- Per-site permission at run time (`optional_host_permissions`) instead of blanket access to all sites at install.
- `page_tools.js` in the isolated world; one source of truth for the file, with a test that the copies match.
- The protocol and message names above. One run per host process. 30 s timeout per page command.
- The account-change word lists above, applied on all sites, CLI included.
- Chrome only for now; Edge host registration is later.
- Account-change "ask first" matches controls only (buttons, menu items, toggles), not links or rows.
- Start uses the active http(s) tab; the site permission is granted before the host starts (denied means no run, no cost); new origins mid-run prompt in the panel, never-list destinations are refused.
- Every reply carries the tab URL from `chrome.tabs`; a neutral `PageError` replaces relying on Playwright's error type in `tools.py`.
- Manual end-to-end testing is acceptable if extension automation isn't possible on this machine.

## Left to the builder

- How the extension's copy of `page_tools.js` is kept in sync (copy step or checked-in copy plus identity test).
- Exact settle heuristics in the service worker, within the caps above.
- Panel styling.
- Generating the fixed extension key and ID.
- Log file location for the host.

## Future work

- Edge registration, publishing, Firefox.
- A screenshot fallback for pages the text snapshot misses.
- Remembering preferences (favorite artists, playlist sizes).
