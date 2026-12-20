import pytest
from playwright.sync_api import sync_playwright

from webpage_agent.config import BENCH_SITES_DIR
from webpage_agent.demo_server import start_demo_server, start_static_server


@pytest.fixture(scope="session")
def demo_url():
    server, url = start_demo_server(port=0)
    yield url
    server.shutdown()
    server.server_close()


@pytest.fixture(scope="session")
def music_url():
    server, url = start_static_server(BENCH_SITES_DIR / "music", port=0)
    yield url + "/index.html"
    server.shutdown()
    server.server_close()


@pytest.fixture
def pw_page():
    """Fresh headless page per test (new browser, so localStorage starts empty)."""
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_context().new_page()
        yield page
        browser.close()


@pytest.fixture
def browser():
    """Headless Browser per test; always closed."""
    from webpage_agent.browser import Browser

    b = Browser(headless=True)
    try:
        yield b
    finally:
        b.close()
