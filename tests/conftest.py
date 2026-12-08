import pytest
from playwright.sync_api import sync_playwright

from webpage_agent.demo_server import start_demo_server


@pytest.fixture(scope="session")
def demo_url():
    server, url = start_demo_server(port=0)
    yield url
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
