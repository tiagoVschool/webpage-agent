"""ExtensionBrowser and PanelIO: the Browser and UserIO interfaces as relays to the extension."""

from webpage_agent.config import MAX_SNAPSHOT_CHARS
from webpage_agent.errors import BrowserActionError, PageError
from webpage_agent.native_messaging import Channel


class ExtensionBrowser:
    def __init__(self, channel: Channel, start_url: str, timeout: float = 30.0):
        self._channel = channel
        self._timeout = timeout
        self._url = start_url
        self._open = True
        self.opened_new_tab = False

    @property
    def url(self) -> str:
        return self._url  # taken from chrome.tabs by the extension, never from page JS

    def is_open(self) -> bool:
        return self._open

    def _call(self, command: str, action: bool = False, **fields):
        try:
            reply = self._channel.request(command, timeout=self._timeout, **fields)
        except TimeoutError:
            raise PageError("the browser action failed") from None
        if isinstance(reply.get("url"), str):
            self._url = reply["url"]
        if action:
            self.opened_new_tab = reply.get("opened_new_tab") is True
        if reply.get("ok") is not True:
            kind = reply.get("error_kind")
            if kind == "action":
                raise BrowserActionError(str(reply.get("error") or "action failed"))
            if kind == "tab_gone":
                self._open = False
                raise PageError("the tab is gone")
            raise PageError("the browser action failed")  # page text never reaches the message
        return reply.get("result")

    def _obj(self, command: str, **fields) -> dict:
        result = self._call(command, **fields)
        if not isinstance(result, dict):
            raise PageError("the browser action failed")
        return result

    def snapshot(self, max_chars: int = MAX_SNAPSHOT_CHARS) -> str:
        text = self._obj("snapshot", max_chars=max_chars).get("text")
        if not isinstance(text, str):
            raise PageError("the browser action failed")
        return text

    def describe(self, element_id: int) -> dict | None:
        result = self._call("describe", element_id=element_id)
        return result if isinstance(result, dict) else None

    def page_info(self) -> dict:
        return self._obj("pageInfo")

    def click(self, element_id: int) -> None:
        self._call("click", True, element_id=element_id)

    def type_text(self, element_id: int, text: str, press_enter: bool) -> None:
        self._call("type", True, element_id=element_id, text=text, press_enter=press_enter)

    def select_option(self, element_id: int, option: str) -> None:
        self._call("select", True, element_id=element_id, option=option)

    def scroll(self, direction: str) -> None:
        self._call("scroll", True, direction=direction)

    def go_back(self) -> None:
        self._call("go_back", True)

    def go_to(self, url: str) -> None:
        self._call("go_to", True, url=url)


class PanelIO:
    def __init__(self, channel: Channel):
        self._channel = channel

    def narrate(self, text: str) -> None:
        self._channel.send("narrate", text=text)

    info = narrate

    def ask(self, question: str, options: list[str]) -> str:
        text = self._channel.request("ask", timeout=None, question=question,
                                     options=options).get("text", "")
        return "" if text is None else str(text)

    def confirm(self, message: str) -> bool:
        return self._channel.request("confirm", timeout=None, message=message).get("allowed") is True

    def wait_for_enter(self, instructions: str) -> None:
        self._channel.request("wait_for_user", timeout=None, instructions=instructions)
