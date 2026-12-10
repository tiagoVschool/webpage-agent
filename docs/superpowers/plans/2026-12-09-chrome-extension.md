# Webpage Agent Chrome Extension Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Run the existing Python agent from a Chrome side panel against the user's own signed-in tab (Spotify first), with account-change guards and raised per-run limits.

**Architecture:** A Manifest V3 extension (side panel, service worker, `page_tools.js` injected into the isolated world) talks to a Python native-messaging host that Chrome launches over stdin/stdout. The host runs the unchanged `run_agent` with an `ExtensionBrowser` (page commands relayed to the extension) and a `PanelIO` (questions and confirmations relayed to the panel). It reuses the ledger, saved key, limits and guards.

**Tech Stack:** Python ≥3.12 (existing venv), `anthropic`, `keyring`, `winreg` (stdlib); Chrome MV3 plain JavaScript (no build step); `node --test` (Node 24) for extension logic.

**Spec:** `docs/superpowers/specs/2026-12-09-chrome-extension-design.md` (builds on `docs/superpowers/specs/2026-12-07-webpage-agent-design.md`).

## Global Constraints

- No network listener anywhere. Extension ↔ agent only via native messaging; host name `com.webpage_agent.host`; `allowed_origins` = exactly `chrome-extension://<EXTENSION_ID>/`.
- The API key never enters the extension. The host uses `credentials.client_kwargs()` (Windows Credential Manager).
- Host stdout carries **only** native-messaging frames (4-byte little-endian length + UTF-8 JSON). Logs go to stderr or a log file. Frames from host to Chrome must be ≤ 1 MB (`MAX_MESSAGE_BYTES = 1024 * 1024`).
- `page_tools.js` is injected with `chrome.scripting.executeScript` into the ISOLATED world. `extension/page_tools.js` must be byte-identical to `webpage_agent/page_tools.js`.
- Host permissions are `optional_host_permissions: ["<all_urls>"]`, granted per origin by a user click in the panel. No permission at install.
- Limits (`webpage_agent/config.py`): `MAX_STEPS = 150`, `RUN_LIMIT_USD = 3.00`, `TOTAL_LIMIT_USD = 20.00` (unchanged).
- Message protocol exactly as in the spec (Components → Native host): extension → host `start{goal,start_url}`, `stop`, `reply{id,ok,result|error,url,opened_new_tab}`, `answer{id,text}`, `confirm_result{id,allowed}`, `user_done{id}`; host → extension `command{id,name,args}`, `narrate{text}`, `ask{id,question,options}`, `confirm{id,message}`, `wait_for_user{id,instructions}`, `status{cost_usd,total_usd,limit_usd}`, `finished{status,summary,cost_usd,total_usd}`, `error{message}`.
- Page command timeout 30 s. One run per host process.
- Automated tests make no API calls, never touch the real `usage.json`, the real registry or the real Credential Manager.
- The command-line agent keeps working. Existing tests stay green.
- Windows: run `.venv/Scripts/python …`. Commits end with a blank line, then `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **A stray write to the host's stdout** (a print, a library warning) would corrupt the stream and make Chrome disconnect. Expect: stdout holds only valid frames. → `test_host_stdout_contains_only_frames` in Task 4.
2. **Panel closed or Stop pressed while the host waits for a reply.** Expect: the run ends as "aborted", cost already recorded, no hang. → `test_request_raises_user_abort_when_channel_closes` in Task 2.
3. **The extension never answers a page command** (tab discarded, crashed). Expect: `PageError` after the timeout, not a hang. → `test_command_timeout_raises_page_error` in Task 3.
4. **A message over 1 MB.** Expect: refused with a clear error, never a broken frame. → `test_write_message_rejects_oversized` in Task 2.
5. **Start pressed on a non-http tab, or permission denied.** Expect: no host started, no cost, a clear message. → `start decision` tests in Task 6.

---

## File Structure

```
webpage_agent/
  config.py              (modify) limits; EXTENSION_ID; NATIVE_HOST_NAME
  guards.py              (modify) account-change guard
  tools.py               (modify) apply account guards; catch PageError
  prompts.py             (modify) playlist + no-media lines
  agent.py               (modify) optional on_cost callback
  errors.py              (new) BrowserActionError, PageError (browser re-exports)
  native_messaging.py    (new) framing + Channel (reader thread, request/response)
  extension_bridge.py    (new) ExtensionBrowser, PanelIO
  native_host.py         (new) host entry point: python -m webpage_agent.native_host
  install_host.py        (new) register/unregister the host (manifest + HKCU key)
extension/
  manifest.json  page_tools.js  background.js  sidepanel.html  sidepanel.js  sidepanel.css
  lib/run_state.js   (pure: start decision, origin permission state, message routing)
  lib/tab_rules.js   (pure: new-tab adoption, settle decision, go_back target)
  tests/*.test.mjs   (node --test)
  tools/make_key.mjs (one-off: generate manifest key + extension id)
tests/  test_guards.py test_tools.py test_agent.py (modify); test_native_messaging.py
        test_extension_bridge.py test_native_host.py test_install_host.py test_page_tools_copy.py (new)
README.md (modify)
```

---

### Task 1: Raised limits and the account-change guard

**Files:**
- Modify: `webpage_agent/config.py`, `webpage_agent/guards.py`, `webpage_agent/tools.py`, `webpage_agent/prompts.py`, `README.md`
- Test: `tests/test_guards.py`, `tests/test_tools.py`, `tests/test_agent.py`

**Interfaces:**
- Produces: `guards.is_account_change_step(action: str, element: dict) -> bool`; `guards.is_forbidden_account_step(action: str, element: dict) -> bool`; `guards.is_forbidden_url(url: str) -> bool`. `tools.ToolExecutor` applies them.

Rules (exact, case-insensitive, whole words):
- **Control** = role in {button, menuitem, menuitemcheckbox, menuitemradio, checkbox, switch, option}, or tag `button`, or tag `input` with type in {button, submit}.
- **Ask first:** `action == "click"`, the element is a control, and name/text/label/title matches `\b(remove|delete|unfollow|follow|like|unlike|save to your library|add to liked songs|remove from)\b`.
- **Never** (any element, any action):
  - name/text/label/title matches `\b(log ?out|sign ?out|delete (your )?account|close (your )?account|cancel (your )?(subscription|plan|premium)|upgrade|get premium|subscribe)\b`;
  - or the element's `href` makes `is_forbidden_url` true.
- `is_forbidden_url(url)`: the path contains `/account`, `/settings` or `/preferences` (segment-prefix match), or the host starts with `accounts.`.
- Order in `ToolExecutor` for click / type(+Enter) / select:
  1. element missing;
  2. (type only) text-field, sensitive and personal checks;
  3. **forbidden** → `ToolOutcome("Blocked: this would change your account settings, sign you out or cost money. Don't do it; tell the user, then continue with the goal or call finish.")`;
  4. purchase guard (unchanged);
  5. **ask first** → `io.confirm(f'About to click "{name}" on page "{heading or title}". Allow?')`; on No, `ToolOutcome("The user declined. Don't do this; continue with the goal or call finish.")`;
  6. act.
- `go_to(url)`: if `is_forbidden_url(url)`, return the same Blocked message (checked before the netloc rule).

- [ ] **Step 1: Write failing tests**

`tests/test_guards.py`, parametrized:
- ask first True: `{"role":"button","name":"Add to Liked Songs"}`, `{"role":"menuitem","name":"Remove from this playlist"}`, `{"tag":"button","name":"Follow"}`, `{"role":"button","name":"Delete"}`.
- ask first False: `{"tag":"a","role":"link","name":"Like Water"}`, `{"role":"row","name":"Follow Me"}`, `{"role":"button","name":"Create playlist"}`, `{"role":"button","name":"Add to cart"}`.
- forbidden True: `{"role":"menuitem","name":"Log out"}`, `{"role":"button","name":"Get Premium"}`, `{"tag":"a","name":"Settings","href":"https://open.spotify.com/preferences"}`, `{"tag":"a","name":"Profile","href":"https://accounts.spotify.com/en/login"}`.
- forbidden False: `{"role":"button","name":"Search"}`, `{"tag":"a","name":"Home","href":"https://open.spotify.com/"}`.
- `is_forbidden_url`: True for `https://www.spotify.com/us/account/overview/`, `https://open.spotify.com/preferences`, `https://accounts.spotify.com/`; False for `https://open.spotify.com/playlist/abc`, `http://127.0.0.1:8000/cart.html`, `https://example.com/accountants` (`/accountants` is not the `/account` segment).

`tests/test_tools.py`: data-URL page with `<button>Add to Liked Songs</button>`, `<button>Log out</button>` and `<button>Create playlist</button>`:
- `test_ask_first_control_confirms`: FakeIO confirm False → content says "declined", `confirm_messages[0]` contains "Add to Liked Songs".
- `test_forbidden_control_blocked`: content starts "Blocked" and confirm is not called.
- `test_create_playlist_not_guarded`: no confirm, returns snapshot.
- `test_go_to_forbidden_url_blocked`.

`tests/test_agent.py` → `test_system_prompt_account_rules` asserts these exact sentences appear: "Only add to a playlist you created in this run unless the user says otherwise; ask before touching anything else in their account." and "Don't play songs or videos unless the goal asks you to."

`tests/test_config.py` (new, tiny) asserts `MAX_STEPS == 150` and `RUN_LIMIT_USD == 3.00`.

- [ ] **Step 2: Run them; expect FAIL** — `.venv/Scripts/python -m pytest -q tests/test_guards.py tests/test_tools.py tests/test_agent.py tests/test_config.py`
- [ ] **Step 3: Implement** the guards, the `tools.py` wiring, the prompt lines, the config values, and the README limits section (150 tool calls, $3.00 per run; mention the new account rules).
- [ ] **Step 4: Run the full suite; expect all pass** — `.venv/Scripts/python -m pytest -q`
- [ ] **Step 5: Commit** — `feat: account-change guard and raised per-run limits`

---

### Task 2: Native messaging framing and channel

**Files:**
- Create: `webpage_agent/native_messaging.py`
- Test: `tests/test_native_messaging.py`

**Interfaces:**
- Produces:
  - `MAX_MESSAGE_BYTES = 1024 * 1024`
  - `read_message(stream: BinaryIO) -> dict | None`: returns None on clean EOF; raises `ValueError` on a truncated frame or bad JSON.
  - `write_message(stream: BinaryIO, message: dict) -> None`: raises `ValueError` if the encoded JSON exceeds `MAX_MESSAGE_BYTES`; flushes.
  - `class ChannelClosed(Exception)`
  - `class Channel(inp: BinaryIO, out: BinaryIO)` with:
    - `start()`: starts a daemon reader thread;
    - `send(type: str, **fields) -> None`: thread-safe;
    - `request(type: str, timeout: float, **fields) -> dict`: assigns an incrementing `id`, sends, then waits for the incoming message with that `id`;
    - `next_unsolicited(timeout: float | None) -> dict`: incoming messages with no pending id, e.g. `start` and `stop`;
    - `stopped` property: True after `stop` arrives or stdin hits EOF;
    - `closed` property.
  - Behavior: after `stop` or EOF, every pending and future `request` raises `terminal.UserAbort`. A request timeout raises `TimeoutError`.

- [ ] **Step 1: Write failing tests**
  - `test_round_trip`: `write_message` then `read_message` through `io.BytesIO` gives an equal dict, and the first 4 bytes equal `len(json)` little-endian.
  - `test_read_returns_none_on_eof`.
  - `test_read_rejects_truncated_frame`.
  - `test_write_message_rejects_oversized`: a payload with a 1_100_000-character string raises `ValueError`, and nothing is written to the stream (Review Focus 4).
  - `test_request_matches_reply_by_id`: two `os.pipe()` pairs; a fake extension thread answers `command` with `reply{id, ok:true, result:"x"}`; `request` returns it.
  - `test_unsolicited_start_is_queued`.
  - `test_request_raises_user_abort_when_channel_closes`: the fake extension closes its write end while a request waits → `UserAbort` within 2 s (Review Focus 2).
  - `test_stop_message_aborts_pending_request`.
  - `test_request_timeout`: `timeout=0.2` with no reply → `TimeoutError`.
- [ ] **Step 2: Run; expect FAIL (ImportError).**
- [ ] **Step 3: Implement** (threading + `queue.Queue` per pending id; a lock around writes).
- [ ] **Step 4: Run; expect PASS.**
- [ ] **Step 5: Commit** — `feat: native messaging framing and request channel`

---

### Task 3: ExtensionBrowser, PanelIO and a browser-neutral PageError

**Files:**
- Create: `webpage_agent/errors.py`, `webpage_agent/extension_bridge.py`
- Modify: `webpage_agent/browser.py` (import `BrowserActionError` from `errors`, still importable from `browser`), `webpage_agent/tools.py` (catch `PageError` like `PlaywrightError`)
- Test: `tests/test_extension_bridge.py`, `tests/test_tools.py`

**Interfaces:**
- Consumes: `Channel` (Task 2).
- Produces:
  - `errors.BrowserActionError(Exception)`, `errors.PageError(Exception)`.
  - `class ExtensionBrowser(channel, start_url: str, timeout: float = 30.0)` with `snapshot(max_chars=MAX_SNAPSHOT_CHARS) -> str`, `describe(id) -> dict | None`, `page_info() -> dict`, `click(id)`, `type_text(id, text, press_enter)`, `select_option(id, option)`, `scroll(direction)`, `go_back()`, `go_to(url)`, the `url` property, `is_open() -> bool`, and the `opened_new_tab` attribute.
  - Command names sent: `snapshot{max_chars}`, `describe{id}`, `pageInfo`, `click{id}`, `type{id,text,press_enter}`, `select{id,option}`, `scroll{direction}`, `go_back`, `go_to{url}`.
  - Reply handling:
    - `result` is what `window.__agent` returned. `snapshot()` returns `result["text"]`, `describe()` returns `result` (dict or None), and `page_info()` returns `result`;
    - every reply updates `url` and `opened_new_tab` (`opened_new_tab` is set from action replies only);
    - `ok:false` with `error_kind:"action"` → `BrowserActionError(error)`;
    - `ok:false` with `error_kind:"tab_gone"` → `is_open()` becomes False and raises `PageError`;
    - any other `ok:false`, or `TimeoutError` → `PageError("the browser action failed")`.
  - `class PanelIO(channel)` implements `UserIO`:
    - `narrate(text)` / `info(text)` → `send("narrate", text=...)`;
    - `ask` → `request("ask", timeout=None, question=..., options=...)["text"]`;
    - `confirm` → `request("confirm", ...)["allowed"] is True`;
    - `wait_for_enter(instructions)` → `request("wait_for_user", instructions=...)`;
    - `UserAbort` propagates.
- `tools.py`: `except (PlaywrightError, PageError)` with the existing fixed message and `UserAbort` when `not browser.is_open()`.

- [ ] **Step 1: Write failing tests** with a `FakeChannel` that records sends and returns scripted replies:
  - each method sends the exact command name and args;
  - `url` follows the latest reply;
  - the `opened_new_tab` flag;
  - the action-error and tab-gone mappings;
  - `test_command_timeout_raises_page_error`: FakeChannel raises `TimeoutError` (Review Focus 3);
  - PanelIO ask, confirm and wait round trips; `confirm` returns False unless `allowed is True`;
  - a `test_tools.py` case: `ToolExecutor` with an `ExtensionBrowser` over `FakeChannel` whose click reply is tab-gone → `UserAbort`.
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite; expect PASS.**
- [ ] **Step 5: Commit** — `feat: ExtensionBrowser and PanelIO over native messaging`

---

### Task 4: The native host entry point

**Files:**
- Create: `webpage_agent/native_host.py`
- Modify: `webpage_agent/agent.py` (optional `on_cost: Callable[[float, float], None] | None = None` in `run_agent`, called after each `ledger.add` with `(run_cost, ledger_total)`)
- Test: `tests/test_native_host.py`, `tests/test_agent.py`

**Interfaces:**
- Consumes: Tasks 2 and 3, `run_agent`, `Ledger`, `ToolExecutor`, config.
- Produces:
  - `run_host(inp: BinaryIO, out: BinaryIO, *, call_model=None, ledger_path: Path = LEDGER_PATH) -> int`
  - `main() -> int`: wraps `sys.stdin.buffer` / `sys.stdout.buffer`, redirects `sys.stdout` to stderr *before* anything else, and sends logging to a file under `%LOCALAPPDATA%\webpage-agent\host.log`.

Flow of `run_host`:
1. Wait for `start{goal, start_url}` (60 s, else exit 2).
2. Ledger check: on `LedgerError` or total ≥ limit, send `finished{status:"total_budget", summary:<the CLI's message>}` and return.
3. Build `ExtensionBrowser`, `PanelIO` and `ToolExecutor`.
4. `run_agent(..., on_cost=lambda run, total: send("status", cost_usd=run, total_usd=total, limit_usd=TOTAL_LIMIT_USD))`.
5. Send `finished{status, summary, cost_usd, total_usd}` and return 0.

Any unexpected exception sends `error{message}` then `finished{status:"error"}`.

- [ ] **Step 1: Write failing tests** using pipes and a fake extension thread that answers commands from a tiny scripted page (`snapshot` returns a fixed wrapped text):
  - `test_full_run_finishes`: scripted model calls `finish` → the extension receives `status` then `finished{status:"finished"}`; the tmp ledger is updated.
  - `test_refuses_when_total_reached`: ledger at 20.0 → `finished{status:"total_budget"}`, the model is never called.
  - `test_stop_mid_run_aborts`: the model calls `ask_user`; the fake extension sends `stop` → `finished{status:"aborted"}`.
  - `test_host_stdout_contains_only_frames`: call `main()` in-process with `sys.stdin`/`sys.stdout` monkeypatched to objects whose `.buffer` are pipe ends, and `agent.call_model_default` monkeypatched to a scripted model that also does `print("noise")`. `run_host` must look up `call_model or agent.call_model_default` at call time. Parse everything written to the stdout pipe as frames, with no leftover bytes; "noise" appears on stderr (Review Focus 1).
  - `test_run_agent_on_cost_callback` in `test_agent.py`.
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite; expect PASS.**
- [ ] **Step 5: Commit** — `feat: native messaging host runs the agent for the extension`

---

### Task 5: Host registration

**Files:**
- Create: `webpage_agent/install_host.py`
- Modify: `webpage_agent/config.py` (`NATIVE_HOST_NAME = "com.webpage_agent.host"`, `EXTENSION_ID` placeholder until Task 6 fills it), `.gitignore` (`native_host/`)
- Test: `tests/test_install_host.py`

**Interfaces:**
- Produces: `install(project_root: Path, extension_id: str, set_registry=..., python_exe: Path = sys.executable) -> Path`; `uninstall(project_root: Path, delete_registry=...) -> None`; `main(argv) -> int` (`--uninstall`). Default registry functions use `winreg` on `HKEY_CURRENT_USER\Software\Google\Chrome\NativeMessagingHosts\com.webpage_agent.host`.
- Writes `native_host/com.webpage_agent.host.json` with `{"name","description","path":<abs path to run_host.bat>,"type":"stdio","allowed_origins":["chrome-extension://<id>/"]}`, and `native_host/run_host.bat` containing `@echo off` plus `"<python_exe>" -m webpage_agent.native_host %*`, with the working directory set to the project root.

- [ ] **Step 1: Write failing tests** (tmp project root, fake registry dict): manifest fields exact, the bat references `python_exe` and `-m webpage_agent.native_host`, the registry value equals the manifest path, `uninstall` removes both, and an invalid extension id (not 32 chars a–p) raises `ValueError`.
- [ ] **Step 2: Run; expect FAIL.** — **Step 3: Implement.** — **Step 4: Run; expect PASS.**
- [ ] **Step 5: Commit** — `feat: register the native messaging host`

---

### Task 6: Extension skeleton, fixed ID and pure logic modules

**Files:**
- Create: `extension/manifest.json`, `extension/page_tools.js` (copy), `extension/tools/make_key.mjs`, `extension/lib/run_state.js`, `extension/lib/tab_rules.js`, `extension/tests/run_state.test.mjs`, `extension/tests/tab_rules.test.mjs`
- Modify: `webpage_agent/config.py` (real `EXTENSION_ID`)
- Test: the above, plus `tests/test_page_tools_copy.py`

**Interfaces:**
- `make_key.mjs` (run once by the implementer): generates an RSA-2048 key and prints `key` (base64 SPKI DER) and the ID (SHA-256 of the DER, first 32 hex digits mapped 0–f → a–p). The private key is **not** saved. `manifest.json` gets the `key`, and `config.EXTENSION_ID` gets the ID.
- `manifest.json`: `manifest_version: 3`, name "Webpage Agent", `permissions: ["sidePanel","nativeMessaging","scripting","tabs","storage"]`, `optional_host_permissions: ["<all_urls>"]`, `background.service_worker: "background.js"` with `"type": "module"`, `side_panel.default_path: "sidepanel.html"`, `action` with a title, plus the `key`.
- `lib/run_state.js` (ES module, pure):
  - `startDecision(tabUrl) -> {ok: boolean, message?: string}`: http(s) only; otherwise message "Open the site you want to use in this tab, then press Start".
  - `originOf(url) -> string` (scheme + host + port).
  - `needsPermission(url, grantedOrigins: string[]) -> boolean`.
  - `routeHostMessage(msg) -> "command"|"panel"|"status"|"finished"|"unknown"`.
  - `isForbiddenUrl(url) -> boolean`: the same rule as `guards.is_forbidden_url` (path segment `/account`, `/settings` or `/preferences`, or host starting with `accounts.`). Tests use the same URL cases as Task 1.
- `lib/tab_rules.js` (pure):
  - `shouldAdoptTab({acting, openerTabId, agentTabId}) -> boolean`: true only when `acting && openerTabId === agentTabId`.
  - `goBackTarget({canGoBack, openerTabId, openerExists}) -> "history"|"opener"|"stay"`.
  - `settleDone({status, msSinceLastEvent}) -> boolean`: `status === "complete" && msSinceLastEvent >= 300`.

- [ ] **Step 1: Write failing tests** with `node:test` and `assert`, covering every branch above:
  - `startDecision` for `chrome://newtab/`, `about:blank`, `file:///x`, `https://open.spotify.com/` (Review Focus 5);
  - `needsPermission` on same origin vs a subdomain;
  - `shouldAdoptTab` for an unrelated tab and for a tab created outside an action;
  - `goBackTarget` for all three outcomes.
  - `tests/test_page_tools_copy.py` asserts `extension/page_tools.js` bytes equal `webpage_agent/page_tools.js`, and `config.EXTENSION_ID` matches `^[a-p]{32}$`.
- [ ] **Step 2: Run; expect FAIL** — `node --test extension/tests` and `.venv/Scripts/python -m pytest -q tests/test_page_tools_copy.py`.
- [ ] **Step 3: Implement** (run `make_key.mjs` once; copy `page_tools.js`).
- [ ] **Step 4: Run both; expect PASS.**
- [ ] **Step 5: Commit** — `feat: extension skeleton, fixed id and pure run/tab logic`

---

### Task 7: Service worker (background.js)

**Files:**
- Create: `extension/background.js`
- Test: `extension/tests/background.test.mjs` (with a mocked `chrome` global: `runtime.connectNative`, `scripting.executeScript`, `tabs.*`, `permissions.contains`)

**Interfaces:**
- Consumes: `lib/run_state.js`, `lib/tab_rules.js`, the protocol, and `window.__agent` in the isolated world.
- Behavior:
  - Panel ↔ worker via `chrome.runtime` port named `"panel"`.
  - On panel `start{goal, tabId, url}`: `connectNative(NATIVE_HOST_NAME)` (the name comes from the manifest-free constant `"com.webpage_agent.host"`), send `start{goal, start_url:url}`, remember `agentTabId`.
  - Host `command{id,name,args}`:
    1. ensure the page's origin is granted:
       - if the tab's URL is `isForbiddenUrl`, reply `{ok:false,error_kind:"action",error:"this page is an account or settings page; the agent may not act here"}` without prompting;
       - otherwise, if the origin isn't granted, ask the panel `permission{origin}` and wait; deny → `reply{ok:false,error_kind:"action",error:"permission denied for <origin>"}`;
    2. inject `page_tools.js` if `window.__agent` is missing;
    3. for `click`, call `highlight(id, 600)` and wait 600 ms first;
    4. run `window.__agent[name](...args)` via `executeScript({world:"ISOLATED"})`, or `chrome.tabs.goBack` / `chrome.tabs.update` for `go_back` / `go_to`;
    5. settle (`settleDone`, 10 s cap) and re-inject after navigation;
    6. `reply{id, ok, result|error, error_kind, url:(await chrome.tabs.get(agentTabId)).url, opened_new_tab}`. A `page_tools` result `{ok:false, error}` becomes `ok:false, error_kind:"action"`. An `executeScript` failure (page navigated mid-call, frame gone) becomes `ok:false, error_kind:"page"`.
  - Tab events:
    - `tabs.onCreated` adopts per `shouldAdoptTab` during an action;
    - `tabs.onRemoved` on `agentTabId` makes the next reply `error_kind:"tab_gone"`.
  - `go_back` follows `goBackTarget`; the "opener" outcome closes the agent tab and switches to its opener.
  - Host `narrate` / `ask` / `confirm` / `wait_for_user` / `status` / `finished` / `error` are forwarded to the panel. Panel `answer` / `confirm_result` / `user_done` / `stop` are forwarded to the host. Panel disconnect → `port.disconnect()` on the native port, which makes Chrome end the host.
- [ ] **Step 1: Write failing tests** (mocked chrome):
  - start connects native and sends `start`;
  - a `snapshot` command is answered with a reply that includes the URL from `chrome.tabs.get`;
  - an ungranted origin triggers a panel `permission` request;
  - `tabs.onRemoved` leads to `tab_gone`;
  - a stop forward;
  - panel disconnect disconnects the native port.
- [ ] **Step 2: Run; expect FAIL.** — **Step 3: Implement** (export the handler functions for tests; register listeners at the top level). — **Step 4: Run; expect PASS.**
- [ ] **Step 5: Commit** — `feat: extension service worker relays page commands`

---

### Task 8: Side panel

**Files:**
- Create: `extension/sidepanel.html`, `extension/sidepanel.js`, `extension/sidepanel.css`
- Test: `extension/tests/sidepanel.test.mjs` (pure render/decision helpers exported from `sidepanel.js`; DOM wiring is thin)

**Interfaces:**
- UI per the spec sketch:
  - goal textarea; Start and Stop buttons;
  - narration log;
  - ask block: one button per option, then "Something else" with a text field; sends `answer{id,text}`;
  - confirm block: message, Allow, Deny; sends `confirm_result{id,allowed}`;
  - wait block: instructions and "I'm done"; sends `user_done{id}`;
  - permission block: "The agent wants to continue on <origin> — Allow?"; Allow calls `chrome.permissions.request({origins:[origin+"/*"]})` from the click handler;
  - cost line "$<run> this run · $<total>/$<limit>";
  - final summary.
- Start handler:
  1. get the active tab;
  2. `startDecision`;
  3. `chrome.permissions.request` for its origin (in the click handler);
  4. if denied, message "Webpage Agent can't run on <origin> without your permission." with no worker start;
  5. else post `start` to the worker.
- Exported pure helpers: `formatCost(run,total,limit) -> string`, `askChoices(options) -> string[]` (appends "Something else").
- [ ] **Step 1: Write failing tests** for `formatCost("0.31",...)` → `"$0.31 this run · $1.27/$20.00"`, `askChoices`, and the start flow with a mocked chrome: denied permission means no `start` is posted (Review Focus 5).
- [ ] **Step 2: Run; expect FAIL.** — **Step 3: Implement.** — **Step 4: Run; expect PASS.**
- [ ] **Step 5: Commit** — `feat: side panel UI`

---

### Task 9: README and the hands-on checklist

**Files:**
- Modify: `README.md`
- Create: `docs/extension-checklist.md`

- [ ] **Step 1:** README "Chrome extension" section:
  1. Save the key (`key set`).
  2. `chrome://extensions` → Developer mode → Load unpacked → choose the `extension` folder; check that the ID shown equals `config.EXTENSION_ID`.
  3. `.venv\Scripts\python -m webpage_agent.install_host`.
  4. Open the site → click the extension icon → type a goal → Start → allow the site.

  Also: the permission rules table; how to uninstall (`install_host --uninstall`, remove the extension); and that the CLI still works.
- [ ] **Step 2:** `docs/extension-checklist.md` with the spec's manual end-to-end steps as checkboxes, each with the expected result:
  1. load and register;
  2. demo store milk run through the panel with the confirm;
  3. Spotify: "More options" opens the menu and "Add to playlist" works;
  4. Spotify playlist of N songs;
  5. remove-a-song → confirm;
  6. "Get Premium" → blocked;
  7. Stop mid-run;
  8. new origin → permission prompt;
  9. cost line updates;
  10. denied site permission → no run.
- [ ] **Step 3:** Run the full Python suite and `node --test extension/tests`; expect all pass.
- [ ] **Step 4: Commit** — `docs: extension setup and hands-on checklist`

**Manual end-to-end run** (user, after the build): follow `docs/extension-checklist.md`. Fixes found there are made on the same branch before the PR.
