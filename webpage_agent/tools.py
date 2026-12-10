"""Claude tool definitions and the executor that applies the safety guards."""
import inspect
import logging
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError

from webpage_agent import guards
from webpage_agent.browser import Browser
from webpage_agent.errors import BrowserActionError, PageError
from webpage_agent.terminal import UserAbort, UserIO


def wrap_snapshot(text: str) -> str:
    # Page text must not be able to close (or reopen) the wrapper.
    text = re.sub(r"<(/?)page_snapshot", r"<\1_page_snapshot", text, flags=re.I)
    return f"<page_snapshot>\n{text}\n</page_snapshot>"


def _tool(name: str, description: str, properties: dict | None = None) -> dict:
    properties = properties or {}
    return {
        "name": name,
        "description": description,
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        },
    }


_ID = {"type": "integer", "description": "Element number from the latest page snapshot."}
_STR = {"type": "string"}

TOOL_DEFINITIONS: list[dict] = [
    _tool("read_page", "Return the current page as a numbered snapshot."),
    _tool("click", "Click an element. Returns the new page snapshot.", {"element_id": _ID}),
    _tool(
        "type_text",
        "Type text into a field, optionally pressing Enter. Returns the new page snapshot.",
        {"element_id": _ID, "text": _STR, "press_enter": {"type": "boolean"}},
    ),
    _tool(
        "select_option",
        "Choose an option in a dropdown. Returns the new page snapshot.",
        {"element_id": _ID, "option": _STR},
    ),
    _tool(
        "scroll",
        "Scroll the page. Returns the new page snapshot.",
        {"direction": {"type": "string", "enum": ["up", "down"]}},
    ),
    _tool("go_back", "Go to the previous page. Returns the new page snapshot."),
    _tool("go_to", "Open a URL on the same site. Returns the new page snapshot.", {"url": _STR}),
    _tool(
        "ask_user",
        "Ask the user a question with suggested answers. Returns their answer.",
        {"question": _STR, "options": {"type": "array", "items": {"type": "string"}}},
    ),
    _tool(
        "wait_for_user",
        "Hand the browser to the user for a step only they should do. Returns the page when they are done.",
        {"instructions": _STR},
    ),
    _tool("finish", "End the task with a short summary for the user.", {"summary": _STR}),
]


@dataclass
class ToolOutcome:
    content: str
    is_error: bool = False
    finished: bool = False


_STALE = ("Error: element {id} is not on the current page (numbers change after every page "
          "update). Call read_page.")
_DECLINED = ("The user declined this purchase step. Ask what they want to do instead, "
             "or call finish.")
_BLOCKED_PURCHASE = ("Blocked: this looks like the final purchase step on a real site. Do not do "
                     "it. Summarize the cart and total for the user, then call wait_for_user so "
                     "they can finish it themselves, or call finish.")
_BLOCKED_SENSITIVE = ("Blocked: this field asks for payment details, a password or an ID number. "
                      "Call wait_for_user and ask the user to fill it in themselves.")
_BLOCKED_PERSONAL = ("Blocked: only type personal details the user gave you in this run. "
                     "Ask the user with ask_user first.")
_BLOCKED_ACCOUNT = ("Blocked: this would change your account settings, sign you out or cost money. "
                    "Don't do it; tell the user, then continue with the goal or call finish.")
_DECLINED_ACCOUNT = ("The user declined. Don't do this; continue with the goal or call finish.")
# The extension's refusal on an account/settings page ends with its own advice; read_page would be
# refused there too, so the usual "Call read_page" suffix is not added.
_EXTENSION_ADVICE = "Use go_back, or wait_for_user if the user needs to do something here."
_TEXT_INPUT_TYPES = {"", "text", "search", "email", "tel", "url", "password", "number"}


def _is_text_entry(el: dict) -> bool:
    tag, kind = str(el.get("tag") or ""), str(el.get("type") or "").lower()
    if tag == "textarea":
        return True
    if tag == "input":
        return kind in _TEXT_INPUT_TYPES
    return el.get("role") in ("textbox", "searchbox")  # e.g. contenteditable with a textbox role


def _strip_www(netloc: str) -> str:
    return netloc[4:] if netloc.lower().startswith("www.") else netloc


# ---- run log: which step ran and what came of it, never what the user typed or answered ----

_log = logging.getLogger("webpage_agent.tools")
_PRIVATE_RESULTS = {"ask_user", "wait_for_user", "finish"}  # results carry the user's words
# Results whose wording is the app's own (this file's and the extension worker's fixed messages); only
# these are logged word for word. Anything else, e.g. a page_tools error quoting the page, is not.
_FIXED_RESULT_RE = re.compile(
    r"^(Blocked: |The user declined|Error: (invalid input for |"
    r"element \d+ is (not on the current page|not a text field|disabled|not a dropdown)|"
    r"no element \d+ on the current page|the tab is on |the user didn't answer in time about |still on |"
    r"the page changed while waiting for permission|the page did not respond|the browser action failed|"
    r"the run was stopped|this page can't be used by the agent|This is an account or settings page|"
    r"that address |nothing to scroll|direction must be))")
_UNSAFE_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")


def _clean(text: str, limit: int = 160) -> str:
    """One line, no control characters (a value can't forge a log line), at most `limit` characters."""
    return _UNSAFE_CHARS_RE.sub(" ", text)[:limit]


def _where(url: str | None) -> str:
    """Only the site (scheme, host, port): a path can hold search words (/search/<words>, /wiki/<term>)
    and user:password, query and fragment can hold personal details."""
    try:
        p = urlsplit(url or "")
        host, port = p.hostname, p.port
    except ValueError:
        return ""
    if not host:
        return ""
    return _clean(f"{p.scheme}://{host}{f':{port}' if port else ''}", 200)


def _step_label(name: str, tool_input) -> str:
    if name not in _NAMES:
        return "unknown tool"
    parts = [name]
    if isinstance(tool_input, dict):
        if "element_id" in tool_input:
            el = tool_input["element_id"]
            parts.append(f"element {el}" if type(el) is int else "element ?")
        if name == "type_text":
            parts.append(f"{len(str(tool_input.get('text', '')))} characters"
                         + (", Enter" if tool_input.get("press_enter") is True else ""))
        elif name == "scroll":
            d = tool_input.get("direction")
            parts.append(d if d in ("up", "down") else "?")
        elif name == "go_to":
            parts.append(_where(str(tool_input.get("url", ""))) or "?")
    return parts[0] + (" " + ", ".join(parts[1:]) if len(parts) > 1 else "")


def _step_result(name: str, out: ToolOutcome) -> str:
    if out.finished:
        return "finished"
    if "<page_snapshot>" in out.content:
        return "ok, new tab" if out.content.startswith("The last action opened a new tab") else "ok"
    if name in _PRIVATE_RESULTS:
        return "error" if out.is_error else "ok"
    first = out.content.splitlines()[0] if out.content else ""
    if _FIXED_RESULT_RE.match(first):
        return _clean(first)
    return "error (details not logged)" if out.is_error else "done (details not logged)"


class ToolExecutor:
    def __init__(self, browser: Browser, io: UserIO, start_url: str, goal: str):
        self.browser = browser
        self.io = io
        # Scope is the start URL's site. A redirect may only add the same host with or without
        # a leading "www." (same port); any other redirect target is not trusted.
        self.start_netloc = urlsplit(start_url).netloc
        self.allowed_netlocs = {self.start_netloc}
        current = urlsplit(browser.url or "")
        if (current.scheme in ("http", "https") and current.netloc
                and current.netloc.lower() != self.start_netloc.lower()
                and _strip_www(current.netloc).lower() == _strip_www(self.start_netloc).lower()):
            self.allowed_netlocs.add(current.netloc)
        self.user_supplied: list[str] = [goal]
        self._steps = 0

    def _snap(self) -> ToolOutcome:
        note = ""
        if getattr(self.browser, "opened_new_tab", False):
            self.browser.opened_new_tab = False  # say it once
            note = "The last action opened a new tab; you are now in it. go_back closes it.\n"
        return ToolOutcome(note + wrap_snapshot(self.browser.snapshot()))

    def _purchase_guard(self, element: dict, press_enter: bool, action: str) -> ToolOutcome | None:
        # The demo-host decision uses Playwright's URL, never the page's own claim.
        page = {**self.browser.page_info(), "url": self.browser.url}
        if not guards.is_purchase_step(action, element, page, press_enter):
            return None
        if not guards.is_demo_host(page["url"]):
            return ToolOutcome(_BLOCKED_PURCHASE)
        label = page.get("heading") or page.get("title")
        name = element.get("name")
        verb = "change" if action == "select" else "click"
        if self.io.confirm(f'About to {verb} "{name}" on page "{label}". Place this order?'):
            return None
        return ToolOutcome(_DECLINED)

    def _account_guard(self, element: dict, action: str) -> ToolOutcome | None:
        if (guards.is_forbidden_account_step(action, element)
                or guards.is_forbidden_url(self.browser.url)):
            return ToolOutcome(_BLOCKED_ACCOUNT)
        return None

    def _ask_first_guard(self, element: dict, action: str) -> ToolOutcome | None:
        if not guards.is_account_change_step(action, element, self.browser.url):
            return None
        page = self.browser.page_info()
        label = page.get("heading") or page.get("title")
        if self.io.confirm(f'About to click "{element.get("name")}" on page "{label}". Allow?'):
            return None
        return ToolOutcome(_DECLINED_ACCOUNT)

    def execute(self, name: str, tool_input: dict) -> ToolOutcome:
        # One line per step in the run log (the native host writes it to host.log; the CLI shows nothing).
        self._steps += 1
        step = f"step {self._steps}: {_step_label(name, tool_input)}"
        try:
            out = self._execute(name, tool_input)
        except BaseException as e:
            _log.info("%s -> stopped (%s) | page %s", step, type(e).__name__, _where(self.browser.url))
            raise
        _log.info("%s -> %s | page %s", step, _step_result(name, out), _where(self.browser.url))
        return out

    def _execute(self, name: str, tool_input: dict) -> ToolOutcome:
        handler = getattr(self, f"_do_{name}", None) if name in _NAMES else None
        if handler is None:
            return ToolOutcome(f"Error: unknown tool {name}.", is_error=True)
        try:  # malformed or truncated input: missing, extra or non-keyword arguments
            inspect.signature(handler).bind(**tool_input)
        except TypeError:
            return ToolOutcome(f"Error: invalid input for {name}. Call the tool again with all "
                               "required fields.", is_error=True)
        try:
            return handler(**tool_input)
        except BrowserActionError as e:
            if str(e).endswith(_EXTENSION_ADVICE):
                return ToolOutcome(f"Error: {e}", is_error=True)
            return ToolOutcome(f"Error: {e}. Call read_page to see the current page.", is_error=True)
        except (PlaywrightError, PageError) as e:
            if not self.browser.is_open():  # the user closed the browser window
                raise UserAbort() from e
            # Fixed text: the Playwright message can carry page-controlled content.
            return ToolOutcome("Error: the browser action failed (the page may have changed). "
                               "Call read_page to see the current page.", is_error=True)

    def _do_read_page(self) -> ToolOutcome:
        return self._snap()

    def _do_click(self, element_id: int) -> ToolOutcome:
        el = self.browser.describe(element_id)
        if el is None:
            return ToolOutcome(_STALE.format(id=element_id), is_error=True)
        if (blocked := self._account_guard(el, "click")) is not None:
            return blocked
        if (blocked := self._purchase_guard(el, False, "click")) is not None:
            return blocked
        if (blocked := self._ask_first_guard(el, "click")) is not None:
            return blocked
        self.browser.click(element_id)
        return self._snap()

    def _do_type_text(self, element_id: int, text: str, press_enter: bool) -> ToolOutcome:
        el = self.browser.describe(element_id)
        if el is None:
            return ToolOutcome(_STALE.format(id=element_id), is_error=True)
        if not _is_text_entry(el):
            return ToolOutcome(f"Error: element {element_id} is not a text field.", is_error=True)
        if guards.is_sensitive_field(el):
            return ToolOutcome(_BLOCKED_SENSITIVE)
        if guards.is_personal_field(el) and not guards.user_supplied(text, self.user_supplied):
            return ToolOutcome(_BLOCKED_PERSONAL)
        if (blocked := self._account_guard(el, "type")) is not None:
            return blocked
        if (blocked := self._purchase_guard(el, press_enter, "type")) is not None:
            return blocked
        self.browser.type_text(element_id, text, press_enter)
        return self._snap()

    def _do_select_option(self, element_id: int, option: str) -> ToolOutcome:
        el = self.browser.describe(element_id)
        if el is None:
            return ToolOutcome(_STALE.format(id=element_id), is_error=True)
        if (blocked := self._account_guard(el, "select")) is not None:
            return blocked
        if (blocked := self._purchase_guard(el, False, "select")) is not None:
            return blocked
        self.browser.select_option(element_id, option)
        return self._snap()

    def _do_scroll(self, direction: str) -> ToolOutcome:
        self.browser.scroll(direction)
        return self._snap()

    def _do_go_back(self) -> ToolOutcome:
        self.browser.go_back()
        return self._snap()

    def _do_go_to(self, url: str) -> ToolOutcome:
        if guards.is_forbidden_url(url):
            return ToolOutcome(_BLOCKED_ACCOUNT)
        try:
            parts = urlsplit(url)
        except ValueError:
            parts = urlsplit("")
        if parts.scheme not in ("http", "https") or parts.netloc not in self.allowed_netlocs:
            return ToolOutcome(f"Blocked: go_to only allows pages on {self.start_netloc}.")
        self.browser.go_to(url)
        return self._snap()

    def _do_ask_user(self, question: str, options: list[str]) -> ToolOutcome:
        answer = self.io.ask(question, options)
        self.user_supplied.append(answer)
        return ToolOutcome(f"The user answered: {answer}")

    def _do_wait_for_user(self, instructions: str) -> ToolOutcome:
        self.io.wait_for_enter(instructions)
        return ToolOutcome("The user is done. Current page:\n" + wrap_snapshot(self.browser.snapshot()))

    def _do_finish(self, summary: str) -> ToolOutcome:
        return ToolOutcome(summary, finished=True)


_NAMES = {t["name"] for t in TOOL_DEFINITIONS}
