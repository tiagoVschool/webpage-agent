"""Save, check or delete the API key: python -m webpage_agent.key set|status|delete

The key is typed at a hidden prompt and never printed.
"""
import argparse
import getpass

from webpage_agent import credentials


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m webpage_agent.key")
    parser.add_argument("action", choices=["set", "status", "delete"])
    args = parser.parse_args(argv)

    if args.action == "set":
        try:
            key = getpass.getpass("Paste your Anthropic API key (hidden): ").strip()
        except (KeyboardInterrupt, EOFError):
            print("\nCancelled. Nothing was saved.")
            return 130
        if not key.startswith("sk-ant-"):
            print("That doesn't look like an Anthropic API key (they start with sk-ant-). Nothing was saved.")
            return 2
        credentials.save_api_key(key)
        print("Saved to Windows Credential Manager. Runs will use it automatically.")
        return 0

    if args.action == "status":
        key = credentials.load_api_key()
        if not key:
            print("No API key saved. Save one with: python -m webpage_agent.key set")
            return 1
        print(f"An API key is saved (ends in ...{key[-4:]}).")
        return 0

    if credentials.delete_api_key():
        print("Deleted the saved API key.")
    else:
        print("No API key was saved.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
