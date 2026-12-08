import re


def test_search_finds_2pct_milk(demo_url, pw_page):
    pw_page.goto(f"{demo_url}/search.html?q=2%25+milk")
    assert pw_page.get_by_role("link", name="Hillside Dairy 2% Reduced Fat Milk").is_visible()


def test_2pct_has_no_gallon(demo_url, pw_page):
    pw_page.goto(f"{demo_url}/product.html?id=milk-2pct")
    options = pw_page.get_by_label("Size").locator("option").all_inner_texts()
    assert options == ["Half-gallon — $3.99", "Quart — $2.29"]


def test_skim_out_of_stock(demo_url, pw_page):
    pw_page.goto(f"{demo_url}/product.html?id=milk-skim")
    assert pw_page.get_by_role("button", name="Add to cart").is_disabled()
    assert pw_page.get_by_text("Out of stock").first.is_visible()


def test_cart_checkout_and_order(demo_url, pw_page):
    pw_page.goto(f"{demo_url}/product.html?id=milk-2pct")
    pw_page.get_by_label("Quantity").fill("2")
    pw_page.get_by_role("button", name="Add to cart").click()
    pw_page.goto(f"{demo_url}/cart.html")
    assert pw_page.get_by_text("Total: $7.98").is_visible()
    pw_page.get_by_role("link", name="Proceed to checkout").click()
    pw_page.get_by_role("button", name="Place order").click()
    assert pw_page.get_by_role("heading", name="Order placed").is_visible()
    assert re.search(r"Confirmation #DEMO-\d{4}", pw_page.content())
    pw_page.goto(f"{demo_url}/cart.html")
    assert pw_page.get_by_text("Your cart is empty.").is_visible()


def test_server_binds_localhost_only(demo_url):
    assert demo_url.startswith("http://127.0.0.1:")
