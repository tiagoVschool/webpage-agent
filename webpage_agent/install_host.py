"""Register (or remove) the native messaging host with Chrome. HKCU only, no admin rights.

Usage: python -m webpage_agent.install_host [--uninstall] [--extension-id ID]
"""
import argparse
import json
import re
import sys
from pathlib import Path

from webpage_agent import config

_EXTENSION_ID_RE = re.compile(r"^[a-p]{32}$")
_REGISTRY_SUBKEY = rf"Software\Google\Chrome\NativeMessagingHosts\{config.NATIVE_HOST_NAME}"
REGISTRY_KEY = rf"HKEY_CURRENT_USER\{_REGISTRY_SUBKEY}"


def _winreg_set(name: str, manifest_path: Path) -> None:
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Google\Chrome\NativeMessagingHosts\{name}") as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, str(manifest_path))


def _winreg_delete(name: str) -> None:
    import winreg
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, rf"Software\Google\Chrome\NativeMessagingHosts\{name}")
    except FileNotFoundError:
        pass


def default_python(project_root: Path) -> Path:
    venv_python = project_root / ".venv" / "Scripts" / "python.exe"
    return venv_python if venv_python.exists() else Path(sys.executable)


def install(project_root: Path, extension_id: str, set_registry=_winreg_set,
            python_exe: Path | None = None) -> Path:
    if not _EXTENSION_ID_RE.fullmatch(extension_id):
        raise ValueError(f"invalid extension id {extension_id!r}: expected 32 letters a-p")
    python_exe = Path(python_exe) if python_exe else default_python(project_root)
    host_dir = project_root / "native_host"
    host_dir.mkdir(exist_ok=True)
    bat = host_dir / "run_host.bat"
    bat.write_text(
        f'@echo off\r\ncd /d "{project_root}"\r\n"{python_exe}" -m webpage_agent.native_host %*\r\n',
        encoding="utf-8", newline="",
    )
    manifest = {
        "name": config.NATIVE_HOST_NAME,
        "description": "Webpage Agent native messaging host",
        "path": str(bat),
        "type": "stdio",
        "allowed_origins": [f"chrome-extension://{extension_id}/"],
    }
    manifest_path = host_dir / f"{config.NATIVE_HOST_NAME}.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    set_registry(config.NATIVE_HOST_NAME, manifest_path)
    return manifest_path


def uninstall(project_root: Path, delete_registry=_winreg_delete) -> None:
    delete_registry(config.NATIVE_HOST_NAME)
    host_dir = project_root / "native_host"
    for name in (f"{config.NATIVE_HOST_NAME}.json", "run_host.bat"):
        (host_dir / name).unlink(missing_ok=True)
    try:
        host_dir.rmdir()
    except OSError:
        pass


def main(argv=None, project_root: Path = config.PROJECT_ROOT,
         set_registry=_winreg_set, delete_registry=_winreg_delete) -> int:
    parser = argparse.ArgumentParser(prog="install_host")
    parser.add_argument("--uninstall", action="store_true")
    parser.add_argument("--extension-id", default=config.EXTENSION_ID)
    args = parser.parse_args(argv)
    if args.uninstall:
        uninstall(project_root, delete_registry)
        print(f"Uninstalled: removed {project_root / 'native_host'} files and {REGISTRY_KEY}")
        return 0
    try:
        manifest_path = install(project_root, args.extension_id, set_registry)
    except ValueError as e:
        print(e, file=sys.stderr)
        return 2
    print(f"Installed manifest: {manifest_path}")
    print(f"Registry key: {REGISTRY_KEY} -> {manifest_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
