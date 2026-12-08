import pytest

from tests.helpers import FakeIO
from webpage_agent.terminal import TerminalIO, UserAbort


def scripted(*lines):
    it = iter(lines)

    def fn(prompt=""):
        try:
            return next(it)
        except StopIteration:
            raise EOFError

    return fn


def quiet(*lines):
    return TerminalIO(scripted(*lines), lambda *a: None)


def test_ask_picks_option():
    assert quiet("2").ask("Which?", ["A", "B"]) == "B"


def test_ask_reprompts():
    assert quiet("", "9", "1").ask("Which?", ["A", "B"]) == "A"


def test_ask_something_else():
    assert quiet("3", "oat milk").ask("Which?", ["A", "B"]) == "oat milk"


def test_ask_something_else_rejects_blank():
    assert quiet("3", "", "oat milk").ask("Which?", ["A", "B"]) == "oat milk"


def test_ask_free_text():
    assert quiet("skip it").ask("Which?", ["A"]) == "skip it"


def test_ask_empty_options_only_something_else():
    assert quiet("1", "whole gallon").ask("Which?", []) == "whole gallon"


def test_ask_prints_numbered_options():
    out = []
    TerminalIO(scripted("1"), out.append).ask("Which?", ["A", "B"])
    assert out == ["Which?", "  1) A", "  2) B", "  3) Something else (type it)"]


@pytest.mark.parametrize("line,expected", [("y", True), ("Y", True), ("yes", True), ("", False), ("n", False)])
def test_confirm(line, expected):
    assert quiet(line).confirm("Place?") is expected


def test_eof_aborts():
    io = quiet()
    for call in (lambda: io.ask("Q", ["A"]), lambda: io.confirm("Q"), lambda: io.wait_for_enter("Q")):
        with pytest.raises(UserAbort):
            call()


def test_keyboard_interrupt_aborts():
    def fn(prompt=""):
        raise KeyboardInterrupt

    with pytest.raises(UserAbort):
        TerminalIO(fn, lambda *a: None).confirm("Q")


def test_narrate_prefix():
    out = []
    TerminalIO(scripted(), out.append).narrate("Searching")
    assert out == ["[agent] Searching"]


def test_wait_for_enter_prints_instructions():
    out = []
    TerminalIO(scripted(""), out.append).wait_for_enter("Log in")
    assert out == ["Log in", "Press Enter here when you're done."]


def test_fakeio_records_and_aborts_when_exhausted():
    io = FakeIO(answers=["B"], confirms=[True])
    assert io.ask("Q?", ["A", "B"]) == "B"
    assert io.asked == [("Q?", ["A", "B"])]
    assert io.confirm("Sure?") is True
    assert io.confirm_messages == ["Sure?"]
    io.wait_for_enter("do it")
    io.narrate("n")
    io.info("i")
    assert (io.waits, io.narrations, io.infos) == (["do it"], ["n"], ["i"])
    with pytest.raises(UserAbort):
        io.ask("Q?", [])
    with pytest.raises(UserAbort):
        io.confirm("x")
