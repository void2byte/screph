"""URI registrations preserve the login's runtime and backend without OS writes."""

from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
import sys

import pytest

from auth_core import secure_oauth_client as oauth


@pytest.mark.parametrize("runtime", ["source", "frozen", "compiled"])
@pytest.mark.parametrize("selected_mode,mode", [
    ("production", "prod"), ("development", "dev"), ("prod", "prod"), ("dev", "dev"),
    ("", None),
])
def test_windows_handler_uses_shared_runtime_and_selected_mode(monkeypatch, runtime, selected_mode, mode):
    writes = []

    @contextmanager
    def create_key(root, path):
        assert root == "current-user"
        yield path

    monkeypatch.setitem(sys.modules, "winreg", SimpleNamespace(
        HKEY_CURRENT_USER="current-user", REG_SZ=1, CreateKey=create_key,
        SetValueEx=lambda *args: writes.append(args),
    ))
    monkeypatch.setattr(oauth.sys, "executable", r"C:\Screph tools\python.exe")
    monkeypatch.setattr(oauth.sys, "frozen", runtime == "frozen", raising=False)
    monkeypatch.setattr(oauth.sys, "__compiled__", False, raising=False)
    if runtime == "compiled":
        monkeypatch.setitem(oauth.__dict__, "__compiled__", object())
    else:
        monkeypatch.delitem(oauth.__dict__, "__compiled__", raising=False)
    monkeypatch.setenv("SCREPH_MODE", selected_mode)
    client = oauth.SecureOAuthClient.__new__(oauth.SecureOAuthClient)
    client.custom_scheme = "screph"
    client._register_uri_scheme_windows()

    command, = [args[-1] for args in writes if args[0].endswith(r"shell\open\command")]
    expected_mode = mode or ("dev" if runtime == "source" else "prod")
    assert command.startswith('"C:\\Screph tools\\python.exe"')
    assert command.endswith(f'--mode {expected_mode} --oauth-callback "%1"')
    assert (str(Path(oauth.__file__).resolve().parent.parent / "main.py") in command) == (runtime == "source")
    assert command.count('"%1"') == 1


def test_invalid_selected_mode_never_updates_registry(monkeypatch, caplog):
    writes = []
    monkeypatch.setenv("SCREPH_MODE", "unknown")
    monkeypatch.setitem(sys.modules, "winreg", SimpleNamespace(
        CreateKey=lambda *args: writes.append(args),
    ))
    client = oauth.SecureOAuthClient.__new__(oauth.SecureOAuthClient)
    client.custom_scheme = "screph"
    client._register_uri_scheme_windows()
    assert writes == []
    assert "registered in Windows" not in caplog.text
