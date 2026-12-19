"""Model specs: id, prices and thinking display for each Claude model the agent can run on."""
from dataclasses import dataclass

from .config import MODEL, PRICES_PER_MTOK


@dataclass(frozen=True)
class ModelSpec:
    name: str
    id: str
    prices: dict[str, float]  # USD per million tokens: input, output, cache_write, cache_read
    thinking_display: str = "updates"
    long_prompt_over: int | None = None  # prompts above this many tokens use long_prices
    long_prices: dict[str, float] | None = None


MODELS = {
    "opus": ModelSpec("opus", MODEL, PRICES_PER_MTOK),
    "sonnet": ModelSpec("sonnet", "claude-sonnet-5-5",
                        {"input": 2.00, "output": 10.00, "cache_write": 2.50, "cache_read": 0.10}),
    "haiku": ModelSpec("haiku", "claude-haiku-5-5",
                       {"input": 0.10, "output": 0.50, "cache_write": 0.125, "cache_read": 0.01},
                       thinking_display="summarized", long_prompt_over=100_000,
                       long_prices={"input": 0.50, "output": 2.50,
                                    "cache_write": 0.625, "cache_read": 0.05}),
}
DEFAULT_MODEL = MODELS["opus"]
