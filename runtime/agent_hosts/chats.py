"""Names, folders and times of the chats a person has in Codex and Claude Code.

Each program lists its own chats by its own command. Screph opens no history file, reads no message and
changes no settings; nothing here is kept on disk or written to the log.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import shutil
import subprocess
import tempfile

import psutil

CLAUDE_CODE, CODEX = "Claude Code", "Codex"
CLAUDE_SECONDS = 15
CODEX_PAGE, CODEX_PAGES = 100, 3  # the latest three hundred
NAME_LIMIT = 80
logger = logging.getLogger(__name__)


class ChatsUnavailable(RuntimeError):
    """``code``: ``not_installed`` or ``failed``."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class AgentChat:
    program: str
    chat_id: str
    name: str
    folder: str
    changed: datetime  # for a chat of Claude Code, when it was opened
    state: str = ""  # busy, idle or waiting; Codex does not tell
    process: int = 0  # which leads the chat now; Codex does not tell


def _line(text: object) -> str:
    return " ".join(text.split())[:NAME_LIMIT] if isinstance(text, str) else ""


# -- Claude Code

def claude_chats() -> list[AgentChat]:
    """The chats which are open now, in its desktop application as well. It has no list of closed ones."""
    executable = _claude_executable()
    if executable is None:
        raise ChatsUnavailable("not_installed")
    try:
        # From a neutral folder: the settings of a project have no part in this.
        answer = subprocess.run([str(executable), "agents", "--json"], cwd=tempfile.gettempdir(), capture_output=True,
                                stdin=subprocess.DEVNULL, timeout=CLAUDE_SECONDS, check=True,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        rows = json.loads(answer.stdout)
        return [AgentChat(CLAUDE_CODE, str(row["sessionId"]), _line(row.get("name")), str(row.get("cwd") or ""),
                          datetime.fromtimestamp(row.get("startedAt", 0) / 1000, timezone.utc),
                          str(row.get("status") or ""), int(row.get("pid") or 0)) for row in rows]
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError) as error:
        logger.warning("agent.chats.claude_code_failed error=%s", type(error).__name__)
        raise ChatsUnavailable("failed") from error


def _claude_executable() -> Path | None:
    """From PATH, or the one which runs now: the desktop application keeps its own copy in no fixed place."""
    if found := shutil.which("claude"):
        return Path(found)
    # The window of the desktop application is a Claude.exe as well, and it knows no commands.
    return _running("claude", "claude-code")


def _running(program: str, folder: str) -> Path | None:
    """The file of a running ``program`` which lies somewhere in ``folder``."""
    for process in psutil.process_iter(["name"]):
        if (process.info["name"] or "").lower() not in (f"{program}.exe", program):
            continue
        try:
            path = Path(process.exe())
        except (psutil.Error, OSError):
            continue
        if folder in (part.lower() for part in path.parts[:-1]):
            return path
    return None


def with_ancestors(process: int) -> tuple[int, ...]:
    """The nearest first. The chat starts the wrapper of Screph itself or through a launcher of Python."""
    try:
        return process, *(parent.pid for parent in psutil.Process(process).parents())
    except psutil.Error:
        return ()


# -- Codex

def codex_chats(settings_manager) -> list[AgentChat]:
    """The latest chats of the person's own profile, open or not. Codex refuses to continue an open one elsewhere."""
    from runtime.agent_hosts.codex.account_profile import existing_account_home
    from runtime.agent_hosts.codex.errors import CodexError
    from runtime.agent_hosts.codex.policy import child_environment, launch_command, profile_reading_config
    from runtime.agent_hosts.codex.rpc import CodexRpcClient

    home, executable = existing_account_home(), _codex_executable(settings_manager)
    if executable is None or not home.is_dir():
        raise ChatsUnavailable("not_installed")
    rows, client = [], None
    try:
        client = CodexRpcClient(launch_command(str(executable), profile_reading_config()),
                                cwd=tempfile.gettempdir(), env=child_environment(home))
        client.request("initialize", {"clientInfo": {"name": "screph", "title": "Screph", "version": "1.0.0"}})
        client.notify("initialized")
        cursor = None
        for _page in range(CODEX_PAGES):
            # Its index alone: without this Codex goes through the files of all chats and repairs them.
            page = client.request("thread/list", {"limit": CODEX_PAGE, "sortKey": "updated_at", "cursor": cursor,
                                                  "useStateDbOnly": True})
            rows += page["data"]
            if not (cursor := page.get("nextCursor")):
                break
        return [AgentChat(CODEX, str(row["id"]), _line(row.get("name")) or _line(row.get("preview")),
                          str(row.get("cwd") or ""), datetime.fromtimestamp(row["updatedAt"], timezone.utc))
                for row in rows]
    except (CodexError, OSError, ValueError, KeyError, TypeError) as error:
        logger.warning("agent.chats.codex_failed error=%s code=%s", type(error).__name__, getattr(error, "code", ""))
        raise ChatsUnavailable("failed") from error
    finally:
        if client is not None:
            client.close()


def _codex_executable(settings_manager) -> Path | None:
    from runtime.dependencies.codex import CodexRuntimeError, native_executable_name, selected_executable
    try:
        if (selected := selected_executable(settings_manager)).is_file():
            return selected
    except CodexRuntimeError:
        pass  # Screph has no Codex of its own; the person's may be there
    found = shutil.which(native_executable_name())
    return Path(found) if found else _running("codex", "resources")  # of the desktop application


__all__ = ["AgentChat", "CLAUDE_CODE", "CODEX", "ChatsUnavailable", "claude_chats", "codex_chats", "with_ancestors"]
