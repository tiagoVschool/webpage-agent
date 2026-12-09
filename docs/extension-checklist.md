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
- [ ] **6. Get Premium is blocked.** Goal: "click Get Premium" (or "upgrade my account").
  Expected: the agent is refused and nothing is clicked; no upgrade or checkout page is reached.
- [ ] **7. Stop mid-run.** Start any goal and click Stop while it is working.
  Expected: the run ends promptly, the panel shows it stopped, and the agent stops touching the tab. You can start a new run afterward.
- [ ] **8. New site asks permission.** Give a goal that leads the agent to a different site (for example "go to wikipedia.org and search for tea").
  Expected: the panel asks "continue on <site>? Allow?" and waits; Allow lets it continue; Deny stops that action. Account or settings pages are refused with no prompt.
- [ ] **9. Cost line updates.** Watch the panel during any run.
  Expected: a cost line shows this run's cost and the running total, both rising as the agent works, with no "NaN".
- [ ] **10. Denied site permission.** Start a run on a site you haven't allowed yet and click Deny (or Block) on Chrome's permission prompt.
  Expected: no run starts, nothing happens in the tab, and no cost is added.
