"""Code-enforced safety guards: pure functions over element/page dicts."""
import re
from typing import Literal
from urllib.parse import unquote, urldefrag, urlsplit

from webpage_agent.config import DEMO_HOSTS

_PURCHASE_RE = re.compile(
    r"\b(place (your )?order|order now|pay now|buy now"
    r"|(submit|confirm|complete|finish) (your )?(order|purchase|payment|checkout)"
    r"|confirm and pay|checkout and pay|purchase now|make (a )?payment)\b",
    re.I,
)
# A bare "pay" always counts, except in a long label on a link to another page: that is a headline
# ("friends to pay tribute to ..."), not a control. Fails closed for buttons and links that go nowhere.
_PAY_RE = re.compile(r"\bpay\b", re.I)
_SHORT_LABEL_WORDS = 5
_CHECKOUT_RE = re.compile(r"checkout|check-out|payment|review (your )?order|place (your )?order", re.I)
# Words on a button that, on a real site's checkout page, may well complete the purchase.
_FINAL_BUTTON_RE = re.compile(r"\b(buy|purchase|order|submit|confirm|complete|finish|pay)\b", re.I)
_SENSITIVE_RE = re.compile(
    r"card ?number|credit ?card|cc-?num|expir|\bcvv\b|\bcvc\b|\bcsc\b|security code"
    r"|password|passcode|\bssn\b|social security|passport|driver'?s? licen[cs]e"
    r"|national id|tax id",
    re.I,
)
_SENSITIVE_AUTOCOMPLETE = {"current-password", "new-password", "one-time-code"}
_PERSONAL_RE = re.compile(
    r"\b(full name|first name|last name|name|e-?mail|phone|mobile|address|street|city|zip|postal)\b",
    re.I,
)
_PERSONAL_AUTOCOMPLETE = {
    "name", "given-name", "family-name", "email", "tel", "street-address",
    "address-line1", "address-line2", "address-level1", "address-level2", "postal-code",
}


def _s(d: dict, key: str) -> str:
    return str(d.get(key) or "")


def is_demo_host(url: str) -> bool:
    try:
        return urlsplit(url).hostname in DEMO_HOSTS
    except ValueError:
        return False


def looks_like_checkout(page: dict) -> bool:
    if page.get("paymentFields"):
        return True
    return any(_CHECKOUT_RE.search(_s(page, k)) for k in ("url", "title", "heading"))


def _is_purchase_text(text: str, navigation_link: bool) -> bool:
    if _PURCHASE_RE.search(text):
        return True
    if not _PAY_RE.search(text):
        return False
    return not (navigation_link and len(text.split()) > _SHORT_LABEL_WORDS)


def _is_navigation_link(element: dict, page_url: str = "") -> bool:
    return _s(element, "role").lower() == "link" and not _is_inert_href(element, page_url)


def matches_purchase_words(element: dict, page_url: str = "") -> bool:
    nav = _is_navigation_link(element, page_url)
    return any(_is_purchase_text(_s(element, k), nav) for k in ("name", "text", "label", "value", "title"))


_URL_JUNK_RE = re.compile(r"[\x00-\x20\x7f]")  # the browser ignores these inside a URL


def _is_inert_href(element: dict, page_url: str = "") -> bool:
    """True for a link that goes nowhere: empty/#/javascript: raw href, or resolving to this page.

    The raw attribute is checked too because a <base> tag can resolve "#" off the page.
    """
    raw = _URL_JUNK_RE.sub("", str(element.get("rawHref", element.get("href")) or ""))
    if raw == "" or raw.startswith("#") or raw.lower().startswith("javascript:"):
        return True
    resolved = _URL_JUNK_RE.sub("", _s(element, "href")).lower()
    page = _URL_JUNK_RE.sub("", page_url).lower()
    return bool(page) and urldefrag(resolved)[0] == urldefrag(page)[0]


def _is_button_like(element: dict, page_url: str = "") -> bool:
    role, tag = _s(element, "role").lower(), _s(element, "tag").lower()
    if role == "button":
        return True
    if tag == "input" and _s(element, "type").lower() in {"submit", "image", "button"}:
        return True
    if tag == "a" or role == "link":
        return _is_inert_href(element, page_url)
    return False


def _is_search_control(element: dict) -> bool:
    if _s(element, "role").lower() == "searchbox":
        return True
    return any("search" in _s(element, k).lower() for k in ("name", "label", "fieldName"))


def is_purchase_step(
    action: Literal["click", "type", "select"], element: dict, page: dict, press_enter: bool = False
) -> bool:
    if matches_purchase_words(element, _s(page, "url")):
        return True
    checkout = looks_like_checkout(page)
    demo = is_demo_host(_s(page, "url"))
    submits = (action == "click" and bool(element.get("isSubmit"))) or (
        action == "type" and press_enter
    )
    exempt = demo and _is_search_control(element)
    if submits and checkout and not exempt:
        return True
    if action == "click" and checkout and not _s(element, "name").strip():
        return True
    if checkout and not demo:  # real-site checkout: final-step buttons and any option change
        if action == "select":
            return True
        if action == "click" and _is_button_like(element, _s(page, "url")):
            return any(_FINAL_BUTTON_RE.search(_s(element, k)) for k in ("name", "text"))
    return False


def _text_fields(element: dict) -> list[str]:
    return [_s(element, k) for k in ("label", "fieldName", "fieldId", "placeholder", "name")]


def is_sensitive_field(element: dict) -> bool:
    ac = _s(element, "autocomplete").lower()
    if _s(element, "type").lower() == "password":
        return True
    if ac.startswith("cc-") or ac in _SENSITIVE_AUTOCOMPLETE:
        return True
    return any(_SENSITIVE_RE.search(t) for t in _text_fields(element))


def is_personal_field(element: dict) -> bool:
    if _s(element, "type").lower() in {"email", "tel"}:
        return True
    if _s(element, "autocomplete").lower() in _PERSONAL_AUTOCOMPLETE:
        return True
    return any(_PERSONAL_RE.search(t) for t in _text_fields(element))


_PUNCT = ".,;:!?()[]{}\"'"


def _tokens(text: str) -> list[str]:
    toks = (t.strip(_PUNCT) for t in text.lower().split())
    return [t for t in toks if t]


def user_supplied(text: str, supplied: list[str]) -> bool:
    if len(" ".join(text.lower().split())) < 2:
        return False
    needle = _tokens(text)
    n = len(needle)
    if not n:
        return False
    for s in supplied:
        hay = _tokens(s)
        if any(hay[i:i + n] == needle for i in range(len(hay) - n + 1)):
            return True
    return False


_CONTROL_ROLES = {"button", "menuitem", "menuitemcheckbox", "menuitemradio", "checkbox", "switch", "option"}
_ASK_FIRST_RE = re.compile(
    r"\b(remove|removal|delete|deletion|unfollow|following|follow|unlike|like|liked|save to your library"
    r"|add to liked songs|remove from)\b",
    re.I,
)
# Labels that name a song or playlist for a harmless action ("More options for Like Water by X",
# "Play Follow Me"): the title's words don't make them ask first. Anything else fails closed.
_TITLE_PREFIX_RE = re.compile(r"^\s*(more options for|options for|play|pause)\b", re.I)
_FORBIDDEN_RE = re.compile(
    r"\b(log ?out|sign ?out|delete (your )?account|close (your )?account"
    r"|cancel (your )?(subscription|plan|premium)|upgrade|get premium|(explore|try) premium"
    r"|subscribe)\b",
    re.I,
)
_FORBIDDEN_SEGMENT_RE = re.compile(r"^(account|accounts|settings|preferences)([^a-z].*)?$")
_LABEL_KEYS = ("name", "text", "label", "title")


def _is_control(element: dict) -> bool:
    role, tag = _s(element, "role").lower(), _s(element, "tag").lower()
    if role in _CONTROL_ROLES or tag == "button":
        return True
    return tag == "input" and _s(element, "type").lower() in {"button", "submit"}


def _is_button_like_link(element: dict, page_url: str = "") -> bool:
    if _s(element, "tag").lower() != "a" and _s(element, "role").lower() != "link":
        return False
    return _is_inert_href(element, page_url)


def is_forbidden_url(url: str) -> bool:
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
    except ValueError:
        return False
    if host.startswith("accounts."):
        return True
    for seg in parts.path.split("/"):
        seg = unquote(seg).lower().split(";", 1)[0]
        if _FORBIDDEN_SEGMENT_RE.match(seg):
            return True
    return False


def _asks_first(label: str) -> bool:
    return bool(_ASK_FIRST_RE.search(label)) and not _TITLE_PREFIX_RE.match(label)


def is_account_change_step(action: str, element: dict, page_url: str = "") -> bool:
    return (action == "click" and (_is_control(element) or _is_button_like_link(element, page_url))
            and any(_asks_first(_s(element, k)) for k in _LABEL_KEYS))


def is_forbidden_account_step(action: str, element: dict) -> bool:
    if any(_FORBIDDEN_RE.search(_s(element, k)) for k in _LABEL_KEYS):
        return True
    return is_forbidden_url(_s(element, "href"))
