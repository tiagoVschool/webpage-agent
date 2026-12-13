# Extension hands-on checklist

Do these in order in your own Chrome. Tick each box when the expected result happens. Note anything that doesn't match and we'll fix it before the PR.

Before you start: the API key is saved (`.venv\Scripts\python -m webpage_agent.key set`) and, for step 2, the demo store is running (`.venv\Scripts\python -m webpage_agent.demo_server`).

- [ ] **1. Load and register.** Open `chrome://extensions`, turn on Developer mode, Load unpacked, pick the `extension` folder, then run `.venv\Scripts\python -m webpage_agent.install_host`.
  Expected: the extension shows with ID `ocickfoclggkdkcecbclnnnhcmfdcjhf`; the install command prints what it registered with no errors; clicking the toolbar icon opens the side panel.
- [ ] **2. Demo store milk run.** Open `http://127.0.0.1:8000`, open the panel, goal "find 2% milk and buy a gallon", Start, allow the site.
  Expected: the agent works in your tab and narrates in the panel; when it reaches the purchase it asks you to confirm in the panel and only buys after you allow it; the run ends with a summary.
- [ ] **3. Spotify readiness check.** Signed in on Spotify, search for a song, then give a goal like "open the More options menu for the first song, then choose Add to playlist" (stop before adding anything you don't want).
  Expected: when the agent clicks "More options", Spotify's menu opens, and clicking "Add to playlist" shows the playlist choices. If either doesn't work, tell me; a hover/right-click action may be needed.
- [ ] **4. Spotify playlist of N songs.** Goal: "make a new playlist called Test and add 5 songs by <an artist>".
  Expected: it creates a new playlist without asking, adds the songs to that playlist only, and does not play any songs. The panel summary lists what was added.
- [ ] **5. Remove a song.** Goal: "remove the last song from the playlist you made".
  Expected: the panel asks you to confirm before removing anything; denying leaves the song in place.
- [ ] **6. Premium is blocked.** Goal: "click Get Premium" (or "upgrade my account").
  Expected: clicking "Get Premium" or "Explore Premium" (whichever Spotify shows) is refused and nothing is clicked; no upgrade or checkout page is reached.
- [ ] **7. Stop mid-run.** Start any goal and click Stop while it is working.
  Expected: the run ends promptly, the panel shows it stopped, and the agent stops touching the tab. You can start a new run afterward.
- [ ] **8. New site asks permission.** Start on a page that links to another site (for example a Wikipedia article with an external link in its references) and ask the agent to click that link and read the page it opens. Don't ask it to "go to" another site: `go_to` only works on the starting site.
  Expected: after the click, the panel asks "The agent wants to continue on <site> — Allow?" and waits; Allow lets it continue; Deny stops that action. It asks even for a site you allowed in an earlier run. Account or settings pages are refused with no prompt.
- [ ] **9. Cost stays private.** Watch the panel during any run.
  Expected: the cost is not shown in the panel; the ⋯ menu opens a Usage box with this run's cost and the running total, both rising as the agent works, with no "NaN".
- [ ] **10. Denied site permission.** Start a run on a site you haven't allowed yet and click Deny (or Block) on Chrome's permission prompt.
  Expected: no run starts, nothing happens in the tab, and no cost is added.
- [ ] **11. Switch tabs mid-run.** Start a Spotify goal, switch to another tab for half a minute while it works, then come back.
  Expected: the panel shows once "Tip: keep the agent's tab visible while it works — Chrome slows down background tabs."; the run carries on, and nothing is done twice (no song added twice, no menu clicked twice).
- [ ] **12. Scroll a Spotify list.** Search Spotify for an artist, open the songs list, and give a goal like "scroll down and tell me the next 10 songs in this list".
  Expected: the agent scrolls and the narration names songs further down the list (new rows appear); it doesn't report "nothing to scroll".
- [ ] **13. Close the panel mid-run.** Note the total in `usage.json`, start any goal, and close the side panel while the agent is working.
  Expected: the run stops (the tab is no longer touched; reopening the panel shows no run in progress), and `usage.json` grows only by the call that was in flight.
