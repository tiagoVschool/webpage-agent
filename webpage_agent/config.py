"""Central constants for Webpage Agent."""
from pathlib import Path

MODEL = "claude-opus-5-5"
EFFORT = "medium"
MAX_TOKENS = 16000
MAX_STEPS = 40

RUN_LIMIT_USD = 1.50
TOTAL_LIMIT_USD = 20.00
PRICES_PER_MTOK = {"input": 4.00, "output": 20.00, "cache_write": 5.00, "cache_read": 0.20}

DEMO_HOSTS = frozenset({"localhost", "127.0.0.1"})

BETAS = [
    "context-management-2025-06-27",
    "thinking-display-updates-2026-08-18",
    "server-side-fallback-2026-07-01",
]

MAX_SNAPSHOT_CHARS = 8000
HIGHLIGHT_MS = 600

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEMO_SITE_DIR = PROJECT_ROOT / "demo_site"
LEDGER_PATH = PROJECT_ROOT / "usage.json"
PAGE_TOOLS_PATH = Path(__file__).parent / "page_tools.js"
