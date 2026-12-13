# Side panel redesign

## Why

The side panel is what people see when the project is shown to them, and today it is Chrome's default controls in a plain list. The running API cost is also on screen for anyone watching; it only needs to be visible to the owner on request.

## Goals

- A polished, calm panel that makes the run's state obvious at a glance.
- The cost is out of view by default.
- No change to what the agent may do, or to how the panel asks for permission.

Non-goals: a logo (later), dark mode, showing every tool step (the run log on disk already has them), a custom font.

## Approaches considered

Mockups of three styles were compared on 2026-12-13:

- **A. Clean cards** (light, status badge, goal card, checklist of activity, question card).
- **B. Chat** (goal as your message, updates as replies, input at the bottom).
- **C. Dark timeline** (status bar, timeline of updates).

Picked: **A**, with B's status line under the title instead of A's badge, and without A's logo square.

## The design (as approved)

- **Font:** `system-ui` (Segoe UI on Windows), as today.
- **Header:** "Webpage Agent", and under it a status line: a coloured dot, the state, and `· site`.
  - Ready (grey), Working (blue), Waiting for you (amber), Stopping… (blue), Done (green), Stopped (grey), Didn't finish (red).
  - The site is the active tab's when no run is going, and the agent's current site during a run.
- **⋯ menu** at the top right opens a small Usage box: this run's cost, all runs, and the total limit. Closed, the cost is not shown anywhere in the panel.
- **Goal card:** label, the goal box and Start before a run; the goal as text and a Stop button during a run; the box (with the last goal) and Start again after.
- **Hint** under the goal card before the first run: "It asks before using a new site, and stops at checkout."
- **Finished card** after a run, above the activity: "Finished" (green), "Stopped" (grey) or "Didn't finish" (red), with the agent's summary.
- **Activity:** the agent's updates with a check mark; the latest one has a small spinner while the agent works. Your answers stay in the list, marked differently.
- **Question card** below the activity, amber edge, a small label (Question, Allow this?, New site, Your turn), the text and the buttons. The first of the agent's suggested answers is the highlighted button; Allow and Deny are styled the same. The card disappears once answered (the answer is in the activity).

## Constraints

- All host and page text is still set with `textContent`.
- `chrome.permissions.request` still runs straight from the Allow and Start clicks.
- No remote fonts, images or scripts.
- One new worker-to-panel message, `{type: "site", origin}`, sent when the agent's tab moves to another origin, so the status line follows the agent across sites and tabs.

## Calls left to the builder (made)

- The site chip from mockup A's goal card is dropped, since the status line shows the site.
- Before any run in this panel, the Usage box shows "—" and "Updates while the agent runs."
- The ⋯ menu closes on Escape or a click elsewhere.
- The activity list scrolls on its own, so the question card stays visible below it.
