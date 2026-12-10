import io
import json
import os
import struct
import threading
import time

import pytest

from webpage_agent.native_messaging import (
    MAX_MESSAGE_BYTES,
    Channel,
    read_message,
    write_message,
)
from webpage_agent.terminal import UserAbort


def test_round_trip():
    buf = io.BytesIO()
    msg = {"type": "x", "n": 1, "s": "héllo"}
    write_message(buf, msg)
    raw = buf.getvalue()
    body = json.dumps(msg, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    assert raw[:4] == struct.pack("<I", len(body))
    buf.seek(0)
    assert read_message(buf) == msg


def test_read_returns_none_on_eof():
    assert read_message(io.BytesIO(b"")) is None


def test_read_rejects_truncated_frame():
    with pytest.raises(ValueError):
        read_message(io.BytesIO(struct.pack("<I", 10) + b"{}"))
    with pytest.raises(ValueError):
        read_message(io.BytesIO(b"\x01\x00"))


def test_read_rejects_bad_json():
    with pytest.raises(ValueError):
        read_message(io.BytesIO(struct.pack("<I", 3) + b"{x}"))


def test_write_message_rejects_oversized():
    buf = io.BytesIO()
    with pytest.raises(ValueError):
        write_message(buf, {"data": "a" * 1_100_000})
    assert buf.getvalue() == b""
    assert MAX_MESSAGE_BYTES == 1024 * 1024


class Rig:
    """Channel wired to two OS pipes; the test plays the extension."""

    def __init__(self):
        r1, w1 = os.pipe()  # extension -> host
        r2, w2 = os.pipe()  # host -> extension
        self.ext_out = os.fdopen(w1, "wb", buffering=0)
        self.host_in = os.fdopen(r1, "rb", buffering=0)
        self.host_out = os.fdopen(w2, "wb", buffering=0)
        self.ext_in = os.fdopen(r2, "rb", buffering=0)
        self.channel = Channel(self.host_in, self.host_out)
        self.channel.start()

    def close(self):
        for f in (self.ext_out, self.ext_in, self.host_out, self.host_in):
            try:
                f.close()
            except OSError:
                pass


@pytest.fixture
def rig():
    r = Rig()
    yield r
    r.close()


def run_request(channel, result, **kw):
    def go():
        try:
            result["value"] = channel.request("command", **kw)
        except BaseException as e:  # noqa: BLE001
            result["error"] = e

    t = threading.Thread(target=go, daemon=True)
    t.start()
    return t


def test_request_matches_reply_by_id(rig):
    def extension():
        msg = read_message(rig.ext_in)
        assert msg["type"] == "command"
        write_message(rig.ext_out, {"type": "reply", "id": msg["id"], "ok": True, "result": "x"})

    threading.Thread(target=extension, daemon=True).start()
    reply = rig.channel.request("command", timeout=2, name="go")
    assert reply["ok"] is True and reply["result"] == "x"


def test_unsolicited_start_is_queued(rig):
    write_message(rig.ext_out, {"type": "start", "goal": "g"})
    msg = rig.channel.next_unsolicited(timeout=2)
    assert msg == {"type": "start", "goal": "g"}


def test_next_unsolicited_times_out(rig):
    with pytest.raises(TimeoutError):
        rig.channel.next_unsolicited(timeout=0.1)


def test_request_raises_user_abort_when_channel_closes(rig):
    result = {}
    t = run_request(rig.channel, result, timeout=None)
    read_message(rig.ext_in)
    rig.ext_out.close()
    t.join(2)
    assert not t.is_alive()
    assert isinstance(result["error"], UserAbort)
    assert rig.channel.stopped and rig.channel.closed
    with pytest.raises(UserAbort):
        rig.channel.request("command", timeout=1)
    with pytest.raises(UserAbort):
        rig.channel.send("log")


def test_stop_message_aborts_pending_request(rig):
    result = {}
    t = run_request(rig.channel, result, timeout=None)
    read_message(rig.ext_in)
    write_message(rig.ext_out, {"type": "stop"})
    t.join(2)
    assert not t.is_alive()
    assert isinstance(result["error"], UserAbort)
    assert rig.channel.stopped
    assert rig.channel.next_unsolicited(timeout=1) == {"type": "stop"}
    with pytest.raises(UserAbort):
        rig.channel.send("log")


def test_request_timeout(rig):
    start = time.monotonic()
    with pytest.raises(TimeoutError):
        rig.channel.request("command", timeout=0.2)
    assert time.monotonic() - start < 2


def test_late_reply_for_unknown_id_is_unsolicited(rig):
    write_message(rig.ext_out, {"type": "reply", "id": 99, "ok": True})
    assert rig.channel.next_unsolicited(timeout=2)["id"] == 99


def test_ids_increment(rig):
    def extension():
        for _ in range(2):
            msg = read_message(rig.ext_in)
            write_message(rig.ext_out, {"type": "reply", "id": msg["id"], "ok": True, "got": msg["id"]})

    threading.Thread(target=extension, daemon=True).start()
    assert rig.channel.request("a", timeout=2)["got"] == 1
    assert rig.channel.request("b", timeout=2)["got"] == 2


def test_send_writes_frame(rig):
    rig.channel.send("log", text="hi")
    assert read_message(rig.ext_in) == {"type": "log", "text": "hi"}


def test_unhashable_id_does_not_kill_reader(rig):
    def extension():
        msg = read_message(rig.ext_in)
        write_message(rig.ext_out, {"type": "reply", "id": [1]})
        write_message(rig.ext_out, {"type": "reply", "id": msg["id"], "ok": True})

    threading.Thread(target=extension, daemon=True).start()
    assert rig.channel.request("command", timeout=2)["ok"] is True
    assert rig.channel.next_unsolicited(timeout=2)["id"] == [1]


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_reader_crash_wakes_pending_requests(monkeypatch):
    def boom(self, message):
        raise RuntimeError("boom")

    monkeypatch.setattr(Channel, "_dispatch", boom)
    r = Rig()
    try:
        result = {}
        t = run_request(r.channel, result, timeout=None)
        read_message(r.ext_in)
        write_message(r.ext_out, {"type": "reply", "id": 1})
        t.join(2)
        assert not t.is_alive()
        assert isinstance(result["error"], UserAbort)
        assert r.channel.closed
        r.channel._thread.join(2)
        assert not r.channel._thread.is_alive()
    finally:
        r.close()
