import keyring
import pytest
from keyring.backend import KeyringBackend

from webpage_agent import agent, credentials
from webpage_agent import key as key_cli

SECRET = "sk-ant-test-0123456789abcdef"


class MemoryKeyring(KeyringBackend):
    priority = 1

    def __init__(self):
        super().__init__()
        self.store = {}

    def get_password(self, service, username):
        return self.store.get((service, username))

    def set_password(self, service, username, password):
        self.store[(service, username)] = password

    def delete_password(self, service, username):
        if (service, username) not in self.store:
            raise keyring.errors.PasswordDeleteError("not found")
        del self.store[(service, username)]


@pytest.fixture(autouse=True)
def memory_keyring(monkeypatch):
    """Never touch the real Windows Credential Manager in tests."""
    previous = keyring.get_keyring()
    backend = MemoryKeyring()
    keyring.set_keyring(backend)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    yield backend
    keyring.set_keyring(previous)


def test_save_load_delete_roundtrip(memory_keyring):
    assert credentials.load_api_key() is None
    credentials.save_api_key(SECRET)
    assert credentials.load_api_key() == SECRET
    assert memory_keyring.store == {(credentials.SERVICE, credentials.USERNAME): SECRET}
    assert credentials.delete_api_key() is True
    assert credentials.load_api_key() is None
    assert credentials.delete_api_key() is False


def test_client_kwargs_prefers_environment_variable(monkeypatch):
    credentials.save_api_key(SECRET)
    assert credentials.client_kwargs() == {"api_key": SECRET}
    monkeypatch.setenv("ANTHROPIC_API_KEY", "from-env")
    assert credentials.client_kwargs() == {}  # the SDK reads the env var itself


def test_client_kwargs_empty_when_nothing_saved():
    assert credentials.client_kwargs() == {}


def test_agent_client_uses_saved_key(monkeypatch):
    credentials.save_api_key(SECRET)
    seen = {}

    class FakeClient:
        def __init__(self, **kwargs):
            seen.update(kwargs)

    monkeypatch.setattr(agent.anthropic, "Anthropic", FakeClient)
    monkeypatch.setattr(agent, "_client", None)
    assert isinstance(agent._get_client(), FakeClient)
    assert seen == {"api_key": SECRET}


def test_key_set_saves_hidden_input_and_never_prints_it(monkeypatch, capsys):
    prompts = []
    monkeypatch.setattr(key_cli.getpass, "getpass", lambda prompt="": prompts.append(prompt) or f"  {SECRET}  ")
    assert key_cli.main(["set"]) == 0
    assert credentials.load_api_key() == SECRET
    out = capsys.readouterr().out
    assert SECRET not in out and "Saved" in out
    assert prompts and SECRET not in prompts[0]


def test_key_set_rejects_text_that_is_not_an_api_key(monkeypatch, capsys):
    monkeypatch.setattr(key_cli.getpass, "getpass", lambda prompt="": "hello")
    assert key_cli.main(["set"]) == 2
    assert credentials.load_api_key() is None
    assert "doesn't look like an Anthropic API key" in capsys.readouterr().out


def test_key_status_and_delete(capsys):
    assert key_cli.main(["status"]) == 1
    assert "No API key saved" in capsys.readouterr().out
    credentials.save_api_key(SECRET)
    assert key_cli.main(["status"]) == 0
    out = capsys.readouterr().out
    assert "saved" in out and SECRET not in out and SECRET[-4:] in out
    assert key_cli.main(["delete"]) == 0
    assert credentials.load_api_key() is None


def test_key_set_ctrl_c_saves_nothing(monkeypatch, capsys):
    def interrupted(prompt=""):
        raise KeyboardInterrupt

    monkeypatch.setattr(key_cli.getpass, "getpass", interrupted)
    assert key_cli.main(["set"]) == 130
    assert credentials.load_api_key() is None
