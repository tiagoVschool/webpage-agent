"""Chrome native messaging framing and a blocking request channel."""

import json
import queue
import struct
import threading
from typing import BinaryIO

from .terminal import UserAbort

MAX_MESSAGE_BYTES = 1024 * 1024

_ABORT = object()  # wakes a pending request: stop message or EOF
_EOF = object()  # tells next_unsolicited the stream has ended


class ChannelClosed(Exception):
    """The channel ended and no more unsolicited messages will arrive."""


def _read_exact(stream: BinaryIO, n: int) -> bytes:
    data = b""
    while len(data) < n:
        chunk = stream.read(n - len(data))
        if not chunk:
            break
        data += chunk
    return data


def read_message(stream: BinaryIO) -> dict | None:
    header = _read_exact(stream, 4)
    if not header:
        return None
    if len(header) < 4:
        raise ValueError("truncated frame header")
    (length,) = struct.unpack("<I", header)
    body = _read_exact(stream, length)
    if len(body) < length:
        raise ValueError("truncated frame body")
    try:
        message = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ValueError(f"bad JSON in frame: {e}") from e
    if not isinstance(message, dict):
        raise ValueError("frame is not a JSON object")
    return message


def write_message(stream: BinaryIO, message: dict) -> None:
    body = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(body) > MAX_MESSAGE_BYTES:
        raise ValueError(f"message of {len(body)} bytes exceeds {MAX_MESSAGE_BYTES}")
    stream.write(struct.pack("<I", len(body)) + body)
    stream.flush()


class Channel:
    def __init__(self, inp: BinaryIO, out: BinaryIO):
        self._inp = inp
        self._out = out
        self._write_lock = threading.Lock()
        self._lock = threading.Lock()  # guards _pending, _next_id, flags
        self._pending: dict[int, queue.Queue] = {}
        self._next_id = 1
        self._unsolicited: queue.Queue = queue.Queue()
        self._stopped = False
        self._closed = False
        self._thread = threading.Thread(target=self._read_loop, daemon=True)

    def start(self) -> None:
        self._thread.start()

    @property
    def stopped(self) -> bool:
        return self._stopped

    @property
    def closed(self) -> bool:
        return self._closed

    def _read_loop(self) -> None:
        try:
            while True:
                message = read_message(self._inp)
                if message is None:
                    break
                self._dispatch(message)
        except (ValueError, OSError):
            pass  # a broken stream is treated like EOF
        finally:
            with self._lock:
                self._closed = True
            self._halt()
            self._unsolicited.put(_EOF)

    def _dispatch(self, message: dict) -> None:
        is_stop = message.get("type") == "stop"
        with self._lock:
            rid = message.get("id")
            routable = isinstance(rid, int) and not isinstance(rid, bool)
            target = None if is_stop or not routable else self._pending.get(rid)
        if target is not None:
            target.put(message)
            return
        if is_stop:
            self._halt()
        self._unsolicited.put(message)

    def _halt(self) -> None:
        with self._lock:
            self._stopped = True
            waiting = list(self._pending.values())
        for q in waiting:
            q.put(_ABORT)

    def send(self, type: str, **fields) -> None:
        if self._stopped or self._closed:
            raise UserAbort()
        try:
            with self._write_lock:
                write_message(self._out, {"type": type, **fields})
        except OSError as e:
            raise UserAbort() from e

    def send_final(self, type: str, **fields) -> None:
        """Like send, but still delivers after a stop message (the run's last report)."""
        try:
            with self._write_lock:
                write_message(self._out, {"type": type, **fields})
        except OSError:
            pass  # the extension is gone; nobody to tell

    def request(self, type: str, timeout: float | None = None, **fields) -> dict:
        q: queue.Queue = queue.Queue()
        with self._lock:
            if self._stopped or self._closed:
                raise UserAbort()
            rid = self._next_id
            self._next_id += 1
            self._pending[rid] = q
        try:
            self.send(type, id=rid, **fields)
            try:
                reply = q.get(timeout=timeout)
            except queue.Empty:
                raise TimeoutError(f"no reply to {type!r} within {timeout}s") from None
            if reply is _ABORT:
                raise UserAbort()
            return reply
        finally:
            with self._lock:
                self._pending.pop(rid, None)

    def next_unsolicited(self, timeout: float | None) -> dict:
        try:
            item = self._unsolicited.get(timeout=timeout)
        except queue.Empty:
            raise TimeoutError("no message") from None
        if item is _EOF:
            self._unsolicited.put(_EOF)  # keep later callers from blocking
            raise ChannelClosed()
        return item
