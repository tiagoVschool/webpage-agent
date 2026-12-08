"""Command-line entry point: python -m webpage_agent <start_url> ["goal"] [--headless]."""
import argparse
import sys

from .agent import run_agent
from .browser import Browser
from .config import LEDGER_PATH, TOTAL_LIMIT_USD
from .ledger import Ledger, LedgerError
from .terminal import TerminalIO
from .tools import ToolExecutor


def _totals_line(ledger: Ledger, run_cost: float | None = None) -> str:
    try:
        total = f"${ledger.total():.2f}"
    except LedgerError:
        total = "unknown"
    prefix = f"This run cost about ${run_cost:.2f}. " if run_cost is not None else ""
    return f"{prefix}Total so far: {total} of the ${TOTAL_LIMIT_USD:.2f} app limit."


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):  # page text may not fit the console's code page
        sys.stdout.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(prog="python -m webpage_agent")
    parser.add_argument("start_url")
    parser.add_argument("goal", nargs="?")
    parser.add_argument("--headless", action="store_true")
    args = parser.parse_args(argv)

    ledger = Ledger(LEDGER_PATH)
    try:
        total = ledger.total()
    except LedgerError as e:
        print(e)
        return 2
    if total >= TOTAL_LIMIT_USD:
        print(f"Spending limit reached: about ${total:.2f} used of the ${TOTAL_LIMIT_USD:.2f} app limit. "
              "Raise TOTAL_LIMIT_USD in webpage_agent/config.py only if you've added credits on purpose.")
        return 2

    goal = args.goal
    if not goal:
        try:
            goal = input("What should I do on this site? ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 130
        if not goal:
            print("No goal given.")
            return 2

    io = TerminalIO()
    browser = Browser(headless=args.headless)
    try:
        try:
            browser.start(args.start_url)
        except Exception as e:
            reason = (str(e).strip().splitlines() or [type(e).__name__])[0]
            if "BrowserType.launch" in reason:
                print(f"Could not start a browser: {reason}. Install Microsoft Edge or Google Chrome, "
                      "or run: python -m playwright install chromium")
            elif "ERR_CONNECTION_REFUSED" in reason:
                print(f"Could not open {args.start_url}: {reason}. Is the demo server running? "
                      "Start it with: python -m webpage_agent.demo_server")
            else:
                print(f"Could not open {args.start_url}: {reason}")
            return 2
        executor = ToolExecutor(browser, io, args.start_url, goal)
        result = run_agent(goal, args.start_url, executor, io, ledger)
        print(result.summary)
        print(f"Status: {result.status}")
        print(_totals_line(ledger, result.cost_usd))
        if not args.headless:
            try:
                input("Press Enter to close the browser.")
            except (EOFError, KeyboardInterrupt):
                pass
    except KeyboardInterrupt:
        print("\nInterrupted.")
        print(_totals_line(ledger))
        return 130
    except Exception as e:
        print(f"Error: {e}")
        print(_totals_line(ledger))
        return 1
    finally:
        try:
            browser.close()
        except Exception:
            pass
    return 0 if result.status == "finished" else 1


if __name__ == "__main__":
    raise SystemExit(main())
