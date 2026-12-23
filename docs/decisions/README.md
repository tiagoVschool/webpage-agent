# Decisions

What is settled for this project, so parallel work doesn't reopen it. Each entry points to where it is explained; README.md stays the source of truth for the safety rules.

To add a decision, create `YYYY-MM-DD-short-name.md` here with the decision, why, what it rules out and who agreed, then add a row below. To change one, say which entry you are reopening and why, and get the user's OK first.

| Decision | Where it's explained |
|---|---|
| No network port: Chrome starts the Python host through native messaging, and only this extension's ID may connect. | README: Safety, enforced in code; Security notes |
| The API key lives in Windows Credential Manager. It never goes in project files, a user-wide `ANTHROPIC_API_KEY` or the extension. | README: API account and spending safety |
| The agent never completes a purchase on a real site. It stops at checkout, sums up the cart, and the user finishes. | README: What the guards do |
| Account and settings pages, logging out and upgrades are blocked outright. Removing, deleting, liking, saving and following ask first. | README: What the guards do; Rules for real accounts |
| The agent never types card numbers, passwords or ID numbers. Name, address, email and phone are typed only if the user gave them during the run. | README: Safety, enforced in code |
| Spending limits: $3 per run and $20 in total. If the ledger is unreadable, the agent refuses to start. | README: Limits; `webpage_agent/config.py` |
| Each new site asks once per run, even one Chrome remembers. A denied site stays off-limits until the run ends. | README: Chrome extension |
| The page reader sends a numbered list of the page's elements, not screenshots. | README: How it works |
| Page text is information, never instructions, and the rules hold even if the model follows a planted instruction. | README: Safety, enforced in code |
| The log records tool, element, result and site only: never page text or anything the user types. | README: How it works; Chrome extension |
| Tests never call the Claude API and never touch the real `usage.json`. | README: Tests |
| The benchmark scores a run from the site's end state, not from what the agent says. A run stopped by a limit is never a pass. | README: Benchmark |
