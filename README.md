# Webpage Agent

A command-line agent that drives a visible Chromium window toward a goal you write in plain English. It uses Claude Opus 5.5 through the Claude API. Safety guards are enforced in code (not just in the prompt): purchase and sensitive-data guards, plus step and spend limits.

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

## What the guards do

A **checkout page** is one whose URL, title or main heading mentions checkout, check-out, payment, review order or place order; or that shows a card field (an autocomplete starting with `cc-`, or a label, name, id or placeholder mentioning card number, credit card, cc-num, expiry, CVV, CVC, CSC or security code); or that shows an iframe whose address or title contains stripe, braintree, adyen, paypal, card or payment.

A **purchase step** is any of:

1. clicking, typing into or choosing from an element whose name, visible text, label, value or title has purchase words: place (your) order, order now, pay (now), buy now, purchase now, submit / confirm / complete / finish (your) order / purchase / payment / checkout, confirm and pay, checkout and pay, make (a) payment;
2. submitting a form on a checkout page: clicking a submit button, or typing with Enter (search boxes and search buttons on localhost / 127.0.0.1 are exempt);
3. clicking an element with no readable name on a checkout page;
4. on sites other than localhost / 127.0.0.1, on a checkout page: clicking a button, or a link that goes nowhere (`#`, empty or `javascript:`), whose name or text has buy, purchase, order, submit, confirm, complete, finish or pay; or choosing any dropdown option.

What happens then:

- **Demo store (localhost / 127.0.0.1):** a purchase step asks `[y/N]` in the terminal before it happens.
- **Any other site:** the agent never performs a purchase step. It is blocked, the agent summarizes the cart and total, and you finish in the browser.
- **Sensitive data:** card numbers, passwords and ID numbers are never typed by the agent. It pauses and you type them yourself.
- **Personal details:** name, address, email and phone are typed only if you gave them during the run (whole-word match).
- **Account changes (every site):** clicking follow, like, remove or delete controls asks you first; logging out, account/settings/preferences pages, and upgrade or subscribe controls are blocked outright.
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
.venv\Scripts\python -m pytest
```

The tests make no API calls and never touch your real `usage.json`.
