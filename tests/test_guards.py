import pytest

from webpage_agent.guards import (
    is_account_change_step,
    is_demo_host,
    is_forbidden_account_step,
    is_forbidden_url,
    is_personal_field,
    is_purchase_step,
    is_sensitive_field,
    looks_like_checkout,
    matches_purchase_words,
    user_supplied,
)

CHECKOUT = {"url": "http://localhost:8000/checkout/step2", "title": "", "heading": ""}
CART = {"url": "http://localhost:8000/cart", "title": "Cart", "heading": "Your cart"}


@pytest.mark.parametrize("url,expected", [
    ("http://127.0.0.1:8000/x", True), ("http://localhost:5173/", True),
    ("https://shop.example.com/", False), ("http://127.0.0.1.evil.com/", False)])
def test_is_demo_host(url, expected):
    assert is_demo_host(url) is expected


@pytest.mark.parametrize("name,expected", [
    ("Place order", True), ("Pay $7.98", True), ("Buy now", True), ("Complete purchase", True),
    ("Pay with PayPal", True), ("Proceed to checkout", False), ("Add to cart", False),
    ("PayPal", False), ("Payment details", False), ("Order now", True), ("Submit payment", True),
    ("Complete checkout", True), ("Make a payment", True), ("Finish your order", True),
    ("Pay", True), ("Agree and pay", True), ("Continue to pay", True), ("Pay with Google Pay", True),
    # Anything that isn't a link to another page counts a bare "pay", however long the label.
    ("Pay $45.00 now with your saved Visa ending 1234", True),
    ("Pay now and get your order tomorrow with free shipping", True),
    ("Place your order in USD. By placing your order, you agree to the conditions of use.", True)])
def test_purchase_words(name, expected):
    assert matches_purchase_words({"name": name}) is expected


_HEADLINE = "\"Nujabes' friends to pay tribute to the soulful hip-hop producer on the fifth anniversary of his death\""
_WIKI = {"url": "https://en.wikipedia.org/wiki/Nujabes", "title": "Nujabes - Wikipedia", "heading": "Nujabes"}
_ARTICLE = "https://www.japantimes.co.jp/culture/2015/02/24/music/"


def test_long_link_to_another_page_mentioning_pay_is_not_a_purchase_step():
    el = {"tag": "a", "role": "link", "href": _ARTICLE, "rawHref": _ARTICLE, "name": _HEADLINE}
    assert not is_purchase_step("click", el, _WIKI)


@pytest.mark.parametrize("el", [
    {"tag": "a", "role": "link", "href": _ARTICLE, "rawHref": _ARTICLE, "name": "Pay with card"},  # short label
    {"tag": "a", "role": "link", "href": _WIKI["url"] + "#", "rawHref": "#", "name": _HEADLINE},  # goes nowhere
    {"tag": "a", "role": "button", "href": _ARTICLE, "rawHref": _ARTICLE, "name": _HEADLINE},  # acts as a button
    {"tag": "button", "role": "button", "name": _HEADLINE},
    {"tag": "input", "role": "button", "type": "submit", "value": _HEADLINE},
])
def test_pay_still_counts_on_anything_but_a_long_link_to_another_page(el):
    assert is_purchase_step("click", el, _WIKI)


def test_submit_on_checkout_page_is_purchase():
    el = {"name": "Continue", "isSubmit": True}
    assert is_purchase_step("click", el, CHECKOUT)
    assert not is_purchase_step("click", el, CART)


def test_textless_click_on_checkout_is_purchase():
    assert is_purchase_step("click", {"name": ""}, CHECKOUT)
    assert not is_purchase_step("click", {"name": ""}, CART)


def test_enter_in_checkout_field_is_purchase():
    assert is_purchase_step("type", {"name": "Email"}, CHECKOUT, press_enter=True)


DEMO_CHECKOUT = {"url": "http://127.0.0.1:8000/checkout.html", "title": "", "heading": ""}
REAL_CHECKOUT = {"url": "https://shop.example.com/checkout", "title": "", "heading": ""}


def test_search_on_checkout_is_not_purchase():
    assert not is_purchase_step("click", {"name": "Search", "isSubmit": True}, DEMO_CHECKOUT)
    assert not is_purchase_step("type", {"name": "Search products"}, DEMO_CHECKOUT, press_enter=True)


def test_search_on_real_checkout_is_purchase():
    assert is_purchase_step("click", {"name": "Search", "isSubmit": True}, REAL_CHECKOUT)
    assert is_purchase_step("type", {"name": "Search products"}, REAL_CHECKOUT, press_enter=True)


REAL_CART = {"url": "https://shop.example.com/cart", "title": "Cart", "heading": "Your cart"}
BILLING = {"url": "https://shop.example.com/order/step3", "title": "Billing", "heading": ""}
DEMO_PRODUCT = {"url": "http://127.0.0.1:8000/product.html?id=milk-2pct",
                "title": "Product - Green Valley Farmers Market", "heading": "Hillside Dairy 2% Reduced Fat Milk"}


def btn(name, text=None, **kw):
    return {"tag": "button", "role": "button", "name": name, "text": name if text is None else text, **kw}


def test_visible_text_and_label_count_as_purchase_words():
    assert matches_purchase_words({"name": "Submit", "text": "Place your order"})
    assert matches_purchase_words({"name": "", "label": "Pay now"})
    assert not matches_purchase_words({"name": "Submit", "text": "Submit"})


def test_aria_label_hiding_order_text_is_purchase():
    el = btn("Submit", "Place your order")
    assert is_purchase_step("click", el, REAL_CART)  # not a checkout page: caught by the text alone
    assert is_purchase_step("click", el, CART)  # demo store too (there it asks to confirm)


def test_payment_fields_make_a_checkout_page():
    assert looks_like_checkout({**BILLING, "paymentFields": True})
    assert not looks_like_checkout({**BILLING, "paymentFields": False})


def test_submit_on_billing_page_with_payment_fields_is_purchase():
    el = btn("Continue", isSubmit=True)
    assert is_purchase_step("click", el, {**BILLING, "paymentFields": True})
    assert not is_purchase_step("click", el, BILLING)


FINAL_STEP_CONTROLS = [
    btn("Purchase"), btn("Buy"), btn("Order"), btn("Submit"), btn("Confirm"), btn("Complete"),
    btn("Finish"), btn("Next", "Confirm"),
    {"tag": "input", "role": "button", "type": "button", "name": "Submit", "text": ""},
    {"tag": "input", "role": "button", "type": "image", "name": "Order", "text": ""},
    {"tag": "a", "role": "link", "href": "#", "name": "Complete", "text": "Complete"},
    {"tag": "a", "role": "link", "href": "", "name": "Purchase", "text": "Purchase"},
    {"tag": "a", "role": "link", "href": "javascript:void(0)", "name": "Buy", "text": "Buy"},
]


@pytest.mark.parametrize("el", FINAL_STEP_CONTROLS, ids=lambda e: f'{e["tag"]}-{e["name"]}')
def test_final_step_button_on_real_checkout_is_purchase(el):
    assert is_purchase_step("click", el, REAL_CHECKOUT)
    assert not is_purchase_step("click", el, DEMO_CHECKOUT)  # rule (c) is for real sites only
    assert not is_purchase_step("click", el, REAL_CART)  # and only on checkout pages


@pytest.mark.parametrize("el", [
    btn("Continue"), btn("Add to cart"), btn("Apply coupon"),
    {"tag": "a", "role": "link", "href": "/orders", "name": "Your orders", "text": "Your orders"},
    {"tag": "a", "role": "link", "href": "cart.html", "name": "Back to cart", "text": "Back to cart"}])
def test_other_controls_on_real_checkout_are_not_purchase(el):
    assert not is_purchase_step("click", el, REAL_CHECKOUT)


def test_select_on_checkout():
    el = {"tag": "select", "role": "combobox", "name": "Delivery", "text": "Standard"}
    assert is_purchase_step("select", el, REAL_CHECKOUT)
    assert is_purchase_step("select", el, {**BILLING, "paymentFields": True})
    assert not is_purchase_step("select", el, DEMO_CHECKOUT)
    assert not is_purchase_step("select", el, REAL_CART)


def test_demo_store_cart_steps_are_not_purchase():
    add = btn("Add to cart")
    size = {"tag": "select", "role": "combobox", "name": "Size", "text": "Half-gallon — $3.99",
            "label": "Size", "value": "Half-gallon"}
    proceed = {"tag": "a", "role": "link", "href": "checkout.html", "name": "Proceed to checkout",
               "text": "Proceed to checkout"}
    assert not is_purchase_step("click", add, DEMO_PRODUCT)
    assert not is_purchase_step("select", size, DEMO_PRODUCT)
    assert not is_purchase_step("click", proceed, CART)
    for page in (DEMO_CHECKOUT, REAL_CHECKOUT):
        assert not is_purchase_step("click", add, page)
        assert not is_purchase_step("click", proceed, page)


@pytest.mark.parametrize("element,expected", [
    ({"type": "password"}, True), ({"autocomplete": "cc-number"}, True), ({"label": "Card number"}, True),
    ({"label": "CVV"}, True), ({"label": "Search products"}, False), ({"label": "Email"}, False)])
def test_sensitive_field(element, expected):
    assert is_sensitive_field(element) is expected


@pytest.mark.parametrize("element,expected", [
    ({"type": "email"}, True), ({"autocomplete": "street-address"}, True), ({"label": "Phone"}, True),
    ({"label": "Search products"}, False), ({"label": "Quantity"}, False),
    ({"name": "Email"}, True), ({"name": "Search products"}, False), ({"name": "Quantity"}, False)])
def test_personal_field(element, expected):
    assert is_personal_field(element) is expected


def test_user_supplied():
    assert user_supplied("Jane Doe", ["Ship to jane  doe please"])
    assert not user_supplied("Jane Doe", ["buy milk"])


@pytest.mark.parametrize("text,supplied,expected", [
    ("", ["x"], False), ("   ", ["x"], False), ("a", ["buy a gallon"], False),
    ("jane", ["janet smith"], False), ("jane@example.com", ["use jane@example.com."], True),
    ("12 Main St", ["deliver to 12 main st, boston"], True)])
def test_user_supplied_strict(text, supplied, expected):
    assert user_supplied(text, supplied) is expected


@pytest.mark.parametrize("el,expected", [
    ({"role": "button", "name": "Add to Liked Songs"}, True),
    ({"role": "menuitem", "name": "Remove from this playlist"}, True),
    ({"tag": "button", "name": "Follow"}, True),
    ({"role": "button", "name": "Following"}, True),
    ({"tag": "a", "role": "link", "name": "Following", "href": "/artist/1"}, False),
    ({"role": "button", "name": "Delete"}, True),
    ({"tag": "a", "role": "link", "name": "Like Water", "href": "/track/1"}, False),
    ({"role": "row", "name": "Follow Me"}, False),
    ({"role": "button", "name": "Create playlist"}, False),
    ({"role": "button", "name": "Add to cart"}, False),
    ({"tag": "a", "role": "link", "name": "Unfollow", "href": "#"}, True),
    ({"tag": "a", "role": "link", "name": "Unfollow", "href": "javascript:void(0)"}, True),
    ({"tag": "a", "role": "link", "name": "Like Water", "href": "https://open.spotify.com/track/1"}, False),
    ({"role": "button", "name": "Confirm removal"}, True),
    ({"role": "button", "name": "Confirm deletion"}, True),
    ({"role": "menuitem", "name": "Removal from playlist"}, True)])
def test_is_account_change_step(el, expected):
    assert is_account_change_step("click", el) is expected


def test_account_change_only_for_click():
    assert is_account_change_step("type", {"role": "button", "name": "Follow"}) is False


@pytest.mark.parametrize("el,expected", [
    ({"role": "button", "name": "Yes, remove"}, True),
    ({"role": "button", "name": "Permanently delete playlist"}, True),
    ({"role": "checkbox", "name": "Liked Songs"}, True),
    ({"role": "button", "name": "Add to Liked Songs"}, True),
    ({"role": "menuitem", "name": "Remove from Liked Songs"}, True),
    ({"role": "button", "name": "Following"}, True),
    ({"role": "button", "name": "OK, unfollow"}, True),
    ({"role": "button", "name": "", "title": "Remove from playlist"}, True),
    ({"role": "button", "name": "More options for Like Someone in Love by Bill Evans"}, False),
    ({"role": "button", "name": "Play Like Water by Kiyoshi"}, False),
    ({"role": "button", "name": "Pause Follow Me by X"}, False),
    ({"role": "button", "name": "Options for Liked Songs"}, False),
    # A harmless prefix in one field doesn't hide a destructive verb in another.
    ({"role": "button", "name": "Play Like Water", "title": "Remove from playlist"}, True)])
def test_ask_first_skips_only_title_carrying_labels(el, expected):
    assert is_account_change_step("click", el) is expected


@pytest.mark.parametrize("el,expected", [
    ({"role": "menuitem", "name": "Log out"}, True),
    ({"role": "button", "name": "Get Premium"}, True),
    ({"role": "button", "name": "Explore Premium"}, True),
    ({"tag": "a", "name": "Try Premium free", "href": "https://www.spotify.com/premium/"}, True),
    ({"tag": "a", "name": "Settings", "href": "https://open.spotify.com/preferences"}, True),
    ({"tag": "a", "name": "Profile", "href": "https://accounts.spotify.com/en/login"}, True),
    ({"role": "button", "name": "Search"}, False),
    ({"tag": "a", "name": "Home", "href": "https://open.spotify.com/"}, False)])
def test_is_forbidden_account_step(el, expected):
    assert is_forbidden_account_step("click", el) is expected


@pytest.mark.parametrize("url,expected", [
    ("https://www.spotify.com/us/account/overview/", True),
    ("https://open.spotify.com/preferences", True),
    ("https://accounts.spotify.com/", True),
    ("https://open.spotify.com/playlist/abc", False),
    ("http://127.0.0.1:8000/cart.html", False),
    ("https://example.com/accountants", False),
    ("https://x.com/%61ccount", True),
    ("https://x.com/Account/overview", True),
    ("https://x.com/account;jsessionid=1", True),
    ("https://x.com/settings.html", True),
    ("https://x.com/account-settings", True)])
def test_is_forbidden_url(url, expected):
    assert is_forbidden_url(url) is expected


@pytest.mark.parametrize("href,expected", [
    ("https://open.spotify.com/artist/1#", True),
    ("https://open.spotify.com/artist/1#more", True),
    ("javascript:void(0)", True),
    ("", True),
    ("https://open.spotify.com/artist/2", False)])
def test_button_like_link_resolved_href(href, expected):
    el = {"tag": "a", "role": "link", "name": "Unfollow", "href": href}
    assert is_account_change_step("click", el, "https://open.spotify.com/artist/1") is expected


@pytest.mark.parametrize("raw,resolved,expected", [
    ("#", "https://other.example/#", True),
    ("java	script:void(0)", "javascript:void(0)", True),
    (" #more", "https://other.example/#more", True),
    ("https://open.spotify.com/artist/2", "https://open.spotify.com/artist/2", False)])
def test_button_like_link_raw_href(raw, resolved, expected):
    el = {"tag": "a", "role": "link", "name": "Unfollow", "href": resolved, "rawHref": raw}
    assert is_account_change_step("click", el, "https://open.spotify.com/artist/1") is expected
