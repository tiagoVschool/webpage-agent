from urllib.parse import quote

import pytest

from helpers import find_id
from webpage_agent.browser import BrowserActionError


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
    assert 'link "Item 0"' in snap
    browser.scroll("down")
    assert 'link "Item 0"' not in browser.snapshot(max_chars=2000)


def test_describe_reports_element_info(browser, demo_url):
    browser.start(f"{demo_url}/checkout.html")
    info = browser.describe(find_id(browser.snapshot(), 'button "Place order"'))
    assert info["tag"] == "button" and info["name"] == "Place order"
    assert browser.page_info()["heading"] == "Checkout"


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
