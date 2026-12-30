"""Open a chat of Claude Code or Codex, new or a former one, which connects itself to this Screph.

A chat in a terminal gets the command of Screph with its start, and no settings change. The desktop
applications read theirs, so the person is asked once before Screph adds its entry there. Everything here
waits for other programs: call it in a worker.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import logging
from pathlib import Path
from uuid import uuid4

from runtime.agent_hosts.chats import CLAUDE_CODE, CODEX, AgentChat, ChatsUnavailable, claude_chats, codex_profile
from runtime.agent_hosts.programs import APPLICATION, TERMINAL, AgentProgram, open_claude_application, open_terminal
from runtime.dependencies.codex import CodexRuntimeError

from .agent_command import agent_command, prepare_codex_workspace
from .claude_code_settings import (
    SERVER_NAME, SettingsOutcome, find_entry, own_entry, same_entry, settings_path, write_entry)
from .handoff import external_client_sources
from .shared_workspace import publish_client_config

logger = logging.getLogger(__name__)
TOOL_SECONDS = 180


class ChatNotOpened(RuntimeError):
    """``code``: ``program`` and ``python`` as in the window of the connection, ``settings`` with the status of
    the entry in ``detail``, ``asked`` when the person has to allow that entry first, ``failed``."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code, self.detail = code, detail


@dataclass(frozen=True, slots=True)
class ChatLaunch:
    program: AgentProgram
    place: str
    chat: AgentChat | None = None  # None: a new one
    project: str = ""  # the file of the open project; empty while it is not saved
    title: str = ""  # for the list of chats of Claude Code
    entry_allowed: bool = False  # the person lets Screph add itself to the settings of this program

    @property
    def needs_entry(self) -> bool:
        """The application starts a new chat of Codex in Screph's own folder, which has the entry already."""
        return self.place == APPLICATION and (self.program.name == CLAUDE_CODE or self.chat is not None)


def find_command(settings_manager) -> dict:
    code = "program"
    try:
        external_client_sources()
        code = "python"
        return agent_command(settings_manager)
    except RuntimeError as error:
        logger.warning("The command for agents is unavailable", exc_info=True)
        raise ChatNotOpened(code) from error


def check_launch(settings_manager, launch: ChatLaunch) -> dict:
    """The command, once nothing stands in the way; nothing is changed or opened yet."""
    command = find_command(settings_manager)
    if launch.needs_entry and launch.program.name == CLAUDE_CODE:
        _admit(find_entry(settings_path(), command), launch)
    elif launch.needs_entry:
        try:
            with _codex(settings_manager) as client:
                _admit(_codex_entry(client, command), launch)
        except ChatsUnavailable as error:
            raise ChatNotOpened("failed") from error
    return command


def open_chat(settings_manager, launch: ChatLaunch, command: dict, prompt: str) -> None:
    """``prompt`` is the first message there: it asks the agent to connect, see ``ui.agent_messages``."""
    try:
        opener = {(CLAUDE_CODE, TERMINAL): _claude_terminal, (CLAUDE_CODE, APPLICATION): _claude_application,
                  (CODEX, TERMINAL): _codex_terminal, (CODEX, APPLICATION): _codex_application}
        opener[launch.program.name, launch.place](settings_manager, launch, command, prompt)
    except (OSError, ValueError, CodexRuntimeError) as error:
        logger.warning("agent.chat.not_opened program=%s place=%s error=%s", launch.program.name, launch.place,
                       type(error).__name__)
        raise ChatNotOpened("failed") from error


def _admit(entry: SettingsOutcome, launch: ChatLaunch) -> None:
    """An entry of another Screph may be replaced like a missing one is added: only after the person's yes."""
    if entry.status == "same":
        return
    if entry.status == "absent" or entry.status == "differs" and own_entry(entry.found):
        if launch.entry_allowed:
            return
        raise ChatNotOpened("asked", entry.status)
    raise ChatNotOpened("settings", entry.status)


def _folder(launch: ChatLaunch, command: dict) -> Path:
    """Where its former work is, otherwise beside the project; without one, the folder of Screph for agents."""
    if launch.chat is not None and launch.chat.folder and Path(launch.chat.folder).is_dir():
        return Path(launch.chat.folder)
    if launch.project and Path(launch.project).is_file():
        from screen_selector.selector.persistence.project_vcs.repository import project_layout

        return project_layout(Path(launch.project))[0]
    return prepare_codex_workspace(command)


# -- Claude Code

def _claude_terminal(_settings, launch: ChatLaunch, command: dict, prompt: str) -> None:
    chat = launch.chat
    # The options with several values end only before another option, so the text goes first.
    start = [str(launch.program.executable), prompt, "--mcp-config", str(publish_client_config(command)),
             "--allowedTools", f"mcp__{SERVER_NAME}"]
    if chat is None:
        start += ["--name", launch.title or "Screph"]
    else:
        start += ["--resume", chat.chat_id]
        if _claude_has_open(chat):  # two programs cannot go on with one chat, so a copy of it goes on
            start.append("--fork-session")
    open_terminal(start, _folder(launch, command))


def _claude_has_open(chat: AgentChat) -> bool:
    """Now: the list the person has chosen from may be older."""
    try:
        return any(row.chat_id == chat.chat_id and row.process for row in claude_chats())
    except ChatsUnavailable:
        return bool(chat.process)


def _claude_application(_settings, launch: ChatLaunch, command: dict, prompt: str) -> None:
    path = settings_path()
    entry = find_entry(path, command)
    _admit(entry, launch)
    written = entry if entry.status == "same" else write_entry(path, command, replacing=entry.found)
    if written.status not in ("same", "written"):
        raise ChatNotOpened("settings", written.status)
    open_claude_application(_folder(launch, command), prompt)


# -- Codex

def _codex(settings_manager):
    return codex_profile(settings_manager, experimentalApi=True)


def _codex_entry(client, command: dict) -> SettingsOutcome:
    found = (client.request("config/read", {})["config"].get("mcp_servers") or {}).get(SERVER_NAME)
    if not found:
        return SettingsOutcome("absent")
    # Codex adds its own fields to an entry; what it starts decides.
    started = {key: found.get(key) for key in ("command", "args")}
    return SettingsOutcome("same") if same_entry(started, command) else SettingsOutcome("differs", started)


def _codex_terminal(_settings, launch: ChatLaunch, command: dict, prompt: str) -> None:
    start = [str(launch.program.executable)]
    for key, value in _codex_server(command).items():  # by dotted keys, for this start alone
        start += ["-c", f"mcp_servers.{SERVER_NAME}.{key}={json.dumps(value, ensure_ascii=False)}"]
    if launch.chat is not None:
        start += ["resume", launch.chat.chat_id]
    open_terminal([*start, prompt], _folder(launch, command))


def _codex_application(settings_manager, launch: ChatLaunch, command: dict, prompt: str) -> None:
    from runtime.agent_hosts.codex.desktop import open_thread, open_workspace

    if launch.chat is None:
        open_workspace(prepare_codex_workspace(command), prompt=prompt)
        return
    thread = launch.chat.chat_id
    try:
        with _codex(settings_manager) as client:
            entry = _codex_entry(client, command)
            _admit(entry, launch)
            if entry.status != "same":
                client.request("config/value/write", {
                    "keyPath": f"mcp_servers.{SERVER_NAME}", "mergeStrategy": "replace",
                    "value": _codex_server(command)})
            # The queue belongs to the chat: its application takes the message as soon as it shows the chat.
            client.request("thread/queue/add", {"threadId": thread, "clientUserMessageId": str(uuid4()),
                                                "input": [{"type": "text", "text": prompt}]})
    except ChatsUnavailable as error:
        raise ChatNotOpened("failed") from error
    open_thread(thread)


def _codex_server(command: dict) -> dict:
    """Codex asks about none of its tools: Screph itself shows changes to the person, see ``shared_workspace``."""
    return {**command, "startup_timeout_sec": 15, "tool_timeout_sec": TOOL_SECONDS,
            "default_tools_approval_mode": "approve"}


__all__ = ["ChatLaunch", "ChatNotOpened", "check_launch", "find_command", "open_chat"]
