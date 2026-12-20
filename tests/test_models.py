from types import SimpleNamespace

from pytest import approx

from tests.helpers import FakeIO
from webpage_agent import config
from webpage_agent.agent import build_request, run_agent
from webpage_agent.ledger import Ledger, estimate_cost
from webpage_agent.models import DEFAULT_MODEL, MODELS
from webpage_agent.tools import ToolOutcome


def u(**kw):
    fields = dict(input_tokens=0, output_tokens=0,
                  cache_creation_input_tokens=0, cache_read_input_tokens=0)
    fields.update(kw)
    return SimpleNamespace(**fields)


def test_default_model_matches_config():
    assert DEFAULT_MODEL.id == config.MODEL and DEFAULT_MODEL.prices == config.PRICES_PER_MTOK


def test_request_uses_spec():
    h = build_request([], MODELS["haiku"])
    assert h["model"] == "claude-haiku-5-5"
    assert h["thinking"] == {"type": "adaptive", "display": "summarized"}
    assert h["betas"] == ["context-management-2025-06-27"]
    s = build_request([], MODELS["sonnet"])
    assert s["model"] == "claude-sonnet-5-5" and s["thinking"]["display"] == "updates"
    assert s["betas"] == build_request([])["betas"]
    assert {k: v for k, v in h.items() if k not in ("model", "thinking", "betas")} == \
           {k: v for k, v in build_request([]).items() if k not in ("model", "thinking", "betas")}


def test_cost_per_model():
    assert estimate_cost(u(input_tokens=1_000_000), MODELS["sonnet"]) == approx(2.00)
    assert estimate_cost(u(cache_read_input_tokens=1_000_000), MODELS["sonnet"]) == approx(0.10)
    assert estimate_cost(u(input_tokens=100_000), MODELS["haiku"]) == approx(0.01)
    assert estimate_cost(u(input_tokens=100_001), MODELS["haiku"]) == approx(100_001 * 0.50 / 1e6)
    assert estimate_cost(u(input_tokens=50_000, cache_read_input_tokens=60_000, output_tokens=1_000),
                         MODELS["haiku"]) == approx((50_000 * 0.50 + 60_000 * 0.05 + 1_000 * 2.50) / 1e6)


class Executor:
    def execute(self, name, inp):
        if name == "finish":
            return ToolOutcome(inp["summary"], finished=True)
        return ToolOutcome("<page_snapshot>\nURL: x\n</page_snapshot>")


def test_run_agent_uses_spec(tmp_path):
    seen = []

    def call_model(params):
        seen.append(params["model"])
        block = SimpleNamespace(type="tool_use", id="t1", name="finish", input={"summary": "done"})
        return SimpleNamespace(content=[block], stop_reason="tool_use",
                               usage=u(input_tokens=1_000_000))

    ledger = Ledger(tmp_path / "usage.json")
    r = run_agent("g", "http://127.0.0.1/", Executor(), FakeIO(), ledger,
                  call_model=call_model, model=MODELS["sonnet"], run_limit=10.0)
    assert seen == ["claude-sonnet-5-5"]
    assert r.cost_usd == approx(2.00) and ledger.total() == approx(2.00)
