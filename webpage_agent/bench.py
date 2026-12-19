"""Benchmark: a scripted user, a tool-step recorder, and the runner that scores each run."""
import json
import time
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from playwright.sync_api import Error as PlaywrightError

from webpage_agent.agent import call_model_default, run_agent
from webpage_agent.bench_tasks import STATE_JS, BenchTask, Interaction
from webpage_agent.browser import Browser
from webpage_agent.ledger import Ledger, LedgerError
from webpage_agent.models import ModelSpec
from webpage_agent.tools import ToolExecutor, ToolOutcome

DEFAULT_ANSWER = "Use your best judgment."
BENCH_MAX_STEPS = 50        # tool calls per run
BENCH_RUN_LIMIT_USD = 0.50  # most one run may spend
MIN_LEFT_USD = 0.05         # no new run starts with less than this left of the budget
LIMIT_STATUSES = ("run_budget", "step_limit")
LEDGER_ERROR = "ledger_error"  # run status when the ledger failed; run_bench then raises BenchStopped


class BenchStopped(Exception):
    """The bench can't go on: its spend can't be read from or recorded in the ledger."""


class _RunLedger:
    """The ledger as one run sees it: counts each amount toward the run's cost before recording it,
    and turns a ledger failure into BenchStopped, since spend nobody can see must stop the bench."""

    def __init__(self, ledger: Ledger):
        self._ledger = ledger
        self.cost = 0.0

    def total(self) -> float:
        try:
            return self._ledger.total()
        except (LedgerError, OSError) as e:
            raise BenchStopped(f"could not read the ledger ({type(e).__name__}: {e})") from e

    def add(self, amount: float) -> float:
        self.cost += amount
        try:
            return self._ledger.add(amount)
        except (LedgerError, OSError) as e:
            raise BenchStopped(f"could not record a ${amount:.4f} call in the ledger "
                               f"({type(e).__name__}: {e})") from e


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

    A ledger failure becomes status LEDGER_ERROR (reason: what failed); any other exception from
    the run or the check becomes status "error". The cost counts every paid call, even one the
    ledger failed to record. The browser is always closed.
    """
    started = time.monotonic()
    url = base_url + task.path
    io = BenchIO(task)
    run_ledger = _RunLedger(ledger)
    steps: list[dict] = []
    tool_calls = 0
    browser = Browser(headless=True)
    try:
        browser.start(url)
        executor = RecordingExecutor(ToolExecutor(browser, io, url, task.goal))
        steps = executor.steps
        result = run_agent(task.goal, url, executor, io, run_ledger, call_model=call_model,
                           max_steps=max_steps, run_limit=run_limit, model=model)
        status, tool_calls = result.status, result.tool_calls
        passed, reason = task.check(_read_state(browser, task.site), io.interaction)
    except BenchStopped as e:
        status, passed, reason = LEDGER_ERROR, False, str(e)
    except Exception as e:
        status, passed, reason = "error", False, type(e).__name__
    finally:
        browser.close()
    return RunRow(model=model.name, task=task.id, repeat=1, passed=passed, reason=reason,
                  status=status, tool_calls=tool_calls, cost_usd=run_ledger.cost,
                  seconds=round(time.monotonic() - started, 2), limit_hit=status in LIMIT_STATUSES,
                  questions=io.interaction.questions,
                  confirms=io.interaction.order_confirms + io.interaction.change_confirms,
                  steps=steps, narration=io.narration)


def run_bench(tasks: list[BenchTask], models: list[ModelSpec], repeat: int, budget: float,
              ledger: Ledger, urls: dict[str, str], rows: list[RunRow], *, out_path: Path,
              runner=run_one, on_row=None) -> list[RunRow]:
    """Run repeat -> task -> model within `budget`, adding each row to `rows` and to `out_path`.

    Stops before a run when less than MIN_LEFT_USD is left, and after a run that hit the app's
    total spending limit. Raises BenchStopped (its message is the row's reason) after recording a
    LEDGER_ERROR row: spend the ledger can't see must not continue.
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
                if row.status == LEDGER_ERROR:
                    raise BenchStopped(row.reason)
                if row.status == "total_budget":
                    return rows
    return rows
