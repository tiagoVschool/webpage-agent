import sys

import pytest

from webpage_agent import __main__ as cli
from webpage_agent.agent import RunResult


class FakeBrowser:
    instances = []

    def __init__(self, *a, **k):
        self.closed = False
        self.started = None
        self.url = ""
        FakeBrowser.instances.append(self)

    def start(self, url):
        self.started = self.url = url

    def close(self):
        self.closed = True

    def snapshot(self):
        return ""


@pytest.fixture
def fake_browser(monkeypatch):
    FakeBrowser.instances = []
    monkeypatch.setattr(cli, "Browser", FakeBrowser)
    return FakeBrowser


def ledger_at(tmp_path, monkeypatch, text=None):
    p = tmp_path / "usage.json"
    if text is not None:
        p.write_text(text)
    monkeypatch.setattr(cli, "LEDGER_PATH", p)
    return p


def test_refuses_when_limit_reached(tmp_path, monkeypatch, capsys):
    ledger_at(tmp_path, monkeypatch, '{"total_usd": 20.0}')
    monkeypatch.setattr(cli, "Browser", lambda *a, **k: pytest.fail("browser must not open"))
    assert cli.main(["http://127.0.0.1:8000", "buy milk"]) == 2
    assert "Spending limit reached" in capsys.readouterr().out


def test_bad_ledger_refuses(tmp_path, monkeypatch, capsys):
    ledger_at(tmp_path, monkeypatch, "not json")
    monkeypatch.setattr(cli, "Browser", lambda *a, **k: pytest.fail("browser must not open"))
    assert cli.main(["http://127.0.0.1:8000", "buy milk"]) == 2
    assert "usage.json" in capsys.readouterr().out


def test_runs_and_reports_cost(tmp_path, monkeypatch, capsys, fake_browser):
    ledger_at(tmp_path, monkeypatch)
    monkeypatch.setattr(cli, "run_agent", lambda *a, **k: RunResult("finished", "Ordered.", 0.42, 7))
    assert cli.main(["http://127.0.0.1:8000", "buy milk", "--headless"]) == 0
    out = capsys.readouterr().out
    assert "Ordered." in out and "This run cost about $0.42" in out
    assert "Total so far" in out
    assert fake_browser.instances[0].closed
    assert sys.stdout.errors == "replace"  # unprintable page text can't crash the run


def test_unfinished_run_returns_1(tmp_path, monkeypatch, capsys, fake_browser):
    ledger_at(tmp_path, monkeypatch)
    monkeypatch.setattr(cli, "run_agent", lambda *a, **k: RunResult("step_limit", "Stopped.", 0.1, 40))
    assert cli.main(["http://127.0.0.1:8000", "buy milk", "--headless"]) == 1
    assert "Total so far" in capsys.readouterr().out


def test_ctrl_c_exits_cleanly(tmp_path, monkeypatch, capsys, fake_browser):
    ledger_at(tmp_path, monkeypatch)

    def boom(*a, **k):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "run_agent", boom)
    assert cli.main(["http://127.0.0.1:8000", "buy milk", "--headless"]) == 130
    assert fake_browser.instances[0].closed
    assert "Total so far" in capsys.readouterr().out


def test_browser_start_failure(tmp_path, monkeypatch, capsys, fake_browser):
    ledger_at(tmp_path, monkeypatch)

    def refused(self, url):
        raise RuntimeError(f"Page.goto: net::ERR_CONNECTION_REFUSED at {url}/\nCall log:\n  - navigating")

    monkeypatch.setattr(FakeBrowser, "start", refused)
    monkeypatch.setattr(cli, "run_agent", lambda *a, **k: pytest.fail("must not run"))
    assert cli.main(["http://127.0.0.1:8000", "buy milk", "--headless"]) == 2
    out = capsys.readouterr().out
    assert out.strip() == ("Could not open http://127.0.0.1:8000: Page.goto: net::ERR_CONNECTION_REFUSED "
                           "at http://127.0.0.1:8000/. Is the demo server running? Start it with: "
                           "python -m webpage_agent.demo_server")
    assert fake_browser.instances[0].closed


def test_browser_launch_failure_points_to_browser_not_server(tmp_path, monkeypatch, capsys, fake_browser):
    ledger_at(tmp_path, monkeypatch)

    def no_browser(self, url):
        raise RuntimeError("BrowserType.launch: Executable doesn't exist at C:\\x\\chrome.exe\nCall log:")

    monkeypatch.setattr(FakeBrowser, "start", no_browser)
    monkeypatch.setattr(cli, "run_agent", lambda *a, **k: pytest.fail("must not run"))
    assert cli.main(["http://127.0.0.1:8000", "buy milk", "--headless"]) == 2
    out = capsys.readouterr().out
    assert "Could not start a browser" in out and "Microsoft Edge or Google Chrome" in out
    assert "demo server" not in out
    assert fake_browser.instances[0].closed


def test_unexpected_error_prints_totals(tmp_path, monkeypatch, capsys, fake_browser):
    ledger_at(tmp_path, monkeypatch, '{"total_usd": 1.25}')

    def boom(*a, **k):
        raise RuntimeError("kaboom")

    def close_fails(self):
        self.closed = True
        raise RuntimeError("browser already gone")

    monkeypatch.setattr(cli, "run_agent", boom)
    monkeypatch.setattr(FakeBrowser, "close", close_fails)
    assert cli.main(["http://127.0.0.1:8000", "buy milk", "--headless"]) == 1
    out = capsys.readouterr().out
    assert "Error: kaboom" in out and "Total so far: $1.25 of the $20.00 app limit." in out
    assert fake_browser.instances[0].closed


def test_goal_prompt_eof_exits_cleanly(tmp_path, monkeypatch, fake_browser):
    ledger_at(tmp_path, monkeypatch)

    def eof(prompt=""):
        raise EOFError

    monkeypatch.setattr("builtins.input", eof)
    assert cli.main(["http://127.0.0.1:8000"]) == 130
    assert not fake_browser.instances
