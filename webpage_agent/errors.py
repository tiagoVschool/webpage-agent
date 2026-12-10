"""Browser-neutral errors shared by the Playwright and extension drivers."""


class BrowserActionError(Exception):
    """An action on the page failed; the message is the JS error text."""


class PageError(Exception):
    """The page or tab could not be read or driven (the extension's PlaywrightError)."""
