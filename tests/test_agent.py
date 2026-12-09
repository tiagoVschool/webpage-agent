import copy
import json
from types import SimpleNamespace

import anthropic
import pytest
from pytest import approx

from tests.helpers import FakeIO
from webpage_agent.agent import NOT_RUN, build_request, run_agent
from webpage_agent.ledger import Ledger
from webpage_agent.prompts import SYSTEM_PROMPT
from webpage_agent.terminal import UserAbort
from webpage_agent.tools import ToolOutcome


def usage(i=1000, o=100):
    return SimpleNamespace(input_tokens=i, output_tokens=o,
                           cache_creation_input_tokens=0, cache_read_input_tokens=0)


def tool(name, inp, id="t1"):
    return SimpleNamespace(type="tool_use", id=id, name=name, input=inp)


def resp(*content, stop="tool_use", u=None):
    return SimpleNamespace(content=list(content), stop_reason=stop, usage=u or usage())


def thinking(t):
    return SimpleNamespace(type="thinking", thinking=t)


def text(t):
    return SimpleNamespace(type="text", text=t)


FINISH = resp(tool("finish", {"summary": "done"}))


class FakeModel:
    def __init__(self, *responses):
        self.responses, self.requests = list(responses), []

    def __call__(self, params):
        self.requests.append(copy.deepcopy(params["messages"]))
        return self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]


class FakeExecutor:
    def __init__(self, raise_on=None):
        self.calls, self.raise_on = [], raise_on

    def execute(self, name, inp):
        self.calls.append((name, inp))
        if name == self.raise_on:
            raise UserAbort()
        if name == "finish":
            return ToolOutcome(inp["summary"], finished=True)
        return ToolOutcome("<page_snapshot>\nURL: x\n</page_snapshot>")


def run(model, tmp_path, ex=None, ledger_total=0.0, io=None, **kw):
    path = tmp_path / "usage.json"
    if ledger_total > 0:
        path.write_text(json.dumps({"total_usd": ledger_total}))
    ledger = Ledger(path)
    ex = ex or FakeExecutor()
    io = io or FakeIO()
    result = run_agent("buy milk", "http://127.0.0.1:8000/", ex, io, ledger,
                       call_model=model, **kw)
    return result, ex, io, ledger


def test_finish_ends_run(tmp_path):
    r, _, _, ledger = run(FakeModel(FINISH), tmp_path)
    assert r.status == "finished" and r.summary == "done"
    assert r.cost_usd == approx(0.006) and ledger.total() == approx(0.006)
    assert r.tool_calls == 1


def test_first_message_has_goal_and_snapshot(tmp_path):
    m = FakeModel(FINISH)
    run(m, tmp_path)
    first = m.requests[0][0]["content"]
    assert first.startswith("Goal: buy milk") and "<page_snapshot>" in first


def test_tool_results_sent_back(tmp_path):
    m = FakeModel(resp(tool("click", {"element_id": 3})), FINISH)
    _, ex, _, _ = run(m, tmp_path)
    assert ex.calls[1] == ("click", {"element_id": 3})
    last = m.requests[1][-1]
    assert last["role"] == "user" and len(last["content"]) == 1
    assert last["content"][0]["type"] == "tool_result"
    assert last["content"][0]["tool_use_id"] == "t1"


def test_build_request_shape():
    p = build_request([])
    assert p["model"] == "claude-opus-5-5"
    assert p["thinking"] == {"type": "adaptive", "display": "updates"}
    assert p["output_config"]["effort"] == "medium"
    assert p["betas"] == ["context-management-2025-06-27", "thinking-display-updates-2026-08-18"]
    assert "fallbacks" not in p
    assert p["tool_choice"] == {"type": "auto", "disable_parallel_tool_use": True}
    assert not {"temperature", "top_p", "top_k"} & set(p)


def test_system_prompt_rules():
    assert ("On any site other than localhost or 127.0.0.1, never click the button that places "
            "the order or pays, and never change options on a checkout page: summarize the cart "
            "and total and call wait_for_user.") in " ".join(SYSTEM_PROMPT.split())
    assert "Take one action per turn; element numbers change after every action." in SYSTEM_PROMPT


def test_system_prompt_real_site_rules():
    flat = " ".join(SYSTEM_PROMPT.split())
    assert ("If a cookie or consent banner is in the way, choose the option that rejects "
            "non-essential cookies or closes the banner; never accept tracking on the user's behalf.") in flat
    assert ("Never sign in, create an account or subscribe to anything; if the site requires it, "
            "call wait_for_user.") in flat
    assert "go_to only works on the starting site; to reach other pages, click links." in flat


def test_system_prompt_account_rules():
    flat = " ".join(SYSTEM_PROMPT.split())
    assert ("Only add to a playlist you created in this run unless the user says otherwise; "
            "ask before touching anything else in their account.") in flat
    assert "Don't play songs or videos unless the goal asks you to." in flat


@pytest.mark.parametrize("first", [tool("click", {"element_id": 5}, id="a"),
                                   tool("ask_user", {"question": "Which?", "options": []}, id="a")])
def test_only_first_action_in_a_turn_runs(tmp_path, first):
    second = tool("click", {"element_id": 6}, id="b")
    m = FakeModel(resp(first, second), FINISH)
    r, ex, _, _ = run(m, tmp_path)
    assert ex.calls[1:] == [(first.name, first.input), ("finish", {"summary": "done"})]
    assert [msg["role"] for msg in m.requests[1]] == ["user", "assistant", "user"]
    results = m.requests[1][-1]["content"]
    assert [x["tool_use_id"] for x in results] == ["a", "b"]
    assert results[0]["is_error"] is False
    assert results[1]["is_error"] is True and results[1]["content"] == NOT_RUN
    assert NOT_RUN == ("Not run: an earlier action in this turn changed the page or asked the "
                       "user; element numbers may have changed. Read the latest result and retry.")
    assert r.tool_calls == 2


def test_read_page_then_action_both_run(tmp_path):
    m = FakeModel(resp(tool("read_page", {}, id="a"), tool("click", {"element_id": 3}, id="b")),
                  FINISH)
    r, ex, _, _ = run(m, tmp_path)
    assert ex.calls[1:3] == [("read_page", {}), ("click", {"element_id": 3})]
    assert [x["is_error"] for x in m.requests[1][-1]["content"]] == [False, False]
    assert r.tool_calls == 3


def test_step_limit(tmp_path):
    r, _, _, _ = run(FakeModel(resp(tool("read_page", {}))), tmp_path, max_steps=3)
    assert r.status == "step_limit" and r.tool_calls == 3


def test_run_budget_stops(tmp_path):
    m = FakeModel(resp(tool("read_page", {}), u=usage(i=200_000, o=0)))
    r, _, _, _ = run(m, tmp_path, run_limit=1.50)
    assert r.status == "run_budget" and len(m.requests) == 2


def test_total_budget_refuses_to_start(tmp_path):
    m = FakeModel(FINISH)
    r, ex, _, _ = run(m, tmp_path, ledger_total=20.0)
    assert r.status == "total_budget" and not m.requests and not ex.calls


def test_total_budget_mid_run(tmp_path):
    m = FakeModel(resp(tool("read_page", {}), u=usage(i=200_000, o=0)))
    r, _, _, _ = run(m, tmp_path, ledger_total=19.5)
    assert r.status == "total_budget" and len(m.requests) == 1


def test_refusal(tmp_path):
    r, _, _, _ = run(FakeModel(resp(stop="refusal")), tmp_path)
    assert r.status == "refusal"


def test_refusal_content_is_not_narrated(tmp_path):
    m = FakeModel(resp(thinking("Partial plan."), text("Partial answer."), stop="refusal"))
    r, _, io, _ = run(m, tmp_path)
    assert r.status == "refusal" and io.narrations == []


def test_no_tool_call_nudges_once(tmp_path):
    m = FakeModel(resp(text("hm"), stop="end_turn"))
    r, _, _, _ = run(m, tmp_path)
    assert r.status == "no_tool_call" and len(m.requests) == 2
    assert "ask_user" in m.requests[1][-1]["content"]


def test_narration_from_thinking_and_text(tmp_path):
    m = FakeModel(resp(thinking("Searching for milk."), thinking(""), text("On it."),
                       tool("finish", {"summary": "done"})))
    _, _, io, _ = run(m, tmp_path)
    assert io.narrations[:2] == ["Searching for milk.", "On it."]


def test_api_error_reports(tmp_path):
    def boom(params):
        raise anthropic.AnthropicError("Could not resolve authentication method")
    r, _, _, ledger = run(boom, tmp_path)
    assert r.status == "api_error" and "ant auth login" in r.summary
    assert "python -m webpage_agent.key set" in r.summary
    assert ledger.total() == 0


def test_user_abort(tmp_path):
    m = FakeModel(resp(tool("ask_user", {"question": "q", "options": []})))
    r, _, _, _ = run(m, tmp_path, ex=FakeExecutor(raise_on="ask_user"))
    assert r.status == "aborted"


def test_run_agent_on_cost_callback(tmp_path):
    calls = []
    m = FakeModel(resp(tool("read_page", {})), FINISH)
    r, _, _, ledger = run(m, tmp_path, on_cost=lambda run_cost, total: calls.append((run_cost, total)))
    assert len(calls) == 2
    assert calls[0] == approx((0.006, 0.006)) and calls[1] == approx((0.012, 0.012))
    assert r.cost_usd == approx(0.012) and ledger.total() == approx(0.012)
