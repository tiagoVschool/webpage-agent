# Webpage Agent

A command-line agent that drives a visible Chromium window toward a goal you write in plain English. It uses Claude Opus 5.5 through the Claude API. Safety guards are enforced in code (not just in the prompt): purchase and sensitive-data guards, plus step and spend limits.

## Setup (Windows)

```
py -3.14 -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m playwright install chromium
```

Python 3.14 works. If Playwright ever fails to install on it, create the venv with Python 3.13 instead (`py -3.13 -m venv .venv`).

## API account and spending safety

A claude.ai subscription (including a school seat) does not include Claude API access. The API uses a separate Claude Console account, paid by prepaid credits.

1. Create a Claude Console account. It is separate from any claude.ai seat.
2. Buy $10 of prepaid credits and turn **auto-reload off**.
3. Set a workspace spend limit if the Console offers one.
4. Never put more than $25 in total.
5. Sign in with `ant auth login`, or set `ANTHROPIC_API_KEY` as a user environment variable using a key made only for this project. Never put the key in project files.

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

The goal is optional; if you leave it out you are asked for it. Add `--headless` to run without a visible window. When a run ends you see a summary, its status, the cost of the run, and the running total.

## What the guards do

- **Demo store (localhost / 127.0.0.1):** a purchase step asks `[y/N]` in the terminal before it happens.
- **Any other site:** the agent never performs the final purchase step (including any form submission on a checkout or payment page). It stops and you finish in the browser.
- **Sensitive data:** card numbers, passwords and ID numbers are never typed by the agent. It pauses and you type them yourself.
- **Personal details:** name, address, email and phone are typed only if you gave them during the run (whole-word match).
- **Navigation:** `go_to` stays on the starting site.

## Limits

Defined in `webpage_agent/config.py`:

- `MAX_STEPS = 40` model steps per run
- `RUN_LIMIT_USD = 1.50` per run
- `TOTAL_LIMIT_USD = 20.00` across all runs

Spend is estimated and tracked in `usage.json` at the project root. If the total reaches the limit, or the file is unreadable, the agent refuses to start. Raise `TOTAL_LIMIT_USD` only if you have added credits on purpose.

## Tests

```
.venv\Scripts\python -m pytest
```

The tests make no API calls and never touch your real `usage.json`.
