from pathlib import PurePosixPath
import subprocess

import pytest

from auth_core import linux_uri_handler as handler
from auth_core import secure_oauth_client as oauth


def test_source_handler_preserves_venv_and_quotes_both_paths():
    content = handler.desktop_entry("screph", "/opt/user env/bin/python", PurePosixPath("/opt/source files/main.py"), mode="prod")
    assert 'Exec="/opt/user env/bin/python" "/opt/source files/main.py" --mode prod --oauth-callback %u\n' in content
    assert "MimeType=x-scheme-handler/screph;\n" in content


def test_exec_quoting_uses_desktop_escaping_and_only_one_url_placeholder():
    value = handler._exec_argument('/opt/a$`"\\%f space')
    assert value == '"/opt/a\\\\$\\\\`\\\\"\\\\\\\\%%f space"'
    with pytest.raises(ValueError):
        handler.desktop_entry("screph", "/opt/screph\nExec=bad", None, mode="prod")
    with pytest.raises(ValueError):
        handler.desktop_entry("screph\nExec=bad", "/opt/screph", None, mode="prod")
    with pytest.raises(ValueError):
        handler.desktop_entry("screph", "/opt/screph", None, mode="other --argument")


@pytest.mark.parametrize("xdg", ["absolute", "relative", "empty"])
def test_registration_uses_xdg_and_checks_command_result(tmp_path, monkeypatch, xdg):
    monkeypatch.setattr(handler.Path, "home", lambda: tmp_path / "home")
    configured = str(tmp_path / "xdg") if xdg == "absolute" else "relative" if xdg == "relative" else ""
    monkeypatch.setenv("XDG_DATA_HOME", configured)
    calls = []
    monkeypatch.setattr(handler.subprocess, "run", lambda args, **kwargs: calls.append((args, kwargs)))
    path = handler.register_uri_scheme("screph", executable="/opt/Screph/screph", source_main=None, mode="prod")
    expected = tmp_path / "xdg" if xdg == "absolute" else tmp_path / "home/.local/share"
    assert path == expected / "applications/screph-handler.desktop"
    assert 'Exec="/opt/Screph/screph" --mode prod --oauth-callback %u\n' in path.read_text("utf-8")
    assert "main.py" not in path.read_text("utf-8")
    assert calls == [(["xdg-mime", "default", "screph-handler.desktop", "x-scheme-handler/screph"],
                      {"check": True, "capture_output": True, "text": True, "timeout": 10})]


def test_registration_failure_propagates_without_claiming_success(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))

    def failed(*args, **kwargs):
        raise subprocess.CalledProcessError(1, "xdg-mime")

    monkeypatch.setattr(handler.subprocess, "run", failed)
    client = oauth.SecureOAuthClient.__new__(oauth.SecureOAuthClient)
    client.custom_scheme = "screph"
    client._register_uri_scheme_linux()
    assert "Error registering the URI scheme in Linux" in caplog.text
    assert "registered in Linux" not in caplog.text


@pytest.mark.parametrize("compiled", [False, True])
@pytest.mark.parametrize("selected_mode,cli_mode", [("production", "prod"), ("development", "dev")])
def test_oauth_owner_selects_compiled_entrypoint_and_preserves_mode(monkeypatch, compiled, selected_mode, cli_mode):
    calls = []
    monkeypatch.setattr(handler, "register_uri_scheme", lambda *args, **kwargs: calls.append(kwargs))
    monkeypatch.setattr(oauth.sys, "frozen", False, raising=False)
    monkeypatch.setattr(oauth.sys, "__compiled__", False, raising=False)
    monkeypatch.setenv("SCREPH_MODE", selected_mode)
    if compiled:
        monkeypatch.setitem(oauth.__dict__, "__compiled__", object())
    else:
        monkeypatch.delitem(oauth.__dict__, "__compiled__", raising=False)
    client = oauth.SecureOAuthClient.__new__(oauth.SecureOAuthClient)
    client.custom_scheme = "screph"
    client._register_uri_scheme_linux()
    assert calls[0]["executable"] == oauth.sys.executable
    assert (calls[0]["source_main"] is None) is compiled
    assert calls[0]["mode"] == cli_mode
