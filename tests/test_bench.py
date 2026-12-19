from webpage_agent.bench import DEFAULT_ANSWER, BenchIO, RecordingExecutor
from webpage_agent.bench_tasks import BenchTask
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
