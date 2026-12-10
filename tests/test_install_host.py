import json
from pathlib import Path

import pytest

from webpage_agent import config, install_host

EXT_ID = "abcdefghijklmnopabcdefghijklmnop"


class FakeRegistry:
    def __init__(self):
        self.values = {}

    def set(self, name, path):
        self.values[name] = str(path)

    def delete(self, name):
        self.values.pop(name, None)


def do_install(tmp_path, reg, ext_id=EXT_ID, python_exe=Path("C:/Py/python.exe")):
    return install_host.install(tmp_path, ext_id, set_registry=reg.set, python_exe=python_exe)


def test_manifest_fields_exact(tmp_path):
    reg = FakeRegistry()
    manifest_path = do_install(tmp_path, reg)
    assert manifest_path == tmp_path / "native_host" / "com.webpage_agent.host.json"
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert set(data) == {"name", "description", "path", "type", "allowed_origins"}
    assert data["name"] == "com.webpage_agent.host"
    assert data["type"] == "stdio"
    assert data["allowed_origins"] == [f"chrome-extension://{EXT_ID}/"]
    assert data["path"] == str(tmp_path / "native_host" / "run_host.bat")
    assert Path(data["path"]).is_absolute()


def test_bat_runs_host_from_project_root(tmp_path):
    do_install(tmp_path, FakeRegistry(), python_exe=Path("C:/Py Dir/python.exe"))
    lines = (tmp_path / "native_host" / "run_host.bat").read_text(encoding="utf-8").splitlines()
    assert lines[0] == "@echo off"
    assert f'cd /d "{tmp_path}"' in lines
    assert '"C:\\Py Dir\\python.exe" -m webpage_agent.native_host %*' in lines[-1] or \
        '"C:/Py Dir/python.exe" -m webpage_agent.native_host %*' in lines[-1]


def test_registry_value_is_manifest_path(tmp_path):
    reg = FakeRegistry()
    manifest_path = do_install(tmp_path, reg)
    assert reg.values == {config.NATIVE_HOST_NAME: str(manifest_path)}


def test_uninstall_removes_files_and_key(tmp_path):
    reg = FakeRegistry()
    do_install(tmp_path, reg)
    install_host.uninstall(tmp_path, delete_registry=reg.delete)
    assert reg.values == {}
    assert not (tmp_path / "native_host" / "com.webpage_agent.host.json").exists()
    assert not (tmp_path / "native_host" / "run_host.bat").exists()


def test_uninstall_when_nothing_installed_is_fine(tmp_path):
    reg = FakeRegistry()
    install_host.uninstall(tmp_path, delete_registry=reg.delete)


@pytest.mark.parametrize("bad", ["", "a" * 31, "a" * 33, "q" * 32, "A" * 32, "a" * 31 + "1"])
def test_invalid_extension_id_rejected(tmp_path, bad):
    reg = FakeRegistry()
    with pytest.raises(ValueError):
        do_install(tmp_path, reg, ext_id=bad)
    assert reg.values == {}
    assert not (tmp_path / "native_host").exists()


def test_main_invalid_id_exits_2(tmp_path, capsys):
    assert install_host.main(["--extension-id", "nope"], project_root=tmp_path) == 2


def test_main_install_and_uninstall(tmp_path, capsys):
    reg = FakeRegistry()
    code = install_host.main(
        ["--extension-id", EXT_ID], project_root=tmp_path,
        set_registry=reg.set, delete_registry=reg.delete,
    )
    assert code == 0
    assert config.NATIVE_HOST_NAME in capsys.readouterr().out
    assert reg.values
    code = install_host.main(
        ["--uninstall"], project_root=tmp_path,
        set_registry=reg.set, delete_registry=reg.delete,
    )
    assert code == 0
    assert reg.values == {}
    assert "ninstall" in capsys.readouterr().out


def test_main_defaults_to_config_extension_id(tmp_path):
    reg = FakeRegistry()
    install_host.main([], project_root=tmp_path, set_registry=reg.set, delete_registry=reg.delete)
    manifest = tmp_path / "native_host" / "com.webpage_agent.host.json"
    origins = json.loads(manifest.read_text(encoding="utf-8"))["allowed_origins"]
    assert origins == [f"chrome-extension://{config.EXTENSION_ID}/"]
