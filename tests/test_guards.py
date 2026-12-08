import pytest

from webpage_agent.guards import (
    is_demo_host,
    is_personal_field,
    is_purchase_step,
    is_sensitive_field,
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
    ("Complete checkout", True), ("Make a payment", True), ("Finish your order", True)])
def test_purchase_words(name, expected):
    assert matches_purchase_words({"name": name}) is expected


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


@pytest.mark.parametrize("element,expected", [
    ({"type": "password"}, True), ({"autocomplete": "cc-number"}, True), ({"label": "Card number"}, True),
    ({"label": "CVV"}, True), ({"label": "Search products"}, False), ({"label": "Email"}, False)])
def test_sensitive_field(element, expected):
    assert is_sensitive_field(element) is expected


@pytest.mark.parametrize("element,expected", [
    ({"type": "email"}, True), ({"autocomplete": "street-address"}, True), ({"label": "Phone"}, True),
    ({"label": "Search products"}, False), ({"label": "Quantity"}, False)])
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
