import re
from pathlib import Path

from webpage_agent import config

ROOT = Path(__file__).resolve().parent.parent


def test_extension_page_tools_is_byte_identical_copy():
    assert (ROOT / "extension" / "page_tools.js").read_bytes() == (
        ROOT / "webpage_agent" / "page_tools.js"
    ).read_bytes()


def test_extension_id_format():
    assert re.fullmatch(r"[a-p]{32}", config.EXTENSION_ID)
