from types import SimpleNamespace

import pytest

from webpage_agent.ledger import Ledger, LedgerError, estimate_cost


def u(**kw):
    return SimpleNamespace(**{"input_tokens": 0, "output_tokens": 0,
                              "cache_creation_input_tokens": 0,
                              "cache_read_input_tokens": 0, **kw})


def test_estimate_cost_prices():
    assert estimate_cost(u(input_tokens=1_000_000)) == pytest.approx(4.00)
    assert estimate_cost(u(output_tokens=100_000)) == pytest.approx(2.00)
    assert estimate_cost(u(cache_read_input_tokens=1_000_000)) == pytest.approx(0.20)
    assert estimate_cost(u(cache_creation_input_tokens=1_000_000)) == pytest.approx(5.00)
    assert estimate_cost(u(cache_read_input_tokens=None)) == 0.0


def test_estimate_cost_missing_attributes():
    assert estimate_cost(SimpleNamespace(input_tokens=1_000_000)) == pytest.approx(4.00)


def test_missing_ledger_is_zero(tmp_path):
    assert Ledger(tmp_path / "usage.json").total() == 0.0


def test_add_persists(tmp_path):
    p = tmp_path / "usage.json"
    Ledger(p).add(0.5)
    assert Ledger(p).add(0.5) == pytest.approx(1.0)
    assert Ledger(p).total() == pytest.approx(1.0)
    assert [f.name for f in tmp_path.iterdir()] == ["usage.json"]


@pytest.mark.parametrize("content", ["not json", "{}", '{"total_usd": -1}',
                                     '{"total_usd": "x"}', '{"total_usd": true}',
                                     '{"total_usd": NaN}', '{"total_usd": Infinity}'])
def test_bad_ledger_raises(tmp_path, content):
    p = tmp_path / "usage.json"
    p.write_text(content)
    with pytest.raises(LedgerError, match="usage.json"):
        Ledger(p).total()
    with pytest.raises(LedgerError, match="usage.json"):
        Ledger(p).add(0.1)


@pytest.mark.parametrize("amount", [float("nan"), float("inf"), -1])
def test_add_rejects_invalid_amount(tmp_path, amount):
    p = tmp_path / "usage.json"
    ledger = Ledger(p)
    ledger.add(0.5)
    before = p.read_text()
    with pytest.raises(LedgerError):
        ledger.add(amount)
    assert p.read_text() == before
    assert Ledger(p).total() == pytest.approx(0.5)
