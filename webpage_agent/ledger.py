"""Running total of estimated API spend, persisted to usage.json."""
import json
import math
import os
from pathlib import Path

from webpage_agent.config import PRICES_PER_MTOK

_FIELDS = {
    "input_tokens": "input",
    "output_tokens": "output",
    "cache_creation_input_tokens": "cache_write",
    "cache_read_input_tokens": "cache_read",
}


class LedgerError(Exception):
    pass


def estimate_cost(usage) -> float:
    """Estimated USD cost of one API response's usage; missing/None counts as 0."""
    return sum(
        (getattr(usage, attr, 0) or 0) * PRICES_PER_MTOK[price] / 1_000_000
        for attr, price in _FIELDS.items()
    )


class Ledger:
    def __init__(self, path: Path):
        self.path = Path(path)

    def total(self) -> float:
        if not self.path.exists():
            return 0.0
        hint = f"Check {self.path} (fix or delete it); refusing to run without a trustworthy spend total."
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))["total_usd"]
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise LedgerError(f"Cannot read usage.json ({e!r}). {hint}") from e
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            raise LedgerError(f"Invalid total in usage.json: {value!r}. {hint}")
        return float(value)

    def add(self, amount: float) -> float:
        if isinstance(amount, bool) or not isinstance(amount, (int, float))                 or not math.isfinite(amount) or amount < 0:
            raise LedgerError(f"Refusing to add invalid amount {amount!r} to usage.json.")
        new_total = self.total() + amount
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps({"total_usd": new_total}), encoding="utf-8")
        os.replace(tmp, self.path)
        return new_total
