"""Open the installed Codex Desktop through its Windows protocol handler.

Desktop owns its account, server and tasks. This adapter never attaches to an
arbitrary process, edits its config, supplies credentials or starts a CLI turn.
"""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlencode, quote
from uuid import UUID

from runtime.dependencies.codex import CodexRuntimeError
from .settings import selected_source

MAX_URL_LENGTH = 8000


def check_desktop_route(settings) -> None:
    if os.name != "nt":
        raise CodexRuntimeError("Codex Desktop integration requires Windows.", "unsupported_platform")
    if selected_source(settings) != "chatgpt":
        raise CodexRuntimeError(
            "Codex Desktop owns its provider configuration. To use the OpenCodex "
            "connection configured in Screph, turn off 'Use Codex Desktop UI'.",
            "desktop_provider_unsupported")


def new_task_url(workspace: Path, *, prompt: str = "") -> str:
    workspace = Path(workspace).resolve(strict=True)
    if not workspace.is_dir():
        raise ValueError("Select an existing code workspace.")
    values = {"path": str(workspace)}
    if prompt:
        if "\x00" in prompt:
            raise ValueError("Invalid Codex Desktop prompt")
        values["prompt"] = prompt
    # PATH and prompt prefill are the documented Desktop deep-link contract.
    # Also inspected in Desktop 26.908.4834. This does not submit the draft.
    url = "codex://threads/new?" + urlencode(values, quote_via=quote)
    if len(url) > MAX_URL_LENGTH:
        raise CodexRuntimeError("Codex Desktop link is too long; use a compact file reference.", "desktop_link_too_long")
    return url


def open_workspace(workspace: Path, *, prompt: str = "") -> None:
    """Activate an admitted request; never reread settings halfway through it."""
    _open_url(new_task_url(workspace, prompt=prompt))


def open_thread(thread_id: str) -> None:
    """Show this chat in the application, by its documented link; nothing is sent there."""
    _open_url(f"codex://threads/{UUID(thread_id)}")


def open_settings() -> None:
    """Open the official app's settings without changing either profile."""
    _open_url("codex://settings")


def _open_url(url: str) -> None:
    if os.name != "nt":
        raise CodexRuntimeError("Codex Desktop integration requires Windows.", "unsupported_platform")
    try:
        # ShellExecute uses the registered packaged/unpackaged app, including
        # its single-instance forwarding. No cmd.exe, PID discovery or installer.
        os.startfile(url, "open")
    except OSError as exc:
        raise CodexRuntimeError(
            "Cannot open Codex Desktop. Install the official desktop app or turn "
            "off 'Use Codex Desktop UI' in Screph's Codex settings.",
            "desktop_unavailable") from exc
