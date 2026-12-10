import io
import json
import os
import struct
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.test_agent import FINISH, FakeModel, resp, tool
from webpage_agent import agent, native_host
from webpage_agent.native_messaging import read_message, write_message

T = 10  # seconds; every blocking wait in these tests has a timeout


class Ext:
    """The extension's side: pipes to the host plus a scripted page."""

    def __init__(self, stop_on=None):
        self.to_host_r, self.to_host_w = os.pipe()
        self.from_host_r, self.from_host_w = os.pipe()
        self.host_in = os.fdopen(self.to_host_r, "rb")
        self.host_out = os.fdopen(self.from_host_w, "wb")
        self.ext_out = os.fdopen(self.to_host_w, "wb")
        self.ext_in = os.fdopen(self.from_host_r, "rb")
        self.seen = []
        self.stop_on = stop_on
        self.thread = threading.Thread(target=self._loop, daemon=True)

    def send(self, message):
        write_message(self.ext_out, message)

    def start(self, goal="buy milk", url="https://shop.test/"):
        self.send({"type": "start", "goal": goal, "start_url": url})

    def _loop(self):
        while True:
            m = read_message(self.ext_in)
            if m is None:
                return
            self.seen.append(m)
            if m["type"] == self.stop_on:
                self.send({"type": "stop"})
            elif m["type"] == "snapshot":
                self.send({"id": m["id"], "ok": True, "url": "https://shop.test/",
                           "result": {"text": "[1] button Buy", "url": "https://shop.test/",
                                      "title": "Shop"}})

    def run_host(self, tmp_path, model, ledger_total=None):
        ledger = tmp_path / "usage.json"
        if ledger_total is not None:
            ledger.write_text(json.dumps({"total_usd": ledger_total}))
        self.thread.start()
        self.start()
        box = {}

        def target():
            box["code"] = native_host.run_host(self.host_in, self.host_out, call_model=model,
                                               ledger_path=ledger)
            self.host_out.close()  # lets the reader thread see EOF

        t = threading.Thread(target=target, daemon=True)
        t.start()
        t.join(T)
        assert not t.is_alive(), "host hung"
        self.thread.join(T)
        return box["code"], ledger

    def types(self):
        return [m["type"] for m in self.seen]

    def close(self):
        # The extension's end first: the host's reader then sees EOF before its own end closes.
        for f in (self.ext_out, self.host_in, self.ext_in, self.host_out):
            try:
                f.close()
            except OSError:
                pass


@pytest.fixture
def make_ext():
    made = []

    def make(**kwargs):
        made.append(Ext(**kwargs))
        return made[-1]

    yield make
    for ext in made:
        ext.close()


def test_full_run_finishes(tmp_path, make_ext):
    ext = make_ext()
    code, ledger = ext.run_host(tmp_path, FakeModel(FINISH))
    assert code == 0
    assert ext.types().count("status") == 1 and ext.types()[-1] == "finished"
    status = next(m for m in ext.seen if m["type"] == "status")
    assert status["cost_usd"] == pytest.approx(0.006) and status["limit_usd"] == 20.0
    final = ext.seen[-1]
    assert final["status"] == "finished" and final["summary"] == "done"
    assert final["cost_usd"] == pytest.approx(0.006) and final["total_usd"] == pytest.approx(0.006)
    assert json.loads(ledger.read_text())["total_usd"] == pytest.approx(0.006)


def test_refuses_when_total_reached(tmp_path, make_ext):
    model = FakeModel(FINISH)
    ext = make_ext()
    code, _ = ext.run_host(tmp_path, model, ledger_total=20.0)
    assert code == 0 and model.requests == []
    final = ext.seen[-1]
    assert final["status"] == "total_budget" and final["summary"].startswith("Spending limit reached")
    assert final["total_usd"] == 20.0 and final["cost_usd"] == 0.0


def test_unreadable_ledger_refuses(tmp_path, make_ext):
    model = FakeModel(FINISH)
    ext = make_ext()
    ledger = tmp_path / "usage.json"
    ledger.write_text("not json")
    ext.thread.start()
    ext.start()
    t = threading.Thread(target=lambda: (native_host.run_host(
        ext.host_in, ext.host_out, call_model=model, ledger_path=ledger), ext.host_out.close()),
        daemon=True)
    t.start()
    t.join(T)
    ext.thread.join(T)
    assert model.requests == [] and ext.seen[-1]["status"] == "total_budget"
    assert "usage.json" in ext.seen[-1]["summary"]


def test_stop_mid_run_aborts(tmp_path, make_ext):
    ext = make_ext(stop_on="ask")
    model = FakeModel(resp(tool("ask_user", {"question": "Which one?", "options": ["a", "b"]})))
    code, _ = ext.run_host(tmp_path, model)
    assert code == 0
    assert "ask" in ext.types() and ext.seen[-1]["status"] == "aborted"


def test_model_crash_reports_error_then_finished(tmp_path, make_ext):
    def boom(params):
        raise RuntimeError("kaboom")

    ext = make_ext()
    code, _ = ext.run_host(tmp_path, boom)
    assert code == 1
    assert ext.types()[-2:] == ["error", "finished"]
    assert "kaboom" in ext.seen[-2]["message"] and ext.seen[-1]["status"] == "error"


def test_no_start_returns_2(tmp_path):
    r, w = os.pipe()
    os.close(w)  # EOF at once
    out = io.BytesIO()
    with os.fdopen(r, "rb") as inp:
        assert native_host.run_host(inp, out, ledger_path=tmp_path / "u.json") == 2
    assert out.getvalue() == b""


def test_host_stdout_contains_only_frames(tmp_path, monkeypatch, capfd, make_ext):
    ext = make_ext()

    def noisy(params):
        print("noise")
        return FINISH

    monkeypatch.setattr(agent, "call_model_default", noisy)
    monkeypatch.setattr(native_host, "LEDGER_PATH", tmp_path / "usage.json")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=ext.host_in))
    monkeypatch.setattr(sys, "stdout", SimpleNamespace(buffer=ext.host_out, write=lambda s: None))
    real_stderr = sys.stderr
    monkeypatch.setattr(sys, "stderr", real_stderr)
    ext.thread.start()
    ext.start()
    box = {}

    def target():
        box["code"] = native_host.main()
        ext.host_out.close()

    t = threading.Thread(target=target, daemon=True)
    t.start()
    t.join(T)
    assert not t.is_alive()
    ext.thread.join(T)
    assert box["code"] == 0 and ext.seen[-1]["status"] == "finished"
    log = (tmp_path / "webpage-agent" / "host.log").read_text(encoding="utf-8")
    assert "step 1: read_page -> ok | page https://shop.test\n" in log  # the run log reaches host.log
    assert "step 2: finish -> finished | page https://shop.test\n" in log
    assert "noise" in capfd.readouterr().err
    assert (tmp_path / "webpage-agent" / "host.log").exists()
