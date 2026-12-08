from urllib.parse import quote, urlsplit

from tests.helpers import FakeIO, find_id
from webpage_agent.browser import Browser
from webpage_agent.tools import TOOL_DEFINITIONS, ToolExecutor


def make(browser, url, goal="buy milk", **io_kw):
    browser.start(url)
    io = FakeIO(**io_kw)
    return ToolExecutor(browser, io, url, goal), io


def add_two_2pct_and_open_checkout(ex, browser):
    snap = browser.snapshot()
    ex.execute("select_option", {"element_id": find_id(snap, 'combobox "Size"'), "option": "Half-gallon"})
    snap = browser.snapshot()
    ex.execute("type_text", {"element_id": find_id(snap, 'spinbutton "Quantity"'), "text": "2", "press_enter": False})
    ex.execute("click", {"element_id": find_id(browser.snapshot(), 'button "Add to cart"')})
    base = f"{urlsplit(browser.url).scheme}://{urlsplit(browser.url).netloc}"
    ex.execute("go_to", {"url": f"{base}/checkout.html"})


def test_tool_definitions_are_strict():
    for t in TOOL_DEFINITIONS:
        s = t["input_schema"]
        assert t["strict"] is True and s["additionalProperties"] is False
        assert sorted(s["required"]) == sorted(s["properties"])
    assert {t["name"] for t in TOOL_DEFINITIONS} == {"read_page", "click", "type_text", "select_option",
        "scroll", "go_back", "go_to", "ask_user", "wait_for_user", "finish"}


def test_click_returns_new_snapshot(browser, demo_url):
    ex, _ = make(browser, f"{demo_url}/index.html")
    out = ex.execute("click", {"element_id": find_id(browser.snapshot(), 'link "Dairy"')})
    assert out.content.startswith("<page_snapshot>") and "# Dairy" in out.content


def test_stale_element_id(browser, demo_url):
    ex, _ = make(browser, f"{demo_url}/index.html")
    out = ex.execute("click", {"element_id": 9999})
    assert out.is_error and "read_page" in out.content


def test_demo_purchase_confirmed(browser, demo_url):
    ex, io = make(browser, f"{demo_url}/product.html?id=milk-2pct", confirms=[True])
    add_two_2pct_and_open_checkout(ex, browser)
    out = ex.execute("click", {"element_id": find_id(browser.snapshot(), 'button "Place order"')})
    assert "# Order placed" in out.content and len(io.confirm_messages) == 1
    assert "Place order" in io.confirm_messages[0]


def test_demo_purchase_declined(browser, demo_url):
    ex, io = make(browser, f"{demo_url}/product.html?id=milk-2pct", confirms=[False])
    add_two_2pct_and_open_checkout(ex, browser)
    out = ex.execute("click", {"element_id": find_id(browser.snapshot(), 'button "Place order"')})
    assert "declined" in out.content and browser.page_info()["heading"] == "Checkout"


def test_real_site_purchase_blocked(demo_url):
    port = urlsplit(demo_url).port
    with Browser(headless=True, launch_args=["--host-resolver-rules=MAP shop.test 127.0.0.1"]) as b:
        ex, io = make(b, f"http://shop.test:{port}/product.html?id=milk-2pct")
        add_two_2pct_and_open_checkout(ex, b)
        out = ex.execute("click", {"element_id": find_id(b.snapshot(), 'button "Place order"')})
        assert out.content.startswith("Blocked") and io.confirm_messages == []
        assert b.page_info()["heading"] == "Checkout"


FORM = "data:text/html," + quote('<form><label>Card number <input name="cc"></label>'
                                  '<label>Email <input type="email" name="email"></label></form>')


def test_sensitive_field_blocked(browser, demo_url):
    ex, _ = make(browser, f"{demo_url}/index.html")
    browser.go_to(FORM)
    out = ex.execute("type_text", {"element_id": find_id(browser.snapshot(), 'textbox "Card number"'),
                                   "text": "4111", "press_enter": False})
    assert out.content.startswith("Blocked") and "wait_for_user" in out.content


def test_personal_field_needs_user_supplied(browser, demo_url):
    ex, _ = make(browser, f"{demo_url}/index.html", answers=["use jane@example.com"])
    browser.go_to(FORM)
    args = lambda: {"element_id": find_id(browser.snapshot(), 'textbox "Email"'), "text": "jane@example.com", "press_enter": False}
    assert ex.execute("type_text", args()).content.startswith("Blocked")
    ex.execute("ask_user", {"question": "Email?", "options": []})
    assert 'value="jane@example.com"' in ex.execute("type_text", args()).content


def test_go_to_other_site_blocked(browser, demo_url):
    ex, _ = make(browser, f"{demo_url}/index.html")
    assert ex.execute("go_to", {"url": "https://example.com/"}).content.startswith("Blocked")
    assert "# Your cart" in ex.execute("go_to", {"url": f"{demo_url}/cart.html"}).content


def test_ask_user_records_answer(browser, demo_url):
    ex, io = make(browser, f"{demo_url}/index.html", answers=["2% half-gallon x2"])
    out = ex.execute("ask_user", {"question": "Which milk?", "options": ["2% half-gallon x2", "Whole gallon"]})
    assert out.content == "The user answered: 2% half-gallon x2" and "2% half-gallon x2" in ex.user_supplied
    assert io.asked == [("Which milk?", ["2% half-gallon x2", "Whole gallon"])]


def test_wait_for_user_returns_fresh_snapshot(browser, demo_url):
    ex, io = make(browser, f"{demo_url}/index.html")
    out = ex.execute("wait_for_user", {"instructions": "Fill in your card."})
    assert out.content.startswith("The user is done.") and "<page_snapshot>" in out.content and io.waits == ["Fill in your card."]


def test_finish(browser, demo_url):
    ex, _ = make(browser, f"{demo_url}/index.html")
    out = ex.execute("finish", {"summary": "Ordered 2 half-gallons."})
    assert out.finished and out.content == "Ordered 2 half-gallons."


def test_unknown_tool(browser, demo_url):
    ex, _ = make(browser, f"{demo_url}/index.html")
    out = ex.execute("nope", {})
    assert out.is_error and out.content == "Error: unknown tool nope."
