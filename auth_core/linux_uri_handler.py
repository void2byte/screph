"""Linux desktop registration for source and compiled OAuth callbacks."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path


def _exec_argument(value: str) -> str:
    # Desktop Entry Exec has its own quoting grammar, not shell quoting. First
    # escape the quoted argument, then the desktop string's backslash layer.
    # https://specifications.freedesktop.org/desktop-entry/latest/exec-variables.html
    if not value or any(ord(character) < 32 for character in value):
        raise ValueError("Invalid desktop command argument")
    escaped = "".join("\\" + character if character in '\\"`$' else character
                      for character in value)
    return '"' + escaped.replace("\\", "\\\\").replace("%", "%%") + '"'


def desktop_entry(scheme: str, executable: str, source_main: Path | None, *, mode: str) -> str:
    if re.fullmatch(r"[a-z][a-z0-9+.-]*", scheme) is None:
        raise ValueError("Invalid URI scheme")
    if "=" in executable:
        raise ValueError("Desktop executable paths cannot contain '='")
    if mode not in {"dev", "prod"}:
        raise ValueError("Invalid desktop runtime mode")
    command = [_exec_argument(executable)]
    if source_main is not None:
        command.append(_exec_argument(str(source_main)))
    # The desktop launcher does not inherit this process's selected mode.
    # A source callback must return to the same backend as the login request.
    command.extend(("--mode", mode, "--oauth-callback", "%u"))
    return (
        "[Desktop Entry]\nType=Application\nName=Screph OAuth Handler\n"
        f"Exec={' '.join(command)}\n"
        f"MimeType=x-scheme-handler/{scheme};\nNoDisplay=true\nTerminal=false\n"
    )


def register_uri_scheme(scheme: str, *, executable: str, source_main: Path | None, mode: str) -> Path:
    """Write a per-user handler and require xdg-mime to accept it.

    Registration failures propagate to the OAuth owner's diagnostic path. No
    system directories, privileges or shell commands are used.
    """
    content = desktop_entry(scheme, executable, source_main, mode=mode)
    configured = os.environ.get("XDG_DATA_HOME", "")
    data_home = Path(configured) if configured and Path(configured).is_absolute() else Path.home() / ".local/share"
    applications = data_home / "applications"
    applications.mkdir(parents=True, exist_ok=True, mode=0o700)
    handler = applications / f"{scheme}-handler.desktop"
    handler.write_text(content, encoding="utf-8")
    subprocess.run(
        ["xdg-mime", "default", handler.name, f"x-scheme-handler/{scheme}"],
        check=True, capture_output=True, text=True, timeout=10,
    )
    return handler
