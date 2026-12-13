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


def _first_element(snap: str) -> str:
    return next(line for line in snap.splitlines() if line.startswith("[1] "))


_LONG_PAGE = "<h1>Long</h1>" + "".join(f'<p><a href="#{i}">Item {i}</a></p>' for i in range(400))


@pytest.mark.parametrize("layer", [
    '<ul role="menu" style="position:fixed;top:10px;left:10px"><li><button role="menuitem">Add to playlist</button></li></ul>',
    '<div role="dialog" style="position:fixed;top:10px;left:10px"><button role="menuitem">Add to playlist</button></div>',
    '<dialog open style="position:fixed;top:10px"><button role="menuitem">Add to playlist</button></dialog>',
])
def test_open_menu_at_the_end_of_a_long_page_is_listed_first(browser, demo_url, layer):
    # Sites like Spotify add an opened menu as the last element of the page, past the size cap,
    # and draw it on screen.
    browser.start(f"{demo_url}/index.html")
    browser.go_to("data:text/html," + quote(_LONG_PAGE + layer))
    snap = browser.snapshot(max_chars=2000)
    assert _first_element(snap) == '[1] menuitem "Add to playlist"'
    assert snap.count("Add to playlist") == 1
    assert 'link "Item 0"' in snap
    assert snap.index("Open menu or dialog") < snap.index("Add to playlist") < snap.index("Rest of the page")


def test_menu_inside_a_dialog_is_listed_once(browser, demo_url):
    browser.start(f"{demo_url}/index.html")
    browser.go_to("data:text/html," + quote(
        _LONG_PAGE + '<div role="dialog" style="position:fixed;top:10px;left:10px"><p>Pick one</p><ul role="menu"><li role="menuitem">Add to playlist</li></ul></div>'))
    snap = browser.snapshot(max_chars=2000)
    assert snap.count("Add to playlist") == 1 and snap.count("Open menu or dialog") == 1
    assert snap.index("Pick one") < snap.index("Add to playlist") < snap.index("Rest of the page")


def test_closed_menu_is_not_listed_first(browser, demo_url):
    browser.start(f"{demo_url}/index.html")
    browser.go_to("data:text/html," + quote(
        '<ul role="menu" style="display:none"><li><button role="menuitem">Hidden</button></li></ul>'
        '<ul role="menu" aria-hidden="true"><li><button role="menuitem">Also hidden</button></li></ul>'
        "<button>Go</button>"))
    snap = browser.snapshot()
    body = snap.split("\n\n", 1)[1]  # past the URL line, which holds the page source
    assert "menuitem" not in body and "Open menu or dialog" not in body and "Rest of the page" not in body
    assert _first_element(snap) == '[1] button "Go"'


def test_scroll_moves_an_inner_scroller_when_the_window_cannot(browser, demo_url):
    browser.start(f"{demo_url}/index.html")
    links = "".join(f'<p><a href="#{i}">Item {i}</a></p>' for i in range(200))
    browser.go_to("data:text/html," + quote(f'<div style="height:300px;overflow-y:auto">{links}</div>'))
    snap = browser.snapshot()
    assert _first_element(snap) == '[1] link "Item 0"' and "more above" not in snap
    browser.scroll("down")
    snap = browser.snapshot()
    assert 'link "Item 0"' not in snap
    assert "… (more above — use scroll up)" in snap
    browser.scroll("up")
    assert _first_element(browser.snapshot()) == '[1] link "Item 0"'


def test_scroll_prefers_the_scroller_under_the_viewport_centre(browser, demo_url):
    browser.start(f"{demo_url}/index.html")
    side = "".join(f'<p><a href="#s{i}">Side {i}</a></p>' for i in range(100))
    main = "".join(f'<p><a href="#{i}">Item {i}</a></p>' for i in range(200))
    browser.go_to("data:text/html," + quote(
        "<style>body{margin:0;overflow:hidden}</style>"
        # The side list is larger, but the main list is the one under the viewport centre.
        f'<div style="position:fixed;left:0;top:0;width:45vw;height:100vh;overflow-y:auto">{side}</div>'
        f'<div style="position:fixed;left:45vw;top:0;width:10vw;height:100vh;overflow-y:auto">{main}</div>'))
    browser.scroll("down")
    snap = browser.snapshot()
    assert 'link "Side 0"' in snap and 'link "Item 0"' not in snap


def _scroll_tops(browser, *ids):
    return [browser._page.evaluate(f"document.getElementById('{i}').scrollTop") for i in ids]


def test_scroll_moves_the_box_on_top_at_the_centre_not_the_largest(browser, demo_url):
    browser.start(f"{demo_url}/index.html")
    back = "".join(f"<p>Back {i}</p>" for i in range(300))
    drawer = "".join(f"<p>Drawer {i}</p>" for i in range(100))
    browser.go_to("data:text/html," + quote(
        "<style>body{margin:0;overflow:hidden}</style>"
        f'<div id="back" style="position:fixed;inset:0;overflow-y:auto">{back}</div>'
        # Smaller, but drawn over the larger list at the viewport centre.
        f'<div id="drawer" style="position:fixed;left:30vw;top:10vh;width:40vw;height:80vh;overflow-y:auto;'
        f'background:#fff;z-index:2">{drawer}</div>'))
    browser.scroll("down")
    back_top, drawer_top = _scroll_tops(browser, "back", "drawer")
    assert drawer_top > 0 and back_top == 0


def test_scroll_moves_the_list_in_an_open_menu_before_the_page(browser, demo_url):
    browser.start(f"{demo_url}/index.html")
    items = "".join(f'<li><button role="menuitem">Playlist {i}</button></li>' for i in range(60))
    browser.go_to("data:text/html," + quote(
        _LONG_PAGE +
        # Off-centre, like Spotify's "Add to playlist" list; the page behind can scroll too.
        f'<ul id="menu" role="menu" style="position:fixed;right:0;top:0;width:200px;height:200px;'
        f'overflow-y:auto;margin:0;background:#fff">{items}</ul>'))
    browser.scroll("down")
    assert _scroll_tops(browser, "menu") != [0]
    assert browser._page.evaluate("window.scrollY") == 0


def test_an_off_screen_drawer_is_not_an_open_menu(browser, demo_url):
    # Some sites keep a closed nav drawer in the page, moved off-screen, still marked as a dialog.
    browser.start(f"{demo_url}/index.html")
    items = "".join(f'<li><a href="#n{i}">Nav {i}</a></li>' for i in range(60))
    browser.go_to("data:text/html," + quote(
        _LONG_PAGE + f'<ul id="drawer" role="dialog" style="position:fixed;left:0;top:0;width:250px;height:300px;'
        f'overflow-y:auto;margin:0;transform:translateX(-100%)">{items}</ul>'))
    snap = browser.snapshot(max_chars=2000)
    assert "Open menu or dialog" not in snap.split("\n\n", 1)[1]
    browser.scroll("down")
    assert browser._page.evaluate("window.scrollY") > 0 and _scroll_tops(browser, "drawer") == [0]


def test_scroll_still_moves_the_page_over_a_small_box_at_the_centre(browser, demo_url):
    browser.start(f"{demo_url}/index.html")
    code = "<br>".join(f"line {i}" for i in range(100))
    browser.go_to("data:text/html," + quote(
        "<style>#code{height:40vh;overflow-y:auto}</style>"
        + "<p>Intro</p>" * 20 + f'<pre id="code">{code}</pre>' + "<p>More</p>" * 200))
    browser._page.evaluate("document.getElementById('code').scrollIntoView({block:'center'}); window.scrollTo(0, 0)")
    browser.scroll("down")
    assert browser._page.evaluate("window.scrollY") > 0 and _scroll_tops(browser, "code") == [0]


def test_scroll_with_nothing_to_scroll_is_an_action_error(browser, demo_url):
    browser.start(f"{demo_url}/index.html")
    browser.go_to("data:text/html," + quote("<h1>Short</h1><p>Nothing else here.</p>"))
    with pytest.raises(BrowserActionError, match="nothing to scroll"):
        browser.scroll("down")
    with pytest.raises(BrowserActionError, match="nothing to scroll"):
        browser.scroll("up")


def test_page_tools_loads_despite_an_element_with_id___agent(pw_page):
    from webpage_agent.config import PAGE_TOOLS_PATH
    pw_page.set_content('<div id="__agent">decoy</div><button>Go</button>')
    assert pw_page.evaluate("!!window.__agent")  # the element is reachable as window.__agent
    pw_page.add_script_tag(path=str(PAGE_TOOLS_PATH))
    assert pw_page.evaluate("typeof window.__agent.snapshot") == "function"
    assert 'button "Go"' in pw_page.evaluate("async () => (await window.__agent.snapshot(1000)).text")
    pw_page.evaluate("window.__first = window.__agent")
    pw_page.add_script_tag(path=str(PAGE_TOOLS_PATH))  # a second injection keeps the first instance
    assert pw_page.evaluate("window.__agent === window.__first")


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


TALL = "document.body.style.minHeight = '3000px'"  # so a scroll has somewhere to go


def test_popup_opened_by_page_outside_an_action_is_ignored(browser, demo_url):
    browser.start(f"{demo_url}/index.html")
    browser._page.evaluate("url => window.open(url)", f"{demo_url}/cart.html")  # e.g. an ad pop-up
    browser._page.wait_for_timeout(500)
    browser._page.evaluate(TALL)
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
    browser._page.evaluate(TALL)
    browser.scroll("down")
    assert browser.opened_new_tab is False


# ---- single-page apps: the result of an action shows the page after it has caught up ----------------

def _app(body: str) -> str:
    return "data:text/html," + quote(body)


_LATE_MENU = """
<button id="create" aria-haspopup="menu" aria-label="Create">+</button>
<script>
  // Like Spotify's Create button: nothing changes at first (the menu's code is still loading), then the menu
  // is added at the end of the page.
  document.getElementById("create").addEventListener("click", () => setTimeout(() => {
    const m = document.createElement("ul");
    m.setAttribute("role", "menu");
    m.style = "position:fixed;top:40px;left:10px";
    m.innerHTML = '<li><button role="menuitem">Playlist</button></li><li><button role="menuitem">Folder</button></li>';
    document.body.appendChild(m);
  }, 1200));
</script>"""


def test_a_menu_that_appears_late_is_in_the_snapshot_after_the_click(browser, demo_url):
    browser.start(f"{demo_url}/index.html")
    browser.go_to(_app(_LATE_MENU))
    browser.click(find_id(browser.snapshot(), 'button "Create"'))
    snap = browser.snapshot()
    assert _first_element(snap) == '[1] menuitem "Playlist"'
    assert "Open menu or dialog" in snap


def test_a_menu_that_opens_on_pointerdown_opens(browser, demo_url):
    # Radix-style menus open on pointerdown and ignore a bare click event.
    browser.start(f"{demo_url}/index.html")
    browser.go_to(_app("""
<button id="more" aria-haspopup="menu" aria-label="More options for Lo-fi Song">...</button>
<script>
  document.getElementById("more").addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    const m = document.createElement("div");
    m.setAttribute("role", "menu");
    m.style = "position:fixed;top:40px;left:10px";
    m.innerHTML = '<button role="menuitem">Add to playlist</button>';
    document.body.appendChild(m);
  });
</script>"""))
    browser.click(find_id(browser.snapshot(), 'button "More options for Lo-fi Song"'))
    assert _first_element(browser.snapshot()) == '[1] menuitem "Add to playlist"'


def test_a_page_rendered_in_steps_is_read_when_it_is_done(browser, demo_url):
    # A new playlist page: the address changes, a placeholder shows, then the real page arrives.
    browser.start(f"{demo_url}/index.html")
    browser.go_to(_app("""
<button id="new">New playlist</button><main id="main"><h1>Home</h1></main>
<script>
  document.getElementById("new").addEventListener("click", () => {
    history.pushState({}, "", "#playlist/1");
    document.getElementById("main").innerHTML = "<p>Loading…</p>";
    setTimeout(() => {
      document.getElementById("main").innerHTML = '<h1>My Playlist #1</h1><input aria-label="Search for songs">';
    }, 550); // the playlist's data arriving
  });
</script>"""))
    browser.click(find_id(browser.snapshot(), 'button "New playlist"'))
    snap = browser.snapshot()
    assert "# My Playlist #1" in snap and 'textbox "Search for songs"' in snap
    assert "Loading" not in snap


def test_a_number_still_works_after_the_page_redraws_that_element(browser, demo_url):
    browser.start(f"{demo_url}/index.html")
    browser.go_to(_app("""
<div id="row"><button onclick="document.title='added'">Add Lo-fi Song</button></div>
<button id="redraw">Redraw</button>
<script>
  // Like a React re-render: a fresh element in the same place, without the number the snapshot gave the old one.
  document.getElementById("redraw").addEventListener("click", () => {
    const b = document.createElement("button");
    b.textContent = "Add Lo-fi Song";
    b.onclick = () => { document.title = "added"; };
    document.getElementById("row").replaceChildren(b);
  });
</script>"""))
    snap = browser.snapshot()
    add = find_id(snap, 'button "Add Lo-fi Song"')
    browser._js("click", find_id(snap, 'button "Redraw"'))  # the page redraws the row; no new snapshot
    browser._page.wait_for_timeout(100)
    assert browser.describe(add)["name"] == "Add Lo-fi Song"
    browser.click(add)
    assert browser._page.title() == "added"


def test_a_redrawn_number_is_not_guessed_when_two_elements_look_the_same(browser, demo_url):
    browser.start(f"{demo_url}/index.html")
    browser.go_to(_app("""
<div id="row"><button>Add</button></div><button>Add</button>
<button onclick="document.getElementById('row').innerHTML='<button>Add</button>'">Redraw</button>"""))
    snap = browser.snapshot()
    first = find_id(snap, 'button "Add"')
    browser._js("click", find_id(snap, 'button "Redraw"'))
    browser._page.wait_for_timeout(100)
    assert browser.describe(first) is None
    with pytest.raises(BrowserActionError, match="no element"):
        browser.click(first)


def test_settling_is_quick_when_nothing_happens(browser, demo_url):
    import time
    browser.start(f"{demo_url}/index.html")
    browser.go_to(_app("<button>Nothing</button>" + "".join(f"<p>Line {i}</p>" for i in range(30))))
    t0 = time.monotonic()
    browser.snapshot()
    assert time.monotonic() - t0 < 1.0  # a read with no action before it waits only for a moment of quiet
    browser.click(find_id(browser.snapshot(), 'button "Nothing"'))
    t0 = time.monotonic()
    browser.snapshot()
    assert time.monotonic() - t0 < 1.6  # nothing changed: done after FIRST_CHANGE_MS, not the cap


def test_settling_never_waits_past_the_cap_on_a_page_that_never_stops(browser, demo_url):
    import time
    browser.start(f"{demo_url}/index.html")
    browser.go_to(_app("""<button>Go</button><p id="t">0</p>
<script>setInterval(() => { document.getElementById("t").textContent = Date.now(); }, 100);</script>"""))
    t0 = time.monotonic()
    browser.snapshot()
    assert time.monotonic() - t0 < 2.5  # READ_CAP_MS
    browser.click(find_id(browser.snapshot(), 'button "Go"'))
    t0 = time.monotonic()
    browser.snapshot()
    assert time.monotonic() - t0 < 5.0  # SETTLE_CAP_MS


def test_a_playing_player_bar_does_not_hold_up_settling(browser, demo_url):
    # Spotify's player shows the song playing on another device: its clock and slider change every 0.3 s.
    import time
    browser.start(f"{demo_url}/index.html")
    browser.go_to(_app("""<button>Go</button>
<div><span id="clock">0:01</span><div role="slider" aria-label="Change progress" id="bar" aria-valuenow="1"></div>
<div role="progressbar" aria-valuenow="1" style="width:100px;height:4px;background:#888"></div></div>
<script>
  let n = 1;
  setInterval(() => {
    n += 1;
    document.getElementById("clock").textContent = "0:" + String(n).padStart(2, "0");
    document.getElementById("bar").setAttribute("aria-valuenow", n);
  }, 300);
</script>"""))
    t0 = time.monotonic()
    browser.snapshot()
    assert time.monotonic() - t0 < 1.0
    browser.click(find_id(browser.snapshot(), 'button "Go"'))
    t0 = time.monotonic()
    browser.snapshot()
    assert time.monotonic() - t0 < 2.0  # nothing else changed: not the 4 s cap


def test_a_hidden_page_is_read_without_waiting(browser, demo_url):
    import time
    browser.start(f"{demo_url}/index.html")
    browser.go_to(_app(_LATE_MENU))
    browser._page.evaluate("Object.defineProperty(document, 'visibilityState', { get: () => 'hidden' })")
    browser.click(find_id(browser.snapshot(), 'button "Create"'))
    t0 = time.monotonic()
    browser.snapshot()
    assert time.monotonic() - t0 < 0.5
