# Webpage Agent

A Python agent (`webpage_agent/`) and a Chrome extension (`extension/`) that work through a website toward a goal. Windows only. README.md covers setup, the safety rules and exactly what each guard blocks.

## Commands
- Python tests: `.venv\Scripts\python -m pytest -q`, from the checkout root. 502 tests, about 4 minutes.
- Extension tests: `node --test "extension/tests/*.test.mjs"`. Use the glob: the directory form fails on Node 24.
- Tests never call the Claude API or touch the real `usage.json`. Running the agent or `webpage_agent.bench` spends API credits, so only with the user's go-ahead.

## Rules that must hold
- The safety rules in README.md ("Safety, enforced in code", "What the guards do", "Limits") are the product. Don't weaken a guard, raise a limit in `webpage_agent/config.py` or widen the extension's permissions unless the user agreed and it is recorded in `docs/decisions/`.
- A guard change needs tests in both directions: the allowed action passes and the forbidden one is blocked.
- Extension permissions are pinned in `extension/tests/manifest.test.mjs`. On pull requests to `main`, the `extension-permissions/main` status also fails on any change until a maintainer approves that exact commit by commenting `/approve-permissions <full commit SHA>`. Agents never post that comment.

## Decisions
`docs/decisions/README.md` lists what is settled. Read the entries that touch your change before you start. Add a file there when something new is settled, and say so when you reopen one.

## Parallel work
- One task per branch, each in its own git worktree. Pull requests go to `main`; agents don't merge and don't push to `main`.
- A worktree has no `.venv` of its own. From the worktree root, run the main checkout's venv as `python -m pytest` (`git worktree list` shows the main checkout first). Never use the bare `pytest` command there: it imports the main checkout's code, so a change in the worktree would pass untested.
- Brainstorming specs and plans go in `docs/superpowers/`.
