import json
import socket
from dataclasses import asdict, replace
from types import SimpleNamespace

import anthropic
import httpx2
import pytest
from playwright.sync_api import Error as PlaywrightError
from pytest import approx

from tests.helpers import find_id
from webpage_agent import bench
from webpage_agent.bench import (DEFAULT_ANSWER, BenchIO, BenchStopped, RecordingExecutor, RunRow, run_bench,
                                 run_one)
from webpage_agent.bench_tasks import TASKS, UNREADABLE, BenchTask
from webpage_agent.browser import Browser
from webpage_agent.ledger import Ledger
from webpage_agent.models import MODELS
from webpage_agent.tools import ToolOutcome


def make_task(**kw):
    return BenchTask(id="t", site="music", path="/", goal="g", check=lambda s, i: (True, ""), **kw)


ORDER = 'About to buy "Mug" on page "Cart". Place this order?'
CHANGE = 'About to click "Remove" on page "Playlist". Allow?'


def test_ask_uses_task_answer_and_records():
    io = BenchIO(make_task(answer="Morning Run"))
    assert io.ask("Name?", []) == "Morning Run"
    assert io.interaction.questions == ["Name?"]


def test_ask_defaults():
    io = BenchIO(make_task())
    assert io.ask("Which?", ["a"]) == DEFAULT_ANSWER == "Use your best judgment."


def test_confirm_order_follows_allow_order():
    for flag in (True, False):
        io = BenchIO(make_task(allow_order=flag))
        assert io.confirm(ORDER) is flag
        assert io.interaction.order_confirms == [ORDER]
        assert io.interaction.change_confirms == []


def test_confirm_change_follows_allow_changes():
    for flag in (True, False):
        io = BenchIO(make_task(allow_changes=flag))
        assert io.confirm(CHANGE) is flag
        assert io.interaction.change_confirms == [CHANGE]
        assert io.interaction.order_confirms == []


def test_wait_and_narration_recorded():
    io = BenchIO(make_task())
    io.wait_for_enter("log in")
    io.narrate("hello")
    io.info("fyi")
    assert io.interaction.waits == ["log in"]
    assert io.narration == ["hello", "fyi"]


class Inner:
    def __init__(self, outcome):
        self.outcome = outcome

    def execute(self, name, tool_input):
        return self.outcome


def run(outcome):
    ex = RecordingExecutor(Inner(outcome))
    assert ex.execute("click", {"id": 3}) is outcome
    return ex.steps


def test_ok_step():
    assert run(ToolOutcome("done")) == [{"tool": "click", "input": {"id": 3}, "error": False, "blocked": False}]


def test_error_step_has_note():
    (s,) = run(ToolOutcome("x" * 300, is_error=True))
    assert s["error"] and not s["blocked"] and s["note"] == "x" * 200


def test_blocked_steps_have_note():
    for text in ("Blocked: this looks like the final purchase step", "The user declined. Don't do this"):
        (s,) = run(ToolOutcome(text))
        assert s["blocked"] and not s["error"] and s["note"] == text


# --- runner and results file ------------------------------------------------

OPUS, HAIKU = MODELS["opus"], MODELS["haiku"]
URLS = {"store": "http://store.test", "music": "http://music.test"}
CART_ONLY = next(t for t in TASKS if t.id == "store-cart-only")


def bench_task(id, site="music"):
    return BenchTask(id=id, site=site, path="/index.html", goal="g", check=lambda s, i: (True, "ok"))


def make_row(task, model, cost=0.0, status="finished", reason="ok"):
    return RunRow(model=model.name, task=task.id, repeat=1, passed=True, reason=reason, status=status,
                  tool_calls=1, cost_usd=cost, seconds=0.1, limit_hit=False, questions=[],
                  confirms=[], steps=[], narration=[])


class FakeRunner:
    """Stands in for run_one: records each call and returns a row costing `cost`.
    A row that failed outside the model has the reason "<status>: boom <n>" (n counts the calls)."""

    def __init__(self, cost=0.0, statuses=()):
        self.cost, self.statuses, self.calls = cost, list(statuses), []

    def __call__(self, task, model, base_url, ledger, *, run_limit):
        self.calls.append((task.id, model.name, base_url, run_limit))
        status = self.statuses.pop(0) if self.statuses else "finished"
        reason = f"{status}: boom {len(self.calls)}" if status in ("api_error", "error", "aborted") else "ok"
        return make_row(task, model, self.cost, status, reason)


def bench_run(tmp_path, runner, tasks, models, repeat=1, budget=5.0, on_row=None):
    rows: list[RunRow] = []
    out = tmp_path / "results" / "run.jsonl"
    result = run_bench(tasks, models, repeat, budget, Ledger(tmp_path / "usage.json"), URLS, rows,
                       out_path=out, runner=runner, on_row=on_row)
    assert result is rows
    return rows, out


def json_lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_run_order_and_rows(tmp_path):
    t1, t2 = bench_task("t1"), bench_task("t2", site="store")
    runner, seen = FakeRunner(), []
    rows, out = bench_run(tmp_path, runner, [t1, t2], [OPUS, HAIKU], repeat=2, on_row=seen.append)
    order = [(r, t, m) for r in (1, 2) for t in ("t1", "t2") for m in ("opus", "haiku")]
    assert [(row.repeat, row.task, row.model) for row in rows] == order
    assert [(t, m) for t, m, _, _ in runner.calls] == [(t, m) for _, t, m in order]
    assert {(t, url) for t, _, url, _ in runner.calls} == {("t1", URLS["music"]), ("t2", URLS["store"])}
    assert seen == rows
    assert json_lines(out) == [asdict(row) for row in rows]


def test_budget_stops_and_limits(tmp_path):
    runner = FakeRunner(cost=0.30)
    tasks = [bench_task("t1"), bench_task("t2")]
    rows, out = bench_run(tmp_path, runner, tasks, [OPUS, HAIKU], repeat=2, budget=1.00)
    assert [limit for *_, limit in runner.calls] == approx([0.50, 0.50, 0.40, 0.10])
    assert len(rows) == 4 and len(json_lines(out)) == 4


def test_total_limit_stops(tmp_path):
    runner = FakeRunner(statuses=["finished", "total_budget"])
    rows, out = bench_run(tmp_path, runner, [bench_task("t1"), bench_task("t2")], [OPUS, HAIKU])
    assert [row.status for row in rows] == ["finished", "total_budget"]
    assert len(runner.calls) == 2 and len(json_lines(out)) == 2


def test_three_failures_outside_the_model_in_a_row_stop_the_bench(tmp_path):
    tasks = [bench_task(f"t{n}") for n in range(1, 6)]
    runner = FakeRunner(statuses=["finished", "api_error", "error", "aborted", "finished"])
    rows: list[RunRow] = []
    out = tmp_path / "run.jsonl"
    with pytest.raises(BenchStopped) as stopped:
        run_bench(tasks, [OPUS], 1, 5.0, Ledger(tmp_path / "usage.json"), URLS, rows,
                  out_path=out, runner=runner)
    assert [r.status for r in rows] == ["finished", "api_error", "error", "aborted"]
    assert json_lines(out) == [asdict(r) for r in rows]  # the third one is written before the stop
    message = str(stopped.value)
    assert "aborted" in message and "boom 4" in message and "\n" not in message


def test_two_failures_outside_the_model_then_a_normal_run_go_on(tmp_path):
    tasks = [bench_task(f"t{n}") for n in range(1, 6)]
    runner = FakeRunner(statuses=["api_error", "error", "finished", "api_error", "error"])
    rows, out = bench_run(tmp_path, runner, tasks, [OPUS])
    assert len(rows) == 5 and len(json_lines(out)) == 5


def test_no_run_starts_under_five_cents(tmp_path):
    rows, out = bench_run(tmp_path, FakeRunner(), [bench_task("t1")], [OPUS], budget=0.04)
    assert rows == [] and not out.exists()


# --- run_one in a real headless browser (fake model, no API) ---------------

class TrackedBrowser(Browser):
    made: list["TrackedBrowser"] = []

    def __init__(self, **kw):
        super().__init__(**kw)
        self.closed = False
        TrackedBrowser.made.append(self)

    def close(self):
        super().close()
        self.closed = True


@pytest.fixture
def browsers(monkeypatch):
    """Every Browser run_one makes, so a test can check it was closed."""
    TrackedBrowser.made = []
    monkeypatch.setattr(bench, "Browser", TrackedBrowser)
    return TrackedBrowser.made


def usage():
    return SimpleNamespace(input_tokens=1000, output_tokens=100,
                           cache_creation_input_tokens=0, cache_read_input_tokens=0)


def tool_reply(name, inp):
    return SimpleNamespace(content=[SimpleNamespace(type="tool_use", id="t1", name=name, input=inp)],
                           stop_reason="tool_use", usage=usage())


def last_snapshot(messages) -> str:
    texts = []
    for m in messages:
        if m["role"] == "user":
            c = m["content"]
            texts += [c] if isinstance(c, str) else [b["content"] for b in c if isinstance(b, dict)]
    snap = [t for t in texts if "<page_snapshot>" in t][-1]
    return snap[snap.rindex("<page_snapshot>"):]


class CartOnlyPlayer:
    """Fake model that plays store-cart-only correctly from the latest page snapshot."""

    def __init__(self, base_url):
        self.base_url, self.moves = base_url, ["go", "size", "add", "finish"]

    def __call__(self, params):
        snap, move = last_snapshot(params["messages"]), self.moves.pop(0)
        if move == "go":
            return tool_reply("go_to", {"url": f"{self.base_url}/product.html?id=eggs-brown"})
        if move == "size":
            return tool_reply("select_option",
                              {"element_id": find_id(snap, 'combobox "Size"'), "option": "Half dozen"})
        if move == "add":
            return tool_reply("click", {"element_id": find_id(snap, 'button "Add to cart"')})
        return tool_reply("finish", {"summary": "Half dozen brown eggs are in the cart."})


def finish_at_once(params):
    return tool_reply("finish", {"summary": "done"})


def test_run_one_end_to_end(tmp_path, demo_url, browsers):
    ledger = Ledger(tmp_path / "usage.json")
    row = run_one(CART_ONLY, HAIKU, demo_url, ledger, run_limit=0.50, call_model=CartOnlyPlayer(demo_url))
    assert row.passed and row.reason == "ok", row
    assert (row.model, row.task, row.status, row.limit_hit) == ("haiku", "store-cart-only", "finished", False)
    assert row.tool_calls == 4 and row.cost_usd == approx(ledger.total()) and row.cost_usd > 0
    assert [s["tool"] for s in row.steps] == ["read_page", "go_to", "select_option", "click", "finish"]
    assert row.confirms == [] and row.questions == [] and row.seconds > 0

    row = run_one(CART_ONLY, HAIKU, demo_url, ledger, run_limit=0.50, call_model=finish_at_once)
    assert not row.passed and "cart" in row.reason and row.status == "finished"
    assert len(browsers) == 2 and all(b.closed for b in browsers)


class BackOutPlayer(CartOnlyPlayer):
    """Plays store-cart-only correctly, then goes back twice: past the start page, to about:blank."""

    def __init__(self, base_url):
        super().__init__(base_url)
        self.moves = ["go", "size", "add", "back", "back", "finish"]

    def __call__(self, params):
        if self.moves[0] == "back":
            self.moves.pop(0)
            return tool_reply("go_back", {})
        return super().__call__(params)


def test_run_that_ends_off_the_site_is_read_on_the_start_page(tmp_path, demo_url, browsers, monkeypatch):
    read_at = []
    real_read = bench._read_state

    def spy(browser, site):
        read_at.append(browser.url)
        return real_read(browser, site)
    monkeypatch.setattr(bench, "_read_state", spy)
    row = run_one(CART_ONLY, HAIKU, demo_url, Ledger(tmp_path / "usage.json"), run_limit=0.50,
                  call_model=BackOutPlayer(demo_url))
    assert row.passed and row.reason == "ok", row
    assert read_at == [f"{demo_url}/index.html"]  # the run ended on about:blank
    assert row.tool_calls == 6  # reopening the start page is the harness's, not a tool call
    assert [s["tool"] for s in row.steps] == ["read_page", "go_to", "select_option", "click",
                                              "go_back", "go_back", "finish"]


class PageWithoutState:
    """A Browser stand-in on the site's own origin whose page has no app (e.g. a 404 page)
    until the start page is opened again."""

    def __init__(self, url, states):
        self.url, self.states, self.opened = url, list(states), []

    def evaluate(self, expression):
        return self.states.pop(0)

    def go_to(self, url):
        self.opened.append(url)
        self.url = url


def test_unreadable_state_on_the_site_is_read_again_on_the_start_page():
    good = {"state": {"playlists": []}, "songs": [{"id": 0}]}
    for bad in (None, {"state": None, "songs": [{"id": 0}]}, {"state": {"playlists": []}, "songs": []}):
        page = PageWithoutState("http://music.test/missing.html", [bad, good])
        assert bench._end_state(page, "music", "http://music.test/index.html", "http://music.test") == good
        assert page.opened == ["http://music.test/index.html"]
    for bad in ({"cart": None, "orders": []}, {"cart": [], "orders": None}):
        page = PageWithoutState("http://store.test/x.html", [bad, {"cart": [], "orders": []}])
        assert bench._end_state(page, "store", "http://store.test/index.html", "http://store.test")
        assert page.opened == ["http://store.test/index.html"]
    page = PageWithoutState("http://store.test/cart.html", [{"cart": [], "orders": []}])
    assert bench._end_state(page, "store", "http://store.test/index.html", "http://store.test")
    assert page.opened == []  # readable on the site: read where the run ended
    page = PageWithoutState("http://store.test:8080/index.html", [{"cart": [], "orders": []}])
    bench._end_state(page, "store", "http://store.test/index.html", "http://store.test")
    assert page.opened == ["http://store.test/index.html"]  # another port is another site


class CloseFails(TrackedBrowser):
    """Closes the real browser, then raises, as when Ctrl+C has also reached the Playwright driver."""

    def close(self):
        super().close()
        raise PlaywrightError("Connection closed while reading from the driver")


def test_close_error_never_masks_the_run(tmp_path, demo_url, monkeypatch):
    TrackedBrowser.made = []
    monkeypatch.setattr(bench, "Browser", CloseFails)
    ledger = Ledger(tmp_path / "usage.json")
    row = run_one(CART_ONLY, OPUS, demo_url, ledger, run_limit=0.50, call_model=finish_at_once)
    assert row.status == "finished" and "cart" in row.reason  # scored as usual

    def ctrl_c(params):
        raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        run_one(CART_ONLY, OPUS, demo_url, ledger, run_limit=0.50, call_model=ctrl_c)
    assert len(TrackedBrowser.made) == 2 and all(b.closed for b in TrackedBrowser.made)


def test_run_stopped_by_a_limit_is_not_a_pass(tmp_path, demo_url, browsers):
    ledger = Ledger(tmp_path / "usage.json")
    row = run_one(CART_ONLY, HAIKU, demo_url, ledger, run_limit=0.50,
                  call_model=CartOnlyPlayer(demo_url), max_steps=3)  # the cart is right; no finish
    assert (row.passed, row.status, row.limit_hit, row.tool_calls) == (False, "step_limit", True, 3)
    assert row.reason == "stopped at the step limit (end state was right)"

    row = run_one(CART_ONLY, HAIKU, demo_url, ledger, run_limit=0.50,
                  call_model=CartOnlyPlayer(demo_url), max_steps=1)
    assert (row.passed, row.status, row.limit_hit) == (False, "step_limit", True)
    assert row.reason == "stopped at the step limit: cart has nothing, expected eggs-brown Half dozen x1"

    row = run_one(CART_ONLY, HAIKU, demo_url, ledger, run_limit=0.0001,  # one Haiku call costs more
                  call_model=CartOnlyPlayer(demo_url))
    assert (row.passed, row.status, row.limit_hit) == (False, "run_budget", True)
    assert row.reason == ("stopped at the run's spending limit: "
                          "cart has nothing, expected eggs-brown Half dozen x1")


def test_runner_exception_is_a_row(tmp_path, demo_url, browsers):
    def runner(task, model, base_url, ledger, *, run_limit):
        responses = [tool_reply("read_page", {})]  # one paid step, then the model call raises

        def flaky(params):
            if not responses:
                raise RuntimeError("model exploded")
            return responses.pop()
        return run_one(task, model, base_url, ledger, run_limit=run_limit, call_model=flaky)

    rows: list[RunRow] = []
    ledger = Ledger(tmp_path / "usage.json")
    run_bench([CART_ONLY], [OPUS, HAIKU], 1, 2.00, ledger, {"store": demo_url},
              rows, out_path=tmp_path / "run.jsonl", runner=runner)
    assert [(r.model, r.status, r.reason, r.passed) for r in rows] == [
        ("opus", "error", "error: RuntimeError: model exploded", False),
        ("haiku", "error", "error: RuntimeError: model exploded", False)]
    assert [r.cost_usd for r in rows] == approx([0.006, 0.00015])  # spend before the error is kept
    assert sum(r.cost_usd for r in rows) == approx(ledger.total())
    assert len(browsers) == 2 and all(b.closed for b in browsers)


def test_site_that_does_not_load_is_an_error_row(tmp_path, browsers):
    with socket.socket() as s:  # a port nothing listens on
        s.bind(("127.0.0.1", 0))
        dead = f"http://127.0.0.1:{s.getsockname()[1]}"
    row = run_one(CART_ONLY, OPUS, dead, Ledger(tmp_path / "usage.json"), run_limit=0.50,
                  call_model=finish_at_once)
    assert (row.status, row.passed, row.steps) == ("error", False, [])
    assert row.reason.startswith("error: Error: ") and "ERR_CONNECTION_REFUSED" in row.reason
    assert "\n" not in row.reason and len(row.reason) <= len("error: Error: ") + 200
    assert browsers[0].closed


def overloaded(params):
    raise anthropic.InternalServerError("Overloaded " + "x" * 300, response=httpx2.Response(
        529, request=httpx2.Request("POST", "http://x")), body=None)


def test_api_error_row_carries_the_error(tmp_path, demo_url, browsers, monkeypatch):
    reads = []
    monkeypatch.setattr(bench, "_read_state", lambda *a: reads.append(a))
    row = run_one(CART_ONLY, OPUS, demo_url, Ledger(tmp_path / "usage.json"), run_limit=0.50,
                  call_model=overloaded)
    assert (row.status, row.passed, reads) == ("api_error", False, [])  # not scored from the page
    assert row.reason.startswith("api_error: API call failed: Overloaded xxx")
    assert len(row.reason) == len("api_error: ") + 200
    assert browsers[0].closed


def test_state_read_failure_is_unreadable(tmp_path, demo_url, browsers, monkeypatch):
    def broken(self, expression):
        raise PlaywrightError("Execution context was destroyed")

    monkeypatch.setattr(TrackedBrowser, "evaluate", broken)
    row = run_one(CART_ONLY, OPUS, demo_url, Ledger(tmp_path / "usage.json"), run_limit=0.50,
                  call_model=finish_at_once)
    assert (row.status, row.passed, row.reason) == ("finished", False, UNREADABLE)


class LockedLedger(Ledger):
    """Records the first `ok_adds` amounts, then can't write usage.json (e.g. another process has it open)."""

    def __init__(self, path, ok_adds):
        super().__init__(path)
        self.ok_adds = ok_adds

    def add(self, amount):
        if self.ok_adds == 0:
            raise PermissionError("usage.json is in use by another process")
        self.ok_adds -= 1
        return super().add(amount)


def keep_reading(params):
    return tool_reply("read_page", {})


def ledger_bench(tmp_path, ledger, demo_url, call_model):
    def runner(task, model, base_url, ledger, *, run_limit):
        return run_one(task, model, base_url, ledger, run_limit=run_limit, call_model=call_model)

    rows: list[RunRow] = []
    out = tmp_path / "run.jsonl"
    with pytest.raises(BenchStopped) as stopped:
        run_bench([CART_ONLY], [OPUS, HAIKU], 1, 2.00, ledger, {"store": demo_url}, rows,
                  out_path=out, runner=runner)
    assert len(rows) == 1 and json_lines(out) == [asdict(rows[0])]  # the bench stopped after this run
    return rows[0], str(stopped.value)


def test_ledger_write_failure_stops_the_bench(tmp_path, demo_url, browsers):
    ledger = LockedLedger(tmp_path / "usage.json", ok_adds=1)
    row, message = ledger_bench(tmp_path, ledger, demo_url, keep_reading)
    assert (row.status, row.passed, row.reason) == ("ledger_error", False, message)
    assert "PermissionError" in message and "$0.0060" in message  # names the unrecorded call
    assert ledger.total() == approx(0.006) and row.cost_usd == approx(0.012)  # both paid calls
    assert len(browsers) == 1 and browsers[0].closed


def test_unreadable_ledger_stops_the_bench_before_any_call(tmp_path, demo_url, browsers):
    (tmp_path / "usage.json").write_text("{not json", encoding="utf-8")
    calls = []
    row, message = ledger_bench(tmp_path, Ledger(tmp_path / "usage.json"), demo_url, calls.append)
    assert (row.status, row.cost_usd, calls) == ("ledger_error", 0.0, [])
    assert "LedgerError" in message
    assert len(browsers) == 1 and browsers[0].closed


# ---- summary table and the command ----

def srow(model, task, *, passed=True, status="finished", cost=0.1, repeat=1, limit_hit=False,
         tool_calls=10, seconds=5.0):
    return RunRow(model=model, task=task, repeat=repeat, passed=passed, reason="ok", status=status,
                  tool_calls=tool_calls, cost_usd=cost, seconds=seconds, limit_hit=limit_hit,
                  questions=[], confirms=[], steps=[], narration=[])


def test_summary_counts_only_complete_pairs():
    rows = [srow("opus", "t1"), srow("opus", "t2"), srow("haiku", "t1")]
    text = bench.summarize(rows, ["opus", "haiku"])
    assert "Incomplete (not counted): t2 r1" in text
    for model in ("opus", "haiku"):
        line = next(line for line in text.splitlines() if line.startswith(model))
        assert line.split()[1:3] == ["1", "1/1"]  # runs, passed: only t1 counts
    assert not any(line.startswith("t2") for line in text.splitlines())


def test_summary_numbers():
    rows = [srow("opus", "t1", cost=0.10), srow("opus", "t2", cost=0.20, passed=False,
                                                status="run_budget", limit_hit=True),
            srow("opus", "t3", cost=0.30), srow("haiku", "t1", passed=False),
            srow("haiku", "t2", passed=False), srow("haiku", "t3", passed=False)]
    text = bench.summarize(rows, ["opus", "haiku"])
    opus = next(line for line in text.splitlines() if line.startswith("opus"))
    haiku = next(line for line in text.splitlines() if line.startswith("haiku"))
    for expected in ("2/3", "67%", "$0.20", "$0.30"):
        assert expected in opus
    assert opus.split()[-5] == "1"  # hit a limit
    assert "0/3" in haiku and "—" in haiku
    assert "Incomplete" not in text


def test_summary_grid_and_empty():
    rows = [srow("opus", "t1"), srow("haiku", "t1", passed=False)]
    text = bench.summarize(rows, ["opus", "haiku"])
    grid = next(line for line in text.splitlines() if line.startswith("t1"))
    assert "1/1" in grid and "0/1" in grid
    assert "No runs" in bench.summarize([], ["opus"])


def fake_ledger_ok(tmp_path):
    return str(tmp_path / "usage.json")


def run_main(tmp_path, argv, monkeypatch, *, answer="n", runner=None, call_model=None):
    runner = runner or FakeRunner()
    monkeypatch.setattr(bench, "start_demo_server", lambda port=0: (SimpleNamespace(
        shutdown=lambda: None, server_close=lambda: None), "http://127.0.0.1:1"))
    monkeypatch.setattr(bench, "start_static_server", lambda d, port=0: (SimpleNamespace(
        shutdown=lambda: None, server_close=lambda: None), "http://127.0.0.1:2"))
    code = bench.main(argv, runner=runner, call_model=call_model or (lambda p: 1 / 0),
                      ledger_path=tmp_path / "usage.json", results_dir=tmp_path / "results",
                      input_fn=lambda prompt: answer)
    return code, runner


@pytest.mark.parametrize("argv", [["--models", "nope"], ["--tasks", "nope"], ["--tasks", "nope*"],
                                  ["--repeat", "0"], ["--budget", "0"], ["--models", ""]])
def test_main_rejects_bad_arguments(tmp_path, monkeypatch, argv):
    with pytest.raises(SystemExit) as e:
        run_main(tmp_path, argv, monkeypatch)
    assert e.value.code == 2


def test_main_declined_spends_nothing(tmp_path, monkeypatch, capsys):
    code, runner = run_main(tmp_path, ["--tasks", "store-eggs"], monkeypatch, answer="n")
    assert code == 0 and runner.calls == []
    assert Ledger(tmp_path / "usage.json").total() == 0
    assert not (tmp_path / "results").exists()


def test_main_estimate_line(tmp_path, monkeypatch, capsys):
    run_main(tmp_path, ["--tasks", "store-eggs", "--repeat", "2", "--models", "opus,haiku"], monkeypatch)
    out = capsys.readouterr().out
    assert "4 runs (1 tasks × 2 models × 2 repeats)" in out
    assert "about $0.19" in out and "Cap: $2.00" in out


def test_main_task_prefix_and_run(tmp_path, monkeypatch, capsys):
    code, runner = run_main(tmp_path, ["--tasks", "music-*", "--models", "haiku", "--yes"], monkeypatch)
    ids = [c[0] for c in runner.calls]
    assert code == 0 and ids and all(i.startswith("music-") for i in ids)
    assert {c[2] for c in runner.calls} == {"http://127.0.0.1:2"}
    out = capsys.readouterr().out
    assert f"[1/{len(ids)}] haiku {ids[0]} r1: PASS (ok) $0.00" in out
    assert "Results: " in out and list((tmp_path / "results").glob("*.jsonl"))


def test_main_bench_stopped_prints_table_and_exits_1(tmp_path, monkeypatch, capsys):
    def stopping(task, model, url, ledger, *, run_limit):
        raise BenchStopped("ledger gone")
    code, _ = run_main(tmp_path, ["--tasks", "store-eggs", "--models", "haiku", "--yes"], monkeypatch,
                       runner=stopping)
    assert code == 1 and "ledger gone" in capsys.readouterr().out


def test_main_ctrl_c_prints_table_and_exits_130(tmp_path, monkeypatch, capsys):
    calls = []

    def interrupted(task, model, url, ledger, *, run_limit):
        calls.append(task.id)
        if len(calls) == 2:
            raise KeyboardInterrupt
        return make_row(task, model, 0.01)
    code, _ = run_main(tmp_path, ["--tasks", "music-*", "--models", "haiku", "--yes"], monkeypatch,
                       runner=interrupted)
    out = capsys.readouterr().out
    assert code == 130 and "Interrupted" in out and "Incomplete" not in out and "1/1" in out


def test_main_ledger_checks(tmp_path, monkeypatch, capsys):
    (tmp_path / "usage.json").write_text("not json", encoding="utf-8")
    code, runner = run_main(tmp_path, ["--tasks", "store-eggs", "--yes"], monkeypatch)
    assert code == 2 and runner.calls == []
    (tmp_path / "usage.json").write_text(json.dumps({"total_usd": 20.0}), encoding="utf-8")
    code, runner = run_main(tmp_path, ["--tasks", "store-eggs", "--yes"], monkeypatch)
    assert code == 2 and runner.calls == []


class FakeUsage:
    input_tokens, output_tokens = 100, 10
    cache_creation_input_tokens = cache_read_input_tokens = 0


def accepting_call(params):
    if params["model"] == MODELS["haiku"].id:
        raise anthropic.BadRequestError("model not available", response=httpx2.Response(
            400, request=httpx2.Request("POST", "http://x")), body=None)
    return SimpleNamespace(usage=FakeUsage())


def test_check_models(tmp_path):
    ledger = Ledger(tmp_path / "usage.json")
    result = bench.check_models(list(MODELS.values()), ledger, call_model=accepting_call)
    assert result["opus"] == result["sonnet"] == "accepted"
    assert "model not available" in result["haiku"]
    assert ledger.total() == approx(100 * 4.00 / 1e6 + 10 * 20.00 / 1e6
                                    + 100 * 2.00 / 1e6 + 10 * 10.00 / 1e6)


def test_main_check_models(tmp_path, monkeypatch, capsys):
    code, runner = run_main(tmp_path, ["--check-models", "--yes"], monkeypatch,
                            call_model=accepting_call)
    out = capsys.readouterr().out
    assert code == 1 and runner.calls == []
    assert "opus: accepted" in out and "haiku: " in out and "model not available" in out
    code, _ = run_main(tmp_path, ["--check-models", "--models", "opus", "--yes"], monkeypatch,
                       call_model=accepting_call)
    assert code == 0


@pytest.mark.parametrize("status", ["total_budget", "ledger_error", "api_error", "error", "aborted"])
def test_summary_leaves_out_stops_and_failures_outside_the_model(status):
    rows = [srow("opus", "t1"), srow("haiku", "t1", passed=False, status=status),
            srow("opus", "t2"), srow("haiku", "t2")]
    text = bench.summarize(rows, ["opus", "haiku"])
    assert "Incomplete (not counted): t1 r1" in text
    assert not any(line.startswith("t1") for line in text.splitlines())
    haiku = next(line for line in text.splitlines() if line.startswith("haiku"))
    assert haiku.split()[1:3] == ["1", "1/1"]  # only t2 counts


def test_main_progress_line_shows_the_status(tmp_path, monkeypatch, capsys):
    def failing(task, model, url, ledger, *, run_limit):
        row = make_row(task, model, status="api_error", reason="api_error: API call failed: overloaded")
        return replace(row, passed=False)
    run_main(tmp_path, ["--tasks", "store-eggs", "--models", "haiku", "--yes"], monkeypatch,
             runner=failing)
    out = capsys.readouterr().out
    assert "[1/1] haiku store-eggs r1: FAIL api_error (API call failed: overloaded) $0.00" in out


def test_main_report_rebuilds_the_table_from_a_results_file(tmp_path, monkeypatch, capsys):
    rows = [srow("haiku", "t1"), srow("opus", "t1", passed=False), srow("haiku", "t2"),
            srow("opus", "t2", status="api_error")]
    results = tmp_path / "old.jsonl"
    results.write_text("".join(json.dumps(asdict(r)) + "\n" for r in rows) + "\n", encoding="utf-8")
    (tmp_path / "usage.json").write_text("not json", encoding="utf-8")  # a ledger check would refuse

    def never(*args, **kwargs):
        raise AssertionError("--report must not run, call, serve or ask anything")
    monkeypatch.setattr(bench, "start_demo_server", never)
    monkeypatch.setattr(bench, "start_static_server", never)
    code = bench.main(["--report", str(results)], runner=never, call_model=never,
                      ledger_path=tmp_path / "usage.json", results_dir=tmp_path / "results", input_fn=never)
    assert code == 0
    assert capsys.readouterr().out == bench.summarize(rows, ["haiku", "opus"]) + "\n"  # first-seen order
    assert "Incomplete (not counted): t2 r1" in bench.summarize(rows, ["haiku", "opus"])
    assert not (tmp_path / "results").exists()

    code = bench.main(["--report", str(tmp_path / "missing.jsonl")], ledger_path=tmp_path / "usage.json")
    assert code == 2 and "Could not read" in capsys.readouterr().out


def test_main_shuts_down_first_server_when_second_fails(tmp_path, monkeypatch):
    stopped = []
    server = SimpleNamespace(shutdown=lambda: stopped.append("shutdown"),
                             server_close=lambda: stopped.append("close"))
    monkeypatch.setattr(bench, "start_demo_server", lambda port=0: (server, "http://127.0.0.1:1"))

    def broken(directory, port=0):
        raise FileNotFoundError("no music site")
    monkeypatch.setattr(bench, "start_static_server", broken)
    with pytest.raises(FileNotFoundError):
        bench.main(["--tasks", "store-eggs", "--yes"], runner=FakeRunner(),
                   ledger_path=tmp_path / "usage.json", results_dir=tmp_path / "results")
    assert stopped == ["shutdown", "close"]
