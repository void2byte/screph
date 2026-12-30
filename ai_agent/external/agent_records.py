"""A short record about Screph among the personal skills of the agents on this computer.

An agent keeps the name of a skill and one line about it in its context and reads the rest only when
the person speaks of Screph. So "connect to Screph" is enough in any of its chats, and the record
costs next to nothing in the others.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
import os
from pathlib import Path
import re
import sys
from uuid import uuid4

from utils.app_paths import get_install_root, get_project_root, get_resource_root
from utils.runtime_detection import is_packaged_runtime
from .agent_command import agent_command

# The agents which read personal skills, and the folder of each in the person's home. Each writes its
# folder itself when it first runs, so a folder which exists is an agent which is in use here.
_HOMES = (
    ("Claude Code", ".claude", "CLAUDE_CONFIG_DIR"),
    ("Codex", ".codex", "CODEX_HOME"),
    ("Kimi Code", ".kimi-code", "KIMI_CODE_HOME"),
    ("GitHub Copilot", ".copilot", ""),
    ("Gemini CLI", ".gemini", ""),
    ("OpenCode", ".config/opencode", ""),
    ("Cursor", ".cursor", ""),
    ("Trae", ".trae", ""),
)
# ABSENT: none. CURRENT: the one which this Screph writes. OUTDATED: ours, but it leads nowhere or this Screph
# has moved on. OTHER: it leads to another copy of Screph which is there. FOREIGN: written by somebody else.
ABSENT, CURRENT, OUTDATED, OTHER, FOREIGN = "absent", "current", "outdated", "other", "foreign"
_MARK = "<!-- Written by Screph, which keeps it up to date. -->"
_MAX_BYTES = 64 * 1024
logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class AgentRecord:
    agent: str
    path: Path
    state: str


@dataclass(frozen=True, slots=True)
class RecordsView:
    """What a search has found: the record of this Screph and the agents which are on this computer."""

    text: str
    agents_file: Path  # the AGENTS.md of this program, for an agent without a record
    records: tuple[AgentRecord, ...]

    def of(self, *states: str) -> tuple[AgentRecord, ...]:
        return tuple(record for record in self.records if record.state in states)


def agents_file() -> Path:
    """In the root of the program, where an agent looks when it has found the program by its name."""
    if not is_packaged_runtime(module_globals=globals()):
        return get_project_root() / "AGENTS.md"
    installed = get_install_root() / "AGENTS.md"
    return installed if installed.is_file() else get_resource_root() / "AGENTS.md"


def record_text(command: dict) -> str:
    """``command`` is the permanent command for agents; the record holds its form for a terminal."""
    packaged = is_packaged_runtime(module_globals=globals())
    program = get_resource_root() if packaged else get_project_root()
    guide = agents_file() if packaged else program / "ai_agent" / "external" / "CONNECT.md"
    start = [sys.executable] if packaged else [command["command"], str(program / "main.py")]
    client = [command["command"], *command["args"][:-1]]  # without --stdio
    return f"""---
name: screph
description: Screph, a desktop program on this computer for image markup, recognition and capture. Use when the user mentions Screph.
---

{_MARK}
Connect from a terminal, no settings are needed:

    {_line(client)} status

If it is closed, start it in the background and repeat:

    {_line(start)}

Read how to work in it first: `{_slashes(guide)}`
"""


def _slashes(path) -> str:
    """Forward slashes mean the same to every shell on Windows."""
    return str(path).replace("\\", "/") if os.name == "nt" else str(path)


def _line(command: list[str]) -> str:
    return " ".join(item if item.startswith("--") else f'"{_slashes(item)}"' for item in command)


def find_records(settings_manager=None, *, home: Path | None = None, environ=os.environ) -> RecordsView:
    """Reads only the records. Looking for Python can start programs, so call it in a worker.

    ``RuntimeError``: the command for agents is unavailable, there is nothing to record.
    """
    text = record_text(agent_command(settings_manager))
    home = home or Path.home()
    records = []
    for agent, folder, variable in _HOMES:
        root = Path(environ.get(variable) or home / folder) if variable else home / folder
        if root.is_dir():
            path = root / "skills" / "screph" / "SKILL.md"
            records.append(AgentRecord(agent, path, _state(path, text)))
    return RecordsView(text, agents_file(), tuple(records))


def _state(path: Path, text: str) -> str:
    try:
        if path.is_symlink() or path.parent.is_symlink():
            return FOREIGN
        if not path.exists():
            # A folder of this name with something else in it belongs to somebody.
            return FOREIGN if path.parent.exists() and any(path.parent.iterdir()) else ABSENT
        if path.stat().st_size > _MAX_BYTES:
            return FOREIGN
        found = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return FOREIGN
    if found == text:
        return CURRENT
    if _MARK not in found:
        return FOREIGN
    place = _place(found)
    # A copy for tests started beside the person's own must not take its records over.
    return OUTDATED if place is None or place == _place(text) or not all(map(os.path.exists, place)) else OTHER


def _place(text: str) -> tuple[str, str] | None:
    """The client and the data folder to which a record leads."""
    found = re.search(r'"([^"\n]+/client\.py)" --data-dir "([^"\n]+)"', text)
    return found and (found[1], found[2])


def write_record(record: AgentRecord, text: str) -> bool:
    """Write or replace our own record. False: it is somebody else's by now, or the folder refuses."""
    path = record.path
    temporary = path.with_name(f".{uuid4().hex}.tmp")
    try:
        if _state(path, text) == FOREIGN:
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            temporary.write_text(text, encoding="utf-8", newline="\n")
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
        return True
    except OSError:
        logger.warning("The record for %s was not written", record.agent, exc_info=True)
        return False


def remove_record(record: AgentRecord, text: str) -> bool:
    """Only a record of Screph goes, and its folder when nothing else is in it."""
    try:
        if _state(record.path, text) in (ABSENT, FOREIGN):
            return False
        record.path.unlink()
        if not any(record.path.parent.iterdir()):
            record.path.parent.rmdir()
        return True
    except OSError:
        logger.warning("The record for %s was not removed", record.agent, exc_info=True)
        return False


__all__ = ["ABSENT", "CURRENT", "FOREIGN", "OTHER", "OUTDATED", "AgentRecord", "RecordsView", "agents_file",
           "find_records", "record_text", "remove_record", "write_record"]
