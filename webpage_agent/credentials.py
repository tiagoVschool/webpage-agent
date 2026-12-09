"""The API key, kept in the operating system's password store (Windows Credential Manager).

Not an environment variable on purpose: Claude Code reads ANTHROPIC_API_KEY, so a user-wide
variable would bill Claude Code to the API account. An ANTHROPIC_API_KEY set in the current
shell still wins, for one-off use.
"""
import os

import keyring
from keyring.errors import PasswordDeleteError

SERVICE = "webpage-agent"
USERNAME = "anthropic-api-key"


def load_api_key() -> str | None:
    return keyring.get_password(SERVICE, USERNAME) or None


def save_api_key(key: str) -> None:
    keyring.set_password(SERVICE, USERNAME, key)


def delete_api_key() -> bool:
    try:
        keyring.delete_password(SERVICE, USERNAME)
    except PasswordDeleteError:
        return False
    return True


def client_kwargs() -> dict:
    """Arguments for anthropic.Anthropic(): the saved key, unless the shell provides one."""
    if os.environ.get("ANTHROPIC_API_KEY"):
        return {}
    key = load_api_key()
    return {"api_key": key} if key else {}
