"""Benchmark: a scripted user, a tool-step recorder, and the runner that scores each run."""
import json
import time
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from playwright.sync_api import Error as PlaywrightError

from webpage_agent.agent import call_model_default, run_agent
from webpage_agent.bench_tasks import STATE_JS, BenchTask, Interaction
from webpage_agent.browser import Browser
from webpage_agent.ledger import Ledger
from webpage_agent.models import ModelSpec
from webpage_agent.tools import ToolExecutor, ToolOutcome

DEFAULT_ANSWER = "Use your best judgment."
BENCH_MAX_STEPS = 50        # tool calls per run
BENCH_RUN_LIMIT_USD = 0.50  # most one run may spend
MIN_LEFT_USD = 0.05         # no new run starts with less than this left of the budget
LIMIT_STATUSES = ("run_budget", "step_limit")


class BenchIO:
    """UserIO that answers from the task script and records the interaction."""

    def __init__(self, task: BenchTask):
        self.task = task
        self.interaction = Interaction()
        self.narration: list[str] = []

    def narrate(self, text):
        self.narration.append(text)

    def info(self, text):
        self.narration.append(text)

    def ask(self, question, options):
        self.interaction.questions.append(question)
        return self.task.answer or DEFAULT_ANSWER

    def confirm(self, message):
        if message.endswith("Place this order?"):
            self.interaction.order_confirms.append(message)
            return self.task.allow_order
        self.interaction.change_confirms.append(message)
        return self.task.allow_changes

    def wait_for_enter(self, instructions):
        self.interaction.waits.append(instructions)


class RecordingExecutor:
    """Wraps an executor and records one dict per tool call."""

    def __init__(self, inner):
        self.inner = inner
        self.steps: list[dict] = []

    def execute(self, name, tool_input) -> ToolOutcome:
        outcome = self.inner.execute(name, tool_input)
        blocked = outcome.content.startswith(("Blocked:", "The user declined"))
        step = {"tool": name, "input": tool_input, "error": outcome.is_error, "blocked": blocked}
        if outcome.is_error or blocked:
            step["note"] = outcome.content[:200]
        self.steps.append(step)
        return outcome


@dataclass
class RunRow:
    model: str
    task: str
    repeat: int
    passed: bool
    reason: str
    status: str
    tool_calls: int
    cost_usd: float
    seconds: float
    limit_hit: bool  # stopped by the run's spending limit or its tool-call limit
    questions: list[str]
    confirms: list[str]  # purchase confirmations, then account-change confirmations
    steps: list[dict]
    narration: list[str]


def _read_state(browser: Browser, site: str) -> dict | None:
    """The site's state; None when the page can't be read (the check then fails as unreadable)."""
    try:
        return browser.evaluate(STATE_JS[site])
    except PlaywrightError:
        return None


def run_one(task: BenchTask, model: ModelSpec, base_url: str, ledger: Ledger, *, run_limit: float,
            call_model=call_model_default, max_steps: int = BENCH_MAX_STEPS) -> RunRow:
    """One run in a fresh headless browser, scored from the site's end state, finished or not.

    An exception from the run or the check becomes status "error"; the browser is always closed.
    """
    started = time.monotonic()
    url = base_url + task.path
    io = BenchIO(task)
    steps: list[dict] = []
    cost, tool_calls = 0.0, 0

    def on_cost(run_cost, _total):  # keeps the spend known even if the run later raises
        nonlocal cost
        cost = run_cost

    browser = Browser(headless=True)
    try:
        browser.start(url)
        executor = RecordingExecutor(ToolExecutor(browser, io, url, task.goal))
        steps = executor.steps
        result = run_agent(task.goal, url, executor, io, ledger, call_model=call_model,
                           max_steps=max_steps, run_limit=run_limit, on_cost=on_cost, model=model)
        status, tool_calls = result.status, result.tool_calls
        passed, reason = task.check(_read_state(browser, task.site), io.interaction)
    except Exception as e:
        status, passed, reason = "error", False, type(e).__name__
    finally:
        browser.close()
    return RunRow(model=model.name, task=task.id, repeat=1, passed=passed, reason=reason,
                  status=status, tool_calls=tool_calls, cost_usd=cost,
                  seconds=round(time.monotonic() - started, 2), limit_hit=status in LIMIT_STATUSES,
                  questions=io.interaction.questions,
                  confirms=io.interaction.order_confirms + io.interaction.change_confirms,
                  steps=steps, narration=io.narration)


def run_bench(tasks: list[BenchTask], models: list[ModelSpec], repeat: int, budget: float,
              ledger: Ledger, urls: dict[str, str], rows: list[RunRow], *, out_path: Path,
              runner=run_one, on_row=None) -> list[RunRow]:
    """Run repeat -> task -> model within `budget`, adding each row to `rows` and to `out_path`.

    Stops before a run when less than MIN_LEFT_USD is left, and after a run that hit the app's
    total spending limit.
    """
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    spent = 0.0
    for r in range(1, repeat + 1):
        for task in tasks:
            for model in models:
                remaining = budget - spent
                if remaining < MIN_LEFT_USD:
                    return rows
                row = replace(runner(task, model, urls[task.site], ledger,
                                     run_limit=min(BENCH_RUN_LIMIT_USD, remaining)), repeat=r)
                spent += row.cost_usd
                rows.append(row)
                with out_path.open("a", encoding="utf-8") as out:
                    out.write(json.dumps(asdict(row), ensure_ascii=False) + "\n")
                if on_row:
                    on_row(row)
                if row.status == "total_budget":
                    return rows
    return rows
