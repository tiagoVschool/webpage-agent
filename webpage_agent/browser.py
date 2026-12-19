"""Playwright driver: a visible Chromium window plus the injected page_tools.js.

Page reads and actions raise playwright.sync_api.Error when the page navigates or closes under
them (the tool executor maps that to a tool error, or to UserAbort when the browser is closed).
"""
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeout
from playwright.sync_api import sync_playwright

from webpage_agent.errors import BrowserActionError  # noqa: F401  (re-exported)
from webpage_agent.config import (HEADED_BROWSER_CHANNELS, HIGHLIGHT_MS, MAX_SNAPSHOT_CHARS,
                                  PAGE_TOOLS_PATH)


class Browser:
    def __init__(self, headless: bool = False, launch_args: list[str] | None = None):
        self.headless = headless
        self.launch_args = launch_args
        self._pw = None
        self._browser = None
        self._page = None
        self._new_page = None
        self._acting = False
        self.opened_new_tab = False  # True when the last action moved the agent into a new tab

    def start(self, url: str) -> None:
        self._pw = sync_playwright().start()
        self._browser = self._launch()
        context = self._browser.new_context(no_viewport=not self.headless)
        context.add_init_script(path=str(PAGE_TOOLS_PATH))
        self._page = context.new_page()
        context.on("page", self._on_new_page)  # later tabs: target="_blank" links, window.open, ...
        self.go_to(url)

    def _launch(self):
        """Headed: first installed browser that starts (Edge, Chrome, then bundled). Headless: bundled."""
        channels = (None,) if self.headless else HEADED_BROWSER_CHANNELS
        error = None
        for channel in channels:
            try:
                return self._pw.chromium.launch(headless=self.headless, args=self.launch_args,
                                                channel=channel)
            except PlaywrightError as e:
                error = e
        raise error

    def close(self) -> None:
        try:
            if self._browser:
                self._browser.close()
        finally:
            self._browser = None
            self._page = None
            if self._pw:
                self._pw.stop()
                self._pw = None

    def __enter__(self) -> "Browser":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    @property
    def url(self) -> str:
        return self._page.url if self._page else ""

    def is_open(self) -> bool:
        try:
            return bool(self._page and self._browser and not self._page.is_closed()
                        and self._browser.is_connected())
        except Exception:
            return False

    def _on_new_page(self, page) -> None:
        # Follow only a tab our own action opened from the page we're on: never an unprompted
        # pop-up, nor a tab the user opened themselves.
        if self._acting and page.opener() is self._page:
            self._new_page = page

    def _settle(self) -> None:
        self._page.wait_for_timeout(150)  # let a scheduled click/submit start navigating
        if self._new_page is not None:  # the action opened a new tab: work in it from now on
            self._page, self._new_page = self._new_page, None
            self._page.bring_to_front()
            self.opened_new_tab = True
        try:
            self._page.wait_for_load_state("load", timeout=10_000)
        except PlaywrightTimeout:
            pass
        self._page.wait_for_timeout(300)

    def _js(self, method: str, *args):
        return self._page.evaluate("([m, a]) => window.__agent[m](...a)", [method, list(args)])

    def _obj(self, method: str, *args) -> dict:
        result = self._js(method, *args)
        if not isinstance(result, dict):
            raise PlaywrightError(f"the page did not answer {method}; it may have changed")
        return result

    def _act(self, method: str, *args) -> None:
        self.opened_new_tab = False
        self._acting = True
        try:
            result = self._obj(method, *args)
            if not result.get("ok"):
                raise BrowserActionError(result.get("error", "action failed"))
            self._settle()
        finally:
            self._acting = False
            self._new_page = None

    def snapshot(self, max_chars: int = MAX_SNAPSHOT_CHARS) -> str:
        return self._obj("snapshot", max_chars)["text"]

    def evaluate(self, expression: str):
        """Run a JavaScript expression or function source in the current page; return its result."""
        return self._page.evaluate(expression)

    def describe(self, element_id: int) -> dict | None:
        return self._js("describe", element_id)

    def page_info(self) -> dict:
        return self._obj("pageInfo")

    def click(self, element_id: int) -> None:
        if not self.headless:
            self._js("highlight", element_id, HIGHLIGHT_MS)
            self._page.wait_for_timeout(HIGHLIGHT_MS)
        self._act("click", element_id)

    def type_text(self, element_id: int, text: str, press_enter: bool) -> None:
        self._act("type", element_id, text, press_enter)

    def select_option(self, element_id: int, option: str) -> None:
        self._act("select", element_id, option)

    def scroll(self, direction: str) -> None:
        self._act("scroll", direction)

    def go_back(self) -> None:
        if self._page.go_back() is None:  # no history: if an action opened this tab, close it
            opener = self._page.opener()     # and return to the page that opened it (never another)
            if opener is not None and not opener.is_closed():
                self._page.close()
                self._page = opener
                self._page.bring_to_front()
        self._settle()

    def go_to(self, url: str) -> None:
        self._page.goto(url)
        self._settle()
