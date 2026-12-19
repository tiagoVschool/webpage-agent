"""Benchmark: a scripted user, a tool-step recorder, and the runner that scores each run."""
import argparse
import json
import sys
import time
from dataclasses import asdict, dataclass, replace
from pathlib import Path

import anthropic
from playwright.sync_api import Error as PlaywrightError

from webpage_agent.agent import build_request, call_model_default, run_agent
from webpage_agent.bench_tasks import STATE_JS, TASKS, BenchTask, Interaction
from webpage_agent.browser import Browser
from webpage_agent.config import BENCH_RESULTS_DIR, BENCH_SITES_DIR, LEDGER_PATH, TOTAL_LIMIT_USD
from webpage_agent.demo_server import start_demo_server, start_static_server
from webpage_agent.ledger import Ledger, LedgerError, estimate_cost
from webpage_agent.models import MODELS, ModelSpec
from webpage_agent.tools import ToolExecutor, ToolOutcome

DEFAULT_ANSWER = "Use your best judgment."
BENCH_MAX_STEPS = 50        # tool calls per run
BENCH_RUN_LIMIT_USD = 0.50  # most one run may spend
MIN_LEFT_USD = 0.05         # no new run starts with less than this left of the budget
LIMIT_STATUSES = {"run_budget": "the run's spending limit", "step_limit": "the step limit"}  # never a pass
LEDGER_ERROR = "ledger_error"  # run status when the ledger failed; run_bench then raises BenchStopped
STOP_STATUSES = (LEDGER_ERROR, "total_budget")  # the bench stopped; not a verdict on the model
FAULT_STATUSES = ("api_error", "error", "aborted")  # failed outside the model; not a verdict on it
MAX_FAULTS_IN_A_ROW = 3  # then run_bench raises BenchStopped


class BenchStopped(Exception):
    """The bench can't go on: its spend can't be read from or recorded in the ledger, or
    runs keep failing outside the model."""


def _brief(text) -> str:
    """Error text for a reason: one line, at most 200 characters."""
    return " ".join(str(text).split())[:200]


def _detail(row: "RunRow") -> str:
    """The row's reason without the status that a failure outside the model starts it with."""
    return row.reason.removeprefix(f"{row.status}: ")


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


def _on_site(url: str, base_url: str) -> bool:
    base = base_url.rstrip("/")
    return url == base or url.startswith(base + "/")


def _unreadable(site: str, state) -> bool:
    """No state to score: no page, the site's storage unreachable, or (music) no app on the page."""
    if not isinstance(state, dict):
        return True
    if site == "store":
        return state.get("cart") is None or state.get("orders") is None
    return state.get("state") is None or not state.get("songs")


def _end_state(browser: Browser, site: str, start_url: str, base_url: str) -> dict | None:
    """The site's state where the run ended. A run can end off the site's pages (go_back from
    the start page reaches about:blank; a 404 page has no app), so then the start page is opened
    again and read: the harness does this, not the agent, and neither site's state changes."""
    if _on_site(browser.url, base_url):
        state = _read_state(browser, site)
        if not _unreadable(site, state):
            return state
    browser.go_to(start_url)
    return _read_state(browser, site)


def run_one(task: BenchTask, model: ModelSpec, base_url: str, ledger: Ledger, *, run_limit: float,
            call_model=call_model_default, max_steps: int = BENCH_MAX_STEPS) -> RunRow:
    """One run in a fresh headless browser, scored from the site's end state, finished or not.
    A run stopped by a limit is never a pass; its reason says which limit and how the end state was.

    A ledger failure becomes status LEDGER_ERROR (reason: what failed); any other exception from
    the run or the check becomes status "error". A failure outside the model (FAULT_STATUSES) is
    not scored: its reason is "<status>: <error text>". The cost counts every paid call, even one
    the ledger failed to record. The browser is always closed.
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
        if status in FAULT_STATUSES:
            passed, reason = False, f"{status}: {_brief(result.summary)}"
        else:
            passed, reason = task.check(_end_state(browser, task.site, url, base_url), io.interaction)
        if status in LIMIT_STATUSES:  # a run stopped by a limit is not a pass, whatever the end state
            stopped = f"stopped at {LIMIT_STATUSES[status]}"
            passed, reason = False, f"{stopped} (end state was right)" if passed else f"{stopped}: {reason}"
    except BenchStopped as e:
        status, passed, reason = LEDGER_ERROR, False, str(e)
    except Exception as e:
        status, passed, reason = "error", False, f"error: {type(e).__name__}: {_brief(e)}"
    finally:
        try:
            browser.close()
        except Exception:  # e.g. Ctrl+C also reached the Playwright driver: keep the run's own outcome
            pass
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
    LEDGER_ERROR row: spend the ledger can't see must not continue. Raises BenchStopped too after
    recording the MAX_FAULTS_IN_A_ROW-th failure outside the model in a row (e.g. the API is down).
    """
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    spent = 0.0
    faults = 0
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
                faults = faults + 1 if row.status in FAULT_STATUSES else 0
                if faults == MAX_FAULTS_IN_A_ROW:
                    raise BenchStopped(f"{faults} runs in a row failed outside the model; the last was "
                                       f"{row.status}: {_detail(row)}")
    return rows


ROUGH_COST_PER_RUN = {"opus": 0.09, "sonnet": 0.05, "haiku": 0.003}  # USD, typical run
CHECK_COST_PER_MODEL = 0.01  # a one-word reply
DEFAULT_BUDGET_USD = 2.00


def _money(x: float) -> str:
    return f"${x:.2f}"


def _table(header: list[str], body: list[list[str]]) -> list[str]:
    widths = [max(len(r[i]) for r in [header, *body]) for i in range(len(header))]
    return ["  ".join(c.ljust(w) if i == 0 else c.rjust(w) for i, (c, w) in enumerate(zip(r, widths)))
            for r in [header, *body]]


def summarize(rows: list[RunRow], models: list[str]) -> str:
    """The comparison table. Only (task, repeat) pairs that every model ran count, so a stopped
    bench never compares one model's easy tasks against another's hard ones. A row that records
    a stop (total budget, ledger error) or a failure outside the model (API error, crash) is not
    a model's attempt, so its pair is incomplete."""
    seen = {(r.task, r.repeat) for r in rows if r.model in models}
    attempts = [r for r in rows
                if r.model in models and r.status not in STOP_STATUSES + FAULT_STATUSES]
    complete = {p for p in seen if all(any(r.model == m and (r.task, r.repeat) == p for r in attempts)
                                       for m in models)}
    counted = [r for r in attempts if (r.task, r.repeat) in complete]
    lines: list[str] = []
    if counted:
        body = []
        for m in models:
            mine = [r for r in counted if r.model == m]
            n, passed = len(mine), sum(r.passed for r in mine)
            cost = sum(r.cost_usd for r in mine)
            body.append([m, str(n), f"{passed}/{n}", f"{round(100 * passed / n)}%",
                         str(sum(r.limit_hit for r in mine)),
                         f"{sum(r.tool_calls for r in mine) / n:.1f}", _money(cost / n),
                         _money(cost / passed) if passed else "—",
                         f"{sum(r.seconds for r in mine) / n:.0f}"])
        lines += _table(["model", "runs", "passed", "pass%", "limit", "calls", "$/run", "$/pass", "secs"],
                        body)
        lines.append("")
        grid = []
        for t in sorted({r.task for r in counted}, key=[r.task for r in counted].index):
            cells = []
            for m in models:
                mine = [r for r in counted if r.task == t and r.model == m]
                cells.append(f"{sum(r.passed for r in mine)}/{len(mine)}")
            grid.append([t, *cells])
        lines += _table(["task", *models], grid)
    else:
        lines.append("No runs completed for every model, so there is nothing to compare.")
    dropped = sorted(seen - complete)
    if dropped:
        lines.append("")
        lines.append("Incomplete (not counted): " + ", ".join(f"{t} r{r}" for t, r in dropped))
    return "\n".join(lines)


def check_models(models: list[ModelSpec], ledger: Ledger, *, call_model=call_model_default) -> dict[str, str]:
    """Send each model one tiny request: "accepted", or the API error's message."""
    result = {}
    for spec in models:
        try:
            response = call_model(build_request([{"role": "user", "content": "Reply with the word ok."}], spec))
        except anthropic.APIError as e:
            result[spec.name] = e.message
            continue
        ledger.add(estimate_cost(response.usage, spec))
        result[spec.name] = "accepted"
    return result


def _select_tasks(spec: str | None) -> list[BenchTask]:
    if not spec:
        return list(TASKS)
    chosen: list[BenchTask] = []
    for part in (p.strip() for p in spec.split(",") if p.strip()):
        for t in TASKS:
            if (t.id.startswith(part[:-1]) if part.endswith("*") else t.id == part) and t not in chosen:
                chosen.append(t)
    return chosen


def _parse(argv: list[str] | None) -> tuple[argparse.Namespace, list[ModelSpec], list[BenchTask]]:
    parser = argparse.ArgumentParser(prog="python -m webpage_agent.bench")
    parser.add_argument("--models", default="opus,sonnet,haiku")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--tasks")
    parser.add_argument("--budget", type=float, default=DEFAULT_BUDGET_USD)
    parser.add_argument("--yes", action="store_true")
    parser.add_argument("--check-models", action="store_true")
    parser.add_argument("--report", metavar="FILE")
    args = parser.parse_args(argv)
    names = [n.strip() for n in args.models.split(",") if n.strip()]
    unknown = [n for n in names if n not in MODELS]
    if not names or unknown:
        parser.error(f"unknown model {', '.join(unknown) or '(none given)'}; choose from {', '.join(MODELS)}")
    if args.repeat < 1:
        parser.error("--repeat must be at least 1")
    if not args.budget > 0:
        parser.error("--budget must be more than 0")
    tasks = _select_tasks(args.tasks)
    if not tasks:
        parser.error(f"no task matches {args.tasks!r}; known: {', '.join(t.id for t in TASKS)}")
    return args, [MODELS[n] for n in names], tasks


def _report(path: Path) -> int:
    """Print the table for a results file again: no API call, no server, no ledger, no question."""
    try:
        rows = [RunRow(**json.loads(line))
                for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    except (OSError, ValueError, TypeError) as e:
        print(f"Could not read {path}: {e}")
        return 2
    print(summarize(rows, list(dict.fromkeys(r.model for r in rows))))  # models in first-seen order
    return 0


def main(argv: list[str] | None = None, *, runner=run_one, call_model=call_model_default,
         ledger_path: Path = LEDGER_PATH, results_dir: Path = BENCH_RESULTS_DIR, input_fn=input) -> int:
    if hasattr(sys.stdout, "reconfigure"):  # the table uses characters some code pages lack
        sys.stdout.reconfigure(errors="replace")
    args, specs, tasks = _parse(argv)
    if args.report:
        return _report(Path(args.report))
    names = [s.name for s in specs]

    ledger = Ledger(ledger_path)
    try:
        total = ledger.total()
    except LedgerError as e:
        print(e)
        return 2
    if total >= TOTAL_LIMIT_USD:
        print(f"Spending limit reached: about ${total:.2f} used of the ${TOTAL_LIMIT_USD:.2f} app limit. "
              "Raise TOTAL_LIMIT_USD in webpage_agent/config.py only if you've added credits on purpose.")
        return 2

    per_model = ", ".join(f"{n} {_money(ROUGH_COST_PER_RUN[n])}" for n in names)
    if args.check_models:
        print(f"Check {len(specs)} models with one tiny request each: about "
              f"{_money(CHECK_COST_PER_MODEL * len(specs))}.")
    else:
        count = len(tasks) * len(specs) * args.repeat
        rough = args.repeat * len(tasks) * sum(ROUGH_COST_PER_RUN[n] for n in names)
        print(f"{count} runs ({len(tasks)} tasks × {len(specs)} models × {args.repeat} repeats). "
              f"Rough cost: about {_money(rough)} ({per_model}). Cap: {_money(args.budget)}.")
    if not args.yes:
        try:
            answer = input_fn("Start? [y/N] ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if answer not in ("y", "yes"):
            print("Not started; nothing spent.")
            return 0

    if args.check_models:
        try:
            result = check_models(specs, ledger, call_model=call_model)
        except (LedgerError, OSError) as e:
            print(f"Stopped: could not record a call in the ledger ({type(e).__name__}: {e})")
            return 1
        except KeyboardInterrupt:
            print("\nInterrupted.")
            return 130
        for name, outcome in result.items():
            print(f"{name}: {outcome}")
        return 0 if all(v == "accepted" for v in result.values()) else 1

    rows: list[RunRow] = []
    out_path = Path(results_dir) / f"{time.strftime('%Y%m%d-%H%M%S')}.jsonl"

    def progress(row: RunRow) -> None:
        verdict = "PASS" if row.passed else "FAIL"
        if row.status != "finished":  # e.g. "FAIL step_limit", "FAIL api_error"
            verdict += f" {row.status}"
        print(f"[{len(rows)}/{count}] {row.model} {row.task} r{row.repeat}: {verdict} ({_detail(row)}) "
              f"{_money(row.cost_usd)}", flush=True)

    servers = []
    code = 0
    try:
        store, store_url = start_demo_server(port=0)
        servers.append(store)
        music, music_url = start_static_server(BENCH_SITES_DIR / "music", port=0)
        servers.append(music)
        run_bench(tasks, specs, args.repeat, args.budget, ledger,
                  {"store": store_url, "music": music_url}, rows, out_path=out_path, runner=runner,
                  on_row=progress)
    except BenchStopped as e:
        print(f"Stopped: {e}")
        code = 1
    except KeyboardInterrupt:
        print("\nInterrupted.")
        code = 130
    finally:
        for server in servers:
            server.shutdown()
            server.server_close()
    print()
    print(summarize(rows, names))
    print(f"Results: {out_path}")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
