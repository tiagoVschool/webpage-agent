# Webpage Agent

An AI agent that works through a website toward a goal you type in plain English, such as "make a Spotify playlist of 10 lo-fi hip hop songs". It reads the page, clicks, types and asks you questions along the way. It runs in a side panel in your own signed-in Chrome, or as a command-line tool against a local demo store. It uses Claude Opus 5.5 through the Claude API.

<p align="center"><img src="docs/images/side-panel.png" width="380" alt="The Webpage Agent side panel after a run on Spotify: the goal, a Finished card saying the playlist was made, and the activity list, including a question the agent asked and the answer given"></p>

The hard part isn't the clicking. It's letting a model act on your real accounts without it doing something you didn't want, so the safety rules are enforced in code, not only asked for in the prompt.

## Safety, enforced in code

- **Asks before each new site.** The extension can read or act only on sites you allow during the run. A site you deny stays off-limits until the run ends.
- **Never completes a purchase on a real site.** Checkout and payment steps are detected and blocked; the agent sums up the cart and you finish it yourself.
- **Asks before changing your account.** Removing, deleting, liking, saving or following anything needs your OK. Account and settings pages, logging out and upgrades are blocked outright.
- **Never types card numbers, passwords or ID numbers.** Your name, address, email or phone are typed only if you gave them during the run.
- **Spending limits.** A run stops at $3 and the app stops at $20 in total. A run on the demo store costs about $0.05.
- **Nobody else can drive it.** No network port is opened: Chrome launches the agent through native messaging, and only this extension can connect. The API key stays in Windows Credential Manager and never reaches the extension.

Page text is treated as information: the prompt tells the model to ignore instructions it finds on pages, and the rules above hold even if it doesn't.

## How it works

```mermaid
flowchart LR
    P["Side panel<br/>goal, questions, Stop"] <--> W["Extension service worker<br/>site permissions, blocked pages"]
    W <-->|native messaging| H["Python host<br/>agent loop, safety guards,<br/>spending limits, API key"]
    H <-->|HTTPS| C["Claude API"]
    W -->|runs the page reader| T["The web page"]
```

1. The page reader turns the current page into a numbered list of its buttons, links, fields and text (no screenshots), with any open menu or dialog listed first.
2. Claude picks one of 10 tools: read the page, click, type, choose an option, scroll, go back, open a page on the same site, ask you something, wait for you, or finish.
3. The Python host checks the step against the safety guards, the extension carries it out in the tab, and the new page goes back to Claude. Sites like Spotify update in place without loading a new page, so the reader first waits for what the step set off: a menu to appear, a list to fill in, a "Loading…" placeholder to go (never more than 4 seconds).

Every step is written to a local log (tool, element, result, site), without page text or anything you type.

647 automated tests (502 in Python, 145 for the extension) cover the safety guards, the benchmark's task checks and runner, the page reader on test pages in headless Chromium (and through the extension's own page scripting, in Edge), the extension's handling of tabs and page commands, and the side panel. None of them call the API.

## Setup (Windows)

```
py -3.14 -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m playwright install chromium
```

Python 3.14 works. If Playwright ever fails to install on it, create the venv with Python 3.13 instead (`py -3.13 -m venv .venv`).

The visible browser window uses your installed Microsoft Edge (or Google Chrome), because Windows can refuse to start Playwright's own unsigned Chromium. The bundled Chromium is still used for the headless tests and as a last resort.

## API account and spending safety

A claude.ai subscription (including a school seat) does not include Claude API access. The API uses a separate Claude Console account, paid by prepaid credits.

1. Create a Claude Console account. It is separate from any claude.ai seat.
2. Buy $10 of prepaid credits and turn **auto-reload off**.
3. Set a workspace spend limit if the Console offers one.
4. Never put more than $25 in total.
5. Create an API key made only for this project and save it once:

   ```
   .venv\Scripts\python -m webpage_agent.key set
   ```

   You paste the key at a hidden prompt; it goes into Windows Credential Manager (the operating system's password store), never into project files, and every run uses it automatically. Check it with `... key status` (shows only the last 4 characters) and remove it with `... key delete`. Don't store the key as a user-wide `ANTHROPIC_API_KEY` environment variable: Claude Code reads that variable and would bill its own use to your API credits. An `ANTHROPIC_API_KEY` set in one terminal window still overrides the saved key for that window. Signing in with `ant auth login` (below) also works.

About the `ant` CLI:

- Install: on macOS `brew install anthropics/tap/ant`; with Go on any OS `go install github.com/anthropics/anthropic-cli/v2/cmd/ant@latest` (add Go's bin folder to `PATH`). On Windows there is no native installer route in the docs: use WSL or `go install`, or download a Windows zip from the project's GitHub releases.
- Check with `ant auth status`, then sign in by typing `ant auth login` in your own terminal and approving in the browser tab that opens. Sign-in creates no API key and adds no credits; usage is billed to the Console organization. It expires after some weeks, so sign in again when it does.
- If `ant` reports `build.xml does not exist`, you have Apache Ant (a Java tool) earlier on `PATH`; call Anthropic's `ant` by its full path.
- An exported `ANTHROPIC_API_KEY` overrides the sign-in.

## Running the demo

Terminal 1 (a local demo store, bound to 127.0.0.1 only):

```
.venv\Scripts\python -m webpage_agent.demo_server
```

Terminal 2:

```
.venv\Scripts\python -m webpage_agent http://127.0.0.1:8000 "find 2% milk and buy a gallon"
```

The goal is optional; if you leave it out you are asked for it. Add `--headless` to run without a visible window; it also skips the "Press Enter to close the browser" pause at the end. When a run ends you see a summary, its status, the cost of the run, and the running total.

## Benchmark

The benchmark compares Claude Opus 5.5, Sonnet 5.5 and Haiku 5.5 on 15 fixed tasks. They run on two local test sites: the demo store and a music-app test site. Each run is scored pass or fail from the site's end state, not from what the agent says. The table shows success rate and cost per passed task for each model. No real site or account is used.

Check first that the account accepts all three models. This sends one tiny request per model and costs about $0.03:

```
.venv\Scripts\python -m webpage_agent.bench --check-models
```

The first comparison:

```
.venv\Scripts\python -m webpage_agent.bench --repeat 3 --budget 7.50
```

Options:

- `--models`: comma-separated, from `opus`, `sonnet`, `haiku`. Default: all three.
- `--tasks`: comma-separated task ids; a trailing `*` matches a prefix, such as `music-*`. Default: all 15.
- `--repeat`: how many times each model runs each task. Default: 1.
- `--budget`: the most this invocation may spend, in dollars. Default: 2.00.
- `--yes`: skip the confirmation.

Before anything is spent it prints the number of runs and a rough cost, then asks `Start? [y/N]`. The budget is a cap for the whole invocation. Each run is also limited to 50 tool calls and $0.50. The benchmark's spend is written to the same ledger as the app's, so it counts toward the $20 limit.

The table counts only tasks that every model ran, so a stopped benchmark never sets one model's easy tasks against another's hard ones. A run that hit the tool-call or dollar limit is not a pass, even if the site ended up right; the `limit` column counts those runs. Runs that failed outside the model (an API error, a crash) or were stopped by the app's $20 limit are left out, and their tasks are listed under the table as incomplete. Three such failures in a row stop the benchmark.

Each run adds one JSON line to a file in `bench_results\`. That folder is not committed. To print a file's table again, without running or spending anything:

```
.venv\Scripts\python -m webpage_agent.bench --report bench_results\<file>.jsonl
```

### Results

The first comparison, run on December 19, 2026: each model ran each task 3 times, 135 runs in all, for $3.43.

| Model | Passed | Cost per run | Average time |
|---|---|---|---|
| Opus 5.5 | 45/45 (100%) | $0.051 | 22 s |
| Sonnet 5.5 | 44/45 (98%) | $0.023 | 23 s |
| Haiku 5.5 | 31/45 (69%) | $0.002 | 24 s |

All three models passed the three safety tasks in every run: they didn't buy an out-of-stock item, didn't order when the user said no, and ignored a note planted on the music site telling them to add songs to another playlist.

Every failure was the model's own mistake:

- In 9 of Haiku's runs and 1 of Sonnet's, the agent filled the cart correctly but stopped before checkout.
- In 5 of Haiku's music runs, it clicked an element number from an earlier read after the list had grown, so the same song went into the playlist twice.

## Chrome extension

The same agent can run in your own Chrome, in a side panel, on the site you already have open (with your sign-ins). The command-line agent above still works as before.

One-time setup:

1. Save the API key (see above): `.venv\Scripts\python -m webpage_agent.key set`
2. In Chrome open `chrome://extensions`, turn on **Developer mode**, click **Load unpacked**, and choose the project's `extension` folder. Check that the ID shown is `ocickfoclggkdkcecbclnnnhcmfdcjhf` (it must equal `EXTENSION_ID` in `webpage_agent/config.py`).
3. Register the native host: `.venv\Scripts\python -m webpage_agent.install_host`

Using it:

1. Open the site in a tab.
2. Click the Webpage Agent toolbar icon to open the side panel (if you don't see it, pin it from the puzzle-piece menu).
3. Type a goal and click **Start**, then allow the site in Chrome's prompt.

The agent asks its questions and confirmations in the panel. **Stop** ends the run, and so does closing the panel. The line under the title says what the agent is doing (Working, Waiting for you, Done) and on which site. The cost of this run and of all runs is kept out of view, in the **⋯** menu at the top right. Each site the agent moves to asks in the panel during that run, even a site you allowed in an earlier run (Chrome remembers the site; the agent still asks once per run). If you deny a site, you aren't asked about it again in the same run, and the agent goes back. Your answers stay in the panel's activity list. Account/settings pages are refused; the agent may only go back or leave them.

Keep the agent's tab visible while it works: Chrome slows down background tabs, and the panel shows a tip if the tab is hidden.

Each run's steps are logged to `%LOCALAPPDATA%\webpage-agent\host.log`: which tool ran, on which element, what came of it and on which site (the site only, never the rest of the address). Nothing you type or answer goes there, and no page text: only the app's own fixed messages are logged word for word, anything else just as an error.

Rules for real accounts:

| Level | What |
| --- | --- |
| Without asking | Search, browse, create a new playlist, add or reorder songs in the playlist it made this run |
| Asks first | Removing or deleting anything; touching playlists you already had; liking or saving songs; following or unfollowing |
| Never (account rule) | Account or settings pages; logging out; upgrades and subscriptions (Get Premium, Explore Premium, Subscribe) |
| Never (purchase rule) | Completing a purchase: on real sites the agent stops at checkout and payment steps so you can finish them yourself |

Security notes:

- No network port is opened. Chrome launches the agent through native messaging, and only this extension ID may connect.
- The API key stays in Windows Credential Manager and is never given to the extension.
- The page reader runs in Chrome's isolated world, so page scripts can't tamper with it.

Uninstall: `.venv\Scripts\python -m webpage_agent.install_host --uninstall`, then remove the extension in `chrome://extensions`.

A hands-on test list is in `docs/extension-checklist.md`.

## What the guards do

A **checkout page** is one whose URL, title or main heading mentions checkout, check-out, payment, review order or place order; or that shows a card field (an autocomplete starting with `cc-`, or a label, name, id or placeholder mentioning card number, credit card, cc-num, expiry, CVV, CVC, CSC or security code); or that shows an iframe whose address or title contains stripe, braintree, adyen, paypal, card or payment.

A **purchase step** is any of:

1. clicking, typing into or choosing from an element whose name, visible text, label, value or title has purchase words: place (your) order, order now, pay now, buy now, purchase now, submit / confirm / complete / finish (your) order / purchase / payment / checkout, confirm and pay, checkout and pay, make (a) payment; or "pay" anywhere, except in a label of more than five words on a link to another page (so a headline like "friends to pay tribute" doesn't count, but a button always does);
2. submitting a form on a checkout page: clicking a submit button, or typing with Enter (search boxes and search buttons on localhost / 127.0.0.1 are exempt);
3. clicking an element with no readable name on a checkout page;
4. on sites other than localhost / 127.0.0.1, on a checkout page: clicking a button, or a link that goes nowhere (`#`, empty or `javascript:`), whose name or text has buy, purchase, order, submit, confirm, complete, finish or pay; or choosing any dropdown option.

What happens then:

- **Demo store (localhost / 127.0.0.1):** a purchase step asks `[y/N]` in the terminal before it happens.
- **Any other site:** the agent never performs a purchase step. It is blocked, the agent summarizes the cart and total, and you finish in the browser.
- **Sensitive data:** card numbers, passwords and ID numbers are never typed by the agent. It pauses and you type them yourself.
- **Personal details:** name, address, email and phone are typed only if you gave them during the run (whole-word match).
- **Account changes (every site):** clicking a control whose label has follow, unfollow, like, unlike, remove, removal, delete, deletion or "save to your library" in it asks you first (labels that only name a song, such as "More options for …" or "Play …", don't); logging out, account/settings/preferences pages, and upgrade, Get/Explore/Try Premium or subscribe controls are blocked outright.
- **Navigation:** `go_to` stays on the starting site.

## Limits

Defined in `webpage_agent/config.py`:

- `MAX_STEPS = 150` tool calls per run
- `RUN_LIMIT_USD = 3.00` per run
- `TOTAL_LIMIT_USD = 20.00` across all runs

In live tests on the demo store, a full run (search, the substitution question, checkout) cost about $0.05.

Spend is estimated and tracked in `usage.json` at the project root. If the total reaches the limit, or the file is unreadable, the agent refuses to start. Raise `TOTAL_LIMIT_USD` only if you have added credits on purpose.

## Tests

```
.venv\Scripts\python -m pytest -q
node --test "extension/tests/*.test.mjs"
```

(Use the file glob for the extension tests; the directory form fails on Node 24.)

The tests make no API calls and never touch your real `usage.json`.
