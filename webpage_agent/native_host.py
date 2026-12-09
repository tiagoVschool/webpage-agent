"""Native messaging host: Chrome runs `python -m webpage_agent.native_host`."""
import logging
import os
import sys
import tempfile
from pathlib import Path
from typing import BinaryIO

from . import agent
from .config import LEDGER_PATH, TOTAL_LIMIT_USD
from .extension_bridge import ExtensionBrowser, PanelIO
from .ledger import Ledger, LedgerError
from .native_messaging import Channel, ChannelClosed
from .tools import ToolExecutor

log = logging.getLogger("webpage_agent.host")
START_TIMEOUT = 60.0


def _budget_message(total: float) -> str:
    return (f"Spending limit reached: about ${total:.2f} used of the ${TOTAL_LIMIT_USD:.2f} app limit. "
            "Raise TOTAL_LIMIT_USD in webpage_agent/config.py only if you've added credits on purpose.")


def run_host(inp: BinaryIO, out: BinaryIO, *, call_model=None,
             ledger_path: Path = LEDGER_PATH) -> int:
    channel = Channel(inp, out)
    channel.start()
    try:
        while True:
            start = channel.next_unsolicited(START_TIMEOUT)
            if start.get("type") == "start":
                break
    except (TimeoutError, ChannelClosed):
        return 2
    run_cost, total = 0.0, 0.0
    try:
        goal, start_url = str(start["goal"]), str(start["start_url"])
        ledger = Ledger(ledger_path)
        try:
            total = ledger.total()
            refusal = _budget_message(total) if total >= TOTAL_LIMIT_USD else None
        except LedgerError as e:
            refusal = str(e)
        if refusal:
            channel.send_final("finished", status="total_budget", summary=refusal,
                               cost_usd=0.0, total_usd=total)
            return 0

        def on_cost(run, tot):
            nonlocal run_cost, total
            run_cost, total = run, tot
            channel.send("status", cost_usd=run, total_usd=tot, limit_usd=TOTAL_LIMIT_USD)

        io = PanelIO(channel)
        executor = ToolExecutor(ExtensionBrowser(channel, start_url), io, start_url, goal)
        result = agent.run_agent(goal, start_url, executor, io, ledger,
                                 call_model=call_model or agent.call_model_default,
                                 on_cost=on_cost)
        channel.send_final("finished", status=result.status, summary=result.summary,
                           cost_usd=result.cost_usd, total_usd=total)
        return 0
    except Exception as e:
        log.exception("host run failed")
        channel.send_final("error", message=str(e))
        channel.send_final("finished", status="error", summary=f"Error: {e}",
                           cost_usd=run_cost, total_usd=total)
        return 1


def main() -> int:
    stdin, stdout = sys.stdin.buffer, sys.stdout.buffer
    sys.stdout = sys.stderr  # stdout carries only native-messaging frames
    log_dir = Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()) / "webpage-agent"
    handler = None
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(log_dir / "host.log", encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        logging.getLogger().addHandler(handler)
        logging.getLogger().setLevel(logging.INFO)
    except OSError:
        pass
    try:
        return run_host(stdin, stdout, ledger_path=LEDGER_PATH)
    finally:
        if handler:
            logging.getLogger().removeHandler(handler)
            handler.close()


if __name__ == "__main__":
    raise SystemExit(main())
