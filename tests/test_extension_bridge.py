import pytest

from webpage_agent.browser import BrowserActionError as BrowserReexport
from webpage_agent.errors import BrowserActionError, PageError
from webpage_agent.extension_bridge import ExtensionBrowser, PanelIO
from webpage_agent.terminal import UserAbort


class FakeChannel:
    def __init__(self, replies=()):
        self.replies = list(replies)
        self.sent = []  # (type, fields) for send and request alike
        self.timeouts = []

    def send(self, type, **fields):
        self.sent.append((type, fields))

    def request(self, type, timeout=None, **fields):
        self.sent.append((type, fields))
        self.timeouts.append(timeout)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def ok(result=None, url="https://shop.test/a", **extra):
    return {"ok": True, "result": result, "url": url, **extra}


def browser(*replies):
    ch = FakeChannel(replies)
    return ExtensionBrowser(ch, "https://shop.test/"), ch


def test_browser_action_error_still_importable_from_browser():
    assert BrowserReexport is BrowserActionError


def test_snapshot_sends_command_and_returns_text():
    b, ch = browser(ok({"text": "hello", "url": "x", "title": "t"}))
    assert b.snapshot(500) == "hello"
    assert ch.sent == [("snapshot", {"max_chars": 500})]
    assert ch.timeouts == [30.0]


def test_describe_returns_dict_or_none():
    b, ch = browser(ok({"name": "Buy"}), ok(None))
    assert b.describe(3) == {"name": "Buy"}
    assert b.describe(4) is None
    assert ch.sent == [("describe", {"element_id": 3}), ("describe", {"element_id": 4})]


def test_page_info():
    info = {"url": "u", "title": "t", "heading": "h", "paymentFields": False}
    b, ch = browser(ok(info))
    assert b.page_info() == info
    assert ch.sent == [("pageInfo", {})]


def test_actions_send_exact_commands():
    b, ch = browser(*[ok({"ok": True}) for _ in range(6)])
    b.click(1)
    b.type_text(2, "hi", True)
    b.select_option(3, "Red")
    b.scroll("down")
    b.go_back()
    b.go_to("https://shop.test/b")
    assert ch.sent == [
        ("click", {"element_id": 1}),
        ("type", {"element_id": 2, "text": "hi", "press_enter": True}),
        ("select", {"element_id": 3, "option": "Red"}),
        ("scroll", {"direction": "down"}),
        ("go_back", {}),
        ("go_to", {"url": "https://shop.test/b"}),
    ]


def test_url_follows_latest_reply():
    b, _ = browser(ok({"text": ""}, url="https://shop.test/one"),
                   ok({"ok": True}, url="https://shop.test/two"))
    assert b.url == "https://shop.test/"
    b.snapshot()
    assert b.url == "https://shop.test/one"
    b.click(1)
    assert b.url == "https://shop.test/two"


def test_opened_new_tab_set_by_actions_only():
    b, _ = browser(ok({"ok": True}, opened_new_tab=True),
                   ok({"text": ""}, opened_new_tab=False),
                   ok({"name": "x"}, opened_new_tab=False),
                   ok({"url": "", "title": ""}, opened_new_tab=False))
    assert b.opened_new_tab is False
    b.click(1)
    assert b.opened_new_tab is True
    b.snapshot()
    b.describe(1)
    b.page_info()
    assert b.opened_new_tab is True  # only the caller resets it
    b.opened_new_tab = False
    assert b.opened_new_tab is False


def test_action_error_maps_to_browser_action_error():
    b, _ = browser({"ok": False, "error_kind": "action", "error": "element 5 not found",
                    "url": "https://shop.test/z"})
    with pytest.raises(BrowserActionError, match="element 5 not found"):
        b.click(5)
    assert b.is_open() and b.url == "https://shop.test/z"


def test_a_late_action_reply_reaches_the_model_as_is():
    from webpage_agent.tools import ToolExecutor
    late = "the page did not respond; the action may still have happened"
    b, _ = browser(ok({"tag": "button", "role": "button", "name": "Add"}),  # describe
                   ok({"title": "Shop", "heading": "", "paymentFields": False}),  # pageInfo
                   {"ok": False, "error_kind": "action", "error": late, "url": "https://shop.test/a"})
    out = ToolExecutor(b, object(), "https://shop.test/", "add it").execute("click", {"element_id": 3})
    assert out.is_error and out.content == f"Error: {late}. Call read_page to see the current page."


def test_tab_gone_closes_and_raises_page_error():
    b, _ = browser({"ok": False, "error_kind": "tab_gone", "error": "tab closed"})
    assert b.is_open()
    with pytest.raises(PageError):
        b.snapshot()
    assert b.is_open() is False


def test_other_failure_is_page_error_and_browser_stays_open():
    b, _ = browser({"ok": False, "error_kind": "page", "error": "secret page text"},
                   {"ok": False})
    for _ in range(2):
        with pytest.raises(PageError) as e:
            b.snapshot()
        assert "secret" not in str(e.value)
    assert b.is_open()


def test_command_timeout_raises_page_error():
    b, _ = browser(TimeoutError("no reply"))
    with pytest.raises(PageError, match="the browser action failed"):
        b.click(1)
    assert b.is_open()


def test_user_abort_propagates():
    b, _ = browser(UserAbort())
    with pytest.raises(UserAbort):
        b.snapshot()


def test_panel_narrate_and_info_send():
    ch = FakeChannel()
    io = PanelIO(ch)
    io.narrate("one")
    io.info("two")
    assert ch.sent == [("narrate", {"text": "one"}), ("narrate", {"text": "two"})]


def test_panel_ask_round_trip_waits_forever():
    ch = FakeChannel([{"text": "blue"}])
    assert PanelIO(ch).ask("Color?", ["red", "blue"]) == "blue"
    assert ch.sent == [("ask", {"question": "Color?", "options": ["red", "blue"]})]
    assert ch.timeouts == [None]


@pytest.mark.parametrize("reply,expected", [({}, ""), ({"text": None}, ""), ({"text": 5}, "5"),
                                            ({"text": "ok"}, "ok")])
def test_panel_ask_tolerates_missing_or_odd_text(reply, expected):
    assert PanelIO(FakeChannel([reply])).ask("q", []) == expected


@pytest.mark.parametrize("reply,expected", [({"allowed": True}, True), ({"allowed": False}, False),
                                            ({"allowed": "yes"}, False), ({"allowed": 1}, False),
                                            ({}, False)])
def test_panel_confirm(reply, expected):
    ch = FakeChannel([reply])
    assert PanelIO(ch).confirm("ok?") is expected
    assert ch.sent == [("confirm", {"message": "ok?"})]
    assert ch.timeouts == [None]


def test_panel_wait_for_enter():
    ch = FakeChannel([{}])
    PanelIO(ch).wait_for_enter("log in")
    assert ch.sent == [("wait_for_user", {"instructions": "log in"})]
    assert ch.timeouts == [None]


def test_panel_abort_propagates():
    with pytest.raises(UserAbort):
        PanelIO(FakeChannel([UserAbort()])).confirm("ok?")


def test_real_channel_keeps_element_id_apart_from_request_id():
    import os
    import threading

    from webpage_agent.native_messaging import Channel, read_message, write_message

    to_ext_r, to_ext_w = os.pipe()
    from_ext_r, from_ext_w = os.pipe()
    ext_in, ext_out = os.fdopen(to_ext_r, "rb"), os.fdopen(from_ext_w, "wb")
    host_out, host_in = os.fdopen(to_ext_w, "wb"), os.fdopen(from_ext_r, "rb")
    received = []

    def extension():
        msg = read_message(ext_in)
        received.append(msg)
        write_message(ext_out, {"type": "reply", "id": msg["id"], "ok": True, "result": msg})

    t = threading.Thread(target=extension, daemon=True)
    t.start()
    ch = Channel(host_in, host_out)
    ch.start()
    ch._next_id = 77
    b = ExtensionBrowser(ch, "https://shop.test/", timeout=5)
    b.click(3)
    t.join(5)
    assert received[0]["element_id"] == 3
    assert received[0]["id"] == 77
    for f in (host_out, ext_out, ext_in, host_in):
        f.close()
