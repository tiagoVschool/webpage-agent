"""Manual tool-use loop on the Claude API with step and spend limits."""
from dataclasses import dataclass
from typing import Any, Callable

import anthropic

from .config import BETAS, EFFORT, MAX_STEPS, MAX_TOKENS, RUN_LIMIT_USD, TOTAL_LIMIT_USD
from . import credentials
from .ledger import Ledger, estimate_cost
from .models import DEFAULT_MODEL, ModelSpec
from .prompts import SYSTEM_PROMPT
from .terminal import UserAbort, UserIO
from .tools import TOOL_DEFINITIONS, ToolExecutor

NUDGE = "Continue using the tools. To ask the user something, use ask_user. When done, call finish."
NOT_RUN = ("Not run: an earlier action in this turn changed the page or asked the user; element "
           "numbers may have changed. Read the latest result and retry.")


@dataclass
class RunResult:
    status: str
    summary: str
    cost_usd: float
    tool_calls: int


def build_request(messages: list[dict], model: ModelSpec = DEFAULT_MODEL) -> dict:
    return {
        "model": model.id, "max_tokens": MAX_TOKENS,
        "system": [{"type": "text", "text": SYSTEM_PROMPT}],
        "tools": TOOL_DEFINITIONS, "messages": messages,
        "tool_choice": {"type": "auto", "disable_parallel_tool_use": True},
        "thinking": {"type": "adaptive", "display": model.thinking_display},
        "output_config": {"effort": EFFORT},
        "cache_control": {"type": "ephemeral"},
        "betas": [b for b in BETAS if model.thinking_display == "updates"
                  or not b.startswith("thinking-display-updates")],
        "context_management": {"edits": [{
            "type": "clear_tool_uses_20250919",
            "trigger": {"type": "input_tokens", "value": 60000},
            "keep": {"type": "tool_uses", "value": 4}}]},
    }


_client = None


def _get_client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        _client = anthropic.Anthropic(**credentials.client_kwargs())
    return _client


def call_model_default(params: dict) -> Any:
    with _get_client().beta.messages.stream(**params) as s:
        return s.get_final_message()


def run_agent(goal: str, start_url: str, executor: ToolExecutor, io: UserIO, ledger: Ledger,
              *, call_model: Callable[[dict], Any] = call_model_default,
              max_steps: int = MAX_STEPS, run_limit: float = RUN_LIMIT_USD,
              total_limit: float = TOTAL_LIMIT_USD,
              on_cost: Callable[[float, float], None] | None = None,
              model: ModelSpec = DEFAULT_MODEL) -> RunResult:
    cost = 0.0
    tool_calls = 0

    def done(status, summary=""):
        return RunResult(status, summary, cost, tool_calls)

    if ledger.total() >= total_limit:
        return done("total_budget", "The total spending limit has been reached.")
    try:
        first = executor.execute("read_page", {}).content
        messages: list[dict] = [{"role": "user",
                                 "content": f"Goal: {goal}\nStarting page: {start_url}\n\n{first}"}]
        nudged = False
        while True:
            if cost >= run_limit:
                return done("run_budget", "The spending limit for this run has been reached.")
            if ledger.total() >= total_limit:
                return done("total_budget", "The total spending limit has been reached.")
            response = call_model(build_request(messages, model))
            step_cost = estimate_cost(response.usage, model)
            ledger.add(step_cost)
            cost += step_cost
            if on_cost:
                on_cost(cost, ledger.total())
            if response.stop_reason == "refusal":  # its partial content is not narrated
                return done("refusal", "The model declined to continue this task.")
            for block in response.content:
                t = getattr(block, "thinking", "") if block.type == "thinking" else \
                    getattr(block, "text", "") if block.type == "text" else ""
                if t:
                    io.narrate(t)
            messages.append({"role": "assistant", "content": response.content})
            uses = [b for b in response.content if b.type == "tool_use"]
            if not uses:
                if nudged:
                    return done("no_tool_call", "The model stopped without calling a tool.")
                nudged = True
                messages.append({"role": "user", "content": NUDGE})
                continue
            nudged = False
            results = []
            acted = False  # after any tool but read_page, element numbers may have changed
            for use in uses:
                if acted:
                    results.append({"type": "tool_result", "tool_use_id": use.id,
                                    "content": NOT_RUN, "is_error": True})
                    continue
                if tool_calls >= max_steps:
                    return done("step_limit", f"Stopped after {max_steps} tool calls.")
                outcome = executor.execute(use.name, use.input)
                tool_calls += 1
                if outcome.finished:
                    return done("finished", outcome.content)
                results.append({"type": "tool_result", "tool_use_id": use.id,
                                "content": outcome.content, "is_error": outcome.is_error})
                acted = use.name != "read_page"
            messages.append({"role": "user", "content": results})
    except UserAbort:
        return done("aborted", "Stopped by the user.")
    except anthropic.AnthropicError as e:
        return done("api_error", f"API call failed: {e}. Check that your API key is saved "
                    "(python -m webpage_agent.key set), that you're signed in "
                    "(ant auth login) or that ANTHROPIC_API_KEY is set, and that the "
                    "account has credits.")
