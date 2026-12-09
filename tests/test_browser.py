from urllib.parse import quote

import pytest

from helpers import find_id
from playwright.sync_api import Error as PlaywrightError

from webpage_agent.browser import Browser, BrowserActionError


def test_snapshot_lists_numbered_elements(browser, demo_url):
    browser.start(f"{demo_url}/index.html")
    snap = browser.snapshot()
    assert snap.startswith(f"URL: {demo_url}/index.html")
    assert "# Green Valley Farmers Market" in snap
    for needle in ['textbox "Search products"', 'button "Search"', 'link "Dairy"']:
        assert find_id(snap, needle) >= 1


def test_type_and_enter_submits_search(browser, demo_url):
    browser.start(f"{demo_url}/index.html")
    box = find_id(browser.snapshot(), 'textbox "Search products"')
    browser.type_text(box, "2% milk", press_enter=True)
    assert "search.html" in browser.url
    assert 'link "Hillside Dairy 2% Reduced Fat Milk"' in browser.snapshot()


def test_click_link_navigates(browser, demo_url):
    browser.start(f"{demo_url}/index.html")
    browser.click(find_id(browser.snapshot(), 'link "Dairy"'))
    assert "# Dairy" in browser.snapshot()


def test_product_text_and_select(browser, demo_url):
    browser.start(f"{demo_url}/product.html?id=milk-2pct")
    snap = browser.snapshot()
    assert "$3.99" in snap and 'options=["Half-gallon — $3.99", "Quart — $2.29"]' in snap
    browser.select_option(find_id(snap, 'combobox "Size"'), "Quart")
    assert 'value="Quart — $2.29"' in browser.snapshot()


def test_disabled_option_raises(browser, demo_url):
    browser.start(f"{demo_url}/product.html?id=milk-skim")
    snap = browser.snapshot()
    assert "Out of stock" in snap
    with pytest.raises(BrowserActionError, match="disabled"):
        browser.select_option(find_id(snap, 'combobox "Size"'), "Gallon")


def test_unknown_element_raises(browser, demo_url):
    browser.start(f"{demo_url}/index.html")
    browser.snapshot()
    with pytest.raises(BrowserActionError, match="9999"):
        browser.click(9999)


def test_truncation_and_scroll(browser, demo_url):
    browser.start(f"{demo_url}/index.html")
    links = "".join(f'<p><a href="#{i}">Item {i}</a></p>' for i in range(400))
    browser.go_to("data:text/html," + quote(f"<h1>Long</h1>{links}"))
    snap = browser.snapshot(max_chars=2000)
    assert len(snap) <= 2100 and snap.rstrip().endswith("(more below — use scroll down)")
    assert 'link "Item 0"' in snap and "more above" not in snap
    browser.scroll("down")
    snap = browser.snapshot(max_chars=2000)
    assert 'link "Item 0"' not in snap
    assert snap.splitlines()[2:4] == ["", "… (more above — use scroll up)"]
    browser.scroll("up")
    assert "more above" not in browser.snapshot(max_chars=2000)


def test_highlight_scrolls_element_into_view(browser, demo_url):
    browser.start(f"{demo_url}/index.html")
    links = "".join(f'<p><a href="#{i}">Item {i}</a></p>' for i in range(400))
    browser.go_to("data:text/html," + quote(f"<h1>Long</h1>{links}"))
    n = find_id(browser.snapshot(max_chars=100_000), 'link "Item 399"')
    browser._js("highlight", n, 10)
    assert 'link "Item 399"' in browser.snapshot(max_chars=2000)


def test_describe_reports_element_info(browser, demo_url):
    browser.start(f"{demo_url}/checkout.html")
    info = browser.describe(find_id(browser.snapshot(), 'button "Place order"'))
    assert info["tag"] == "button" and info["name"] == "Place order" and info["text"] == "Place order"
    assert browser.page_info()["heading"] == "Checkout"
    assert browser.page_info()["paymentFields"] is False


def test_describe_reports_visible_text_and_href(browser, demo_url):
    browser.start(f"{demo_url}/index.html")
    html = ('<button aria-label="Submit">Place   your\n order</button><a href="#">Complete</a>'
            '<a href="/orders">Orders</a><a href="javascript:void(0)">Buy</a>'
            '<select aria-label="Ship"><option>Pay later</option><option selected>Standard</option></select>'
            f'<button>{"x" * 300}</button>')
    browser.go_to("data:text/html," + quote(html))
    snap = browser.snapshot()
    info = browser.describe(find_id(snap, 'button "Submit"'))
    assert info["name"] == "Submit" and info["text"] == "Place your order" and info["href"] == ""
    assert browser.describe(find_id(snap, 'link "Complete"'))["href"] == browser.url + "#"
    assert browser.describe(find_id(snap, 'link "Orders"'))["href"] == "/orders"  # a data: base cannot resolve it
    assert browser.describe(find_id(snap, 'link "Buy"'))["href"] == "javascript:void(0)"
    assert browser.describe(find_id(snap, 'combobox "Ship"'))["text"] == "Standard"
    assert len(browser.describe(find_id(snap, 'button "xxx'))["text"]) == 200


PAYMENT_FIELD_PAGES = [
    ('<input autocomplete="cc-number">', True),
    ("<label>Expiry date <input></label>", True),
    ('<input placeholder="Security code">', True),
    ('<input name="cardnumber">', True),
    ('<input id="cvv">', True),
    ('<input aria-label="Credit card">', True),
    ('<iframe title="Secure card payment input frame"></iframe>', True),
    ('<iframe src="about:blank#stripe"></iframe>', True),
    ('<iframe title="Secure payment input frame" style="display:none"></iframe>', False),
    ('<input type="hidden" autocomplete="cc-number">', False),
    ('<input autocomplete="cc-number" style="display:none">', False),
    ('<label>Email <input type="email"></label><input aria-label="Search">', False),
]


def test_page_info_reports_payment_fields(browser, demo_url):
    browser.start(f"{demo_url}/index.html")
    for html, expected in PAYMENT_FIELD_PAGES:
        browser.go_to("data:text/html," + quote(f"<h1>Billing</h1>{html}"))
        assert browser.page_info()["paymentFields"] is expected, html


def test_label_wrapped_inputs_use_label_text(browser, demo_url):
    browser.start(f"{demo_url}/index.html")
    html = (
        '<form><label>Email <input type="email" name="em" value="a@b.c"></label>'
        '<label>Card number <input name="cc"></label>'
        '<input type="number" aria-label="Qty"><input type="search" placeholder="Find">'
        '<input type="checkbox" aria-label="Agree"><button>Go</button></form>'
    )
    browser.go_to("data:text/html," + quote(html))
    snap = browser.snapshot()
    assert 'textbox "Email" value="a@b.c"' in snap
    assert 'textbox "Card number"' in snap
    assert 'spinbutton "Qty"' in snap and 'searchbox "Find"' in snap
    assert 'checkbox "Agree"' in snap
    info = browser.describe(find_id(snap, 'textbox "Email"'))
    assert info["label"] == "Email" and info["fieldName"] == "em" and info["inForm"] is True
    assert info["type"] == "email" and info["value"] == "a@b.c" and info["isSubmit"] is False
    assert info["autocomplete"] == "" and info["disabled"] is False
    assert browser.describe(find_id(snap, 'button "Go"'))["isSubmit"] is True
    assert browser.describe(9999) is None


class _FakeChromium:
    def __init__(self, working):
        self.working, self.tried = working, []

    def launch(self, headless, args=None, channel=None):
        self.tried.append(channel)
        if channel not in self.working:
            raise PlaywrightError(f"BrowserType.launch: no {channel}")
        return f"browser:{channel}"


def _launch_with(working, headless):
    from types import SimpleNamespace
    b = Browser(headless=headless)
    chromium = _FakeChromium(working)
    b._pw = SimpleNamespace(chromium=chromium)
    return b._launch(), chromium.tried


def test_headed_launch_prefers_installed_edge_then_chrome():
    assert _launch_with({"msedge"}, headless=False) == ("browser:msedge", ["msedge"])
    assert _launch_with({"chrome"}, headless=False) == ("browser:chrome", ["msedge", "chrome"])
    assert _launch_with({None}, headless=False) == ("browser:None", ["msedge", "chrome", None])


def test_headless_launch_uses_bundled_browser_only():
    assert _launch_with({None}, headless=True) == ("browser:None", [None])


def test_launch_raises_last_error_when_nothing_starts():
    with pytest.raises(PlaywrightError, match="no None"):
        _launch_with(set(), headless=False)


def _new_tab_page(target_url: str) -> str:
    return "data:text/html," + quote(
        f'<h1>Results</h1><p><a href="{target_url}" target="_blank">Open cart in a new tab</a></p>')


def test_click_that_opens_new_tab_follows_it(browser, demo_url):
    browser.start(f"{demo_url}/index.html")
    browser.go_to(_new_tab_page(f"{demo_url}/cart.html"))
    browser.click(find_id(browser.snapshot(), 'link "Open cart in a new tab"'))
    assert browser.url == f"{demo_url}/cart.html"
    assert "# Your cart" in browser.snapshot()


def test_go_back_from_new_tab_returns_to_opener_and_closes_it(browser, demo_url):
    browser.start(f"{demo_url}/index.html")
    browser.go_to(_new_tab_page(f"{demo_url}/cart.html"))
    browser.click(find_id(browser.snapshot(), 'link "Open cart in a new tab"'))
    browser.go_back()
    assert browser.url.startswith("data:text/html")
    assert "# Results" in browser.snapshot()
    assert len(browser._page.context.pages) == 1


def test_go_back_within_a_tab_still_uses_history(browser, demo_url):
    browser.start(f"{demo_url}/index.html")
    browser.click(find_id(browser.snapshot(), 'link "Dairy"'))
    browser.go_back()
    assert browser.url == f"{demo_url}/index.html"


def test_describe_returns_resolved_href(browser, demo_url):
    browser.start(f"{demo_url}/index.html")
    browser._page.set_content('<a href="#more">X</a><a href="  /cart.html ">Y</a>')
    snap = browser.snapshot()
    assert browser.describe(find_id(snap, 'link "X"'))["href"] == f"{demo_url}/index.html#more"
    assert browser.describe(find_id(snap, 'link "Y"'))["href"] == f"{demo_url}/cart.html"


def test_describe_reports_raw_href_with_base_tag(browser, demo_url):
    browser.start(f"{demo_url}/index.html")
    browser._page.set_content('<base href="https://example.com/"><a href="#">X</a>')
    info = browser.describe(find_id(browser.snapshot(), 'link "X"'))
    assert info["rawHref"] == "#" and info["href"].startswith("https://example.com/")


def test_popup_opened_by_page_outside_an_action_is_ignored(browser, demo_url):
    browser.start(f"{demo_url}/index.html")
    browser._page.evaluate("url => window.open(url)", f"{demo_url}/cart.html")  # e.g. an ad pop-up
    browser._page.wait_for_timeout(500)
    browser.scroll("down")
    assert browser.url == f"{demo_url}/index.html"
    assert browser.opened_new_tab is False


def test_tab_opened_by_someone_else_is_ignored(browser, demo_url):
    browser.start(f"{demo_url}/index.html")
    other = browser._page.context.new_page()  # e.g. the user opening a tab themselves
    other.goto(f"{demo_url}/cart.html")
    browser.click(find_id(browser.snapshot(), 'link "Dairy"'))
    assert "# Dairy" in browser.snapshot()


def test_go_back_never_jumps_to_an_unrelated_tab(browser, demo_url):
    browser.start(f"{demo_url}/index.html")
    unrelated = browser._page.context.new_page()  # e.g. a tab the user opened
    unrelated.goto(f"{demo_url}/checkout.html")
    browser.go_to(_new_tab_page(f"{demo_url}/cart.html"))
    opener = browser._page
    browser.click(find_id(browser.snapshot(), 'link "Open cart in a new tab"'))
    opener.close()  # the page that opened the agent's tab is gone
    browser.go_back()
    assert browser.url == f"{demo_url}/cart.html"  # stays put instead of switching to `unrelated`
    assert not unrelated.is_closed()


def test_opened_new_tab_flag_set_only_by_that_action(browser, demo_url):
    browser.start(f"{demo_url}/index.html")
    browser.go_to(_new_tab_page(f"{demo_url}/cart.html"))
    browser.click(find_id(browser.snapshot(), 'link "Open cart in a new tab"'))
    assert browser.opened_new_tab is True
    browser.scroll("down")
    assert browser.opened_new_tab is False
