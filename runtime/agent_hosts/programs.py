"""Claude Code and Codex on this computer: where a chat can be opened and how."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import subprocess
from urllib.parse import quote, urlencode

from .chats import CLAUDE_CODE, CODEX, claude_executable, codex_executable

APPLICATION, TERMINAL = "application", "terminal"
_SCHEMES = {CLAUDE_CODE: "claude", CODEX: "codex"}
_OF_THE_PERSON = ("CLAUDE_CONFIG_DIR", "CLAUDE_CODE_USE_")  # where the settings are and whose models answer
MAX_LINK = 8000
REFUSAL_SECONDS = 2.5


@dataclass(frozen=True, slots=True)
class AgentProgram:
    name: str
    places: tuple[str, ...]  # APPLICATION, TERMINAL
    executable: Path | None = None


def installed_programs(settings_manager) -> tuple[AgentProgram, ...]:
    """Looking for a running copy goes through all processes, so call it in a worker."""
    found = []
    for name, executable in ((CLAUDE_CODE, claude_executable()), (CODEX, codex_executable(settings_manager))):
        places = ((APPLICATION,) * application_installed(name)
                  + (TERMINAL,) * bool(executable is not None and terminal_command() is not None))
        if places:
            found.append(AgentProgram(name, places, executable))
    return tuple(found)


def application_installed(name: str) -> bool:
    """Whether Windows opens the links of this desktop application, installed from the Store or not."""
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes

    query = ctypes.WinDLL("shlwapi").AssocQueryStringW
    query.argtypes = (wintypes.DWORD, wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPWSTR,
                      ctypes.POINTER(wintypes.DWORD))
    query.restype = ctypes.c_long
    is_protocol, friendly_name, command = 0x1000, 4, 1
    size = wintypes.DWORD(1024)
    return any(query(is_protocol, kind, _SCHEMES[name], None, ctypes.create_unicode_buffer(1024),
                     ctypes.byref(size)) == 0 for kind in (friendly_name, command))


def terminal_command() -> list[str] | None:
    """What stands before a command to give it a window; Windows needs nothing. None: there is no terminal."""
    if os.name == "nt":
        return []
    found = shutil.which("x-terminal-emulator")
    return [found, "-e"] if found else None


def open_terminal(command: Sequence[str], folder: Path) -> None:
    """The window belongs to the person: it stays when Screph closes and closes with the chat.

    A program which refuses to start takes its explanation away with the window, so that is an ``OSError`` here.
    """
    process = subprocess.Popen([*(terminal_command() or ()), *command], cwd=folder, env=_environment(),
                               creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
                               start_new_session=os.name != "nt")
    try:
        code = process.wait(REFUSAL_SECONDS)
    except subprocess.TimeoutExpired:
        return
    if code:
        raise OSError(f"The program ended at once with code {code}")


def _environment() -> dict[str, str]:
    """Without the Python of Screph, and without the marks of the agent which has started this Screph, if any did."""
    inside = "CLAUDECODE" in os.environ
    return {key: value for key, value in os.environ.items()
            if not key.upper().startswith(("PYTHON", "CODEX_THREAD_ID"))
            and not (inside and key.upper().startswith(("CLAUDE", "ANTHROPIC_BASE_URL"))
                     and not key.upper().startswith(_OF_THE_PERSON))}


def open_claude_application(folder: Path, prompt: str) -> None:
    """A new chat with ``prompt`` in its field; the person sends it. The documented link."""
    link = "claude://code/new?" + urlencode({"folder": str(folder), "q": prompt}, quote_via=quote)
    if os.name != "nt" or len(link) > MAX_LINK:
        raise OSError("The link cannot be opened")
    os.startfile(link, "open")


__all__ = ["APPLICATION", "TERMINAL", "AgentProgram", "application_installed", "installed_programs",
           "open_claude_application", "open_terminal", "terminal_command"]
