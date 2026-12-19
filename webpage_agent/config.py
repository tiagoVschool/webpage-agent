"""Central constants for Webpage Agent."""
from pathlib import Path

MODEL = "claude-opus-5-5"
EFFORT = "medium"
MAX_TOKENS = 16000
MAX_STEPS = 150

RUN_LIMIT_USD = 3.00
TOTAL_LIMIT_USD = 20.00
PRICES_PER_MTOK = {"input": 4.00, "output": 20.00, "cache_write": 5.00, "cache_read": 0.20}

DEMO_HOSTS = frozenset({"localhost", "127.0.0.1"})

BETAS = [
    "context-management-2025-06-27",
    "thinking-display-updates-2026-08-18",
]

MAX_SNAPSHOT_CHARS = 8000
HIGHLIGHT_MS = 600
# Visible runs drive an installed, signed browser first: Windows can refuse to start Playwright's
# unsigned bundled Chromium. None = the bundled Chromium (what headless tests use).
HEADED_BROWSER_CHANNELS = ("msedge", "chrome", None)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEMO_SITE_DIR = PROJECT_ROOT / "demo_site"
BENCH_SITES_DIR = PROJECT_ROOT / "bench_sites"
BENCH_RESULTS_DIR = PROJECT_ROOT / "bench_results"
LEDGER_PATH = PROJECT_ROOT / "usage.json"
PAGE_TOOLS_PATH = Path(__file__).parent / "page_tools.js"

NATIVE_HOST_NAME = "com.webpage_agent.host"
# Derived from the public key in extension/manifest.json (see extension/tools/make_key.mjs).
EXTENSION_ID = "ocickfoclggkdkcecbclnnnhcmfdcjhf"
