"""Which chat of Claude Code stands behind a connection to Screph."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import logging
from threading import Lock, Thread
import time

from runtime.agent_hosts.chats import AgentChat, ChatsUnavailable, claude_chats, with_ancestors

READ_AGAIN_SECONDS = 60  # a chat gets its name after its first message, and the person may rename it
logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class KnownChat:
    chat: AgentChat
    read_at: float  # time.monotonic()


class ChatNames:
    """``find`` answers at once by what is known and reads again in the background, not more than once a minute.

    Nobody asks while no window shows agents and no agent calls, so nothing runs then.
    """

    def __init__(self, changed: Callable[[], None], *, read: Callable[[], list[AgentChat]] = claude_chats,
                 ancestors: Callable[[int], tuple[int, ...]] = with_ancestors) -> None:
        self._changed, self._read, self._ancestors = changed, read, ancestors
        self._lock = Lock()
        self._processes: dict[str, tuple[int, ...]] = {}  # by session: its wrapper and what has started it
        self._new: dict[str, int] = {}
        self._known: dict[str, KnownChat] = {}
        self._read_at = float("-inf")
        self._reading = False

    def find(self, session: str, process: int) -> KnownChat | None:
        with self._lock:
            if session not in self._processes:
                self._new[session] = process
            if not self._reading and (self._new or time.monotonic() - self._read_at >= READ_AGAIN_SECONDS):
                self._reading = True
                Thread(target=self._look, name="screph-chat-names", daemon=True).start()
            return self._known.get(session)

    def _look(self) -> None:
        with self._lock:
            new = dict(self._new)
        chats: list[AgentChat] = []
        found = {}
        try:
            found = {session: self._ancestors(process) for session, process in new.items()}
            chats = self._read()
        except ChatsUnavailable:
            pass  # the reader has logged it; the agents stay without the names of their chats
        except Exception:
            logger.exception("agent.chat_names.failed")
        by_process = {chat.process: chat for chat in chats if chat.process}
        now = time.monotonic()
        with self._lock:
            self._processes.update({session: found.get(session, ()) for session in new})
            for session in new:
                self._new.pop(session, None)
            before = {session: known.chat for session, known in self._known.items()}
            self._known = {session: KnownChat(chat, now) for session, processes in self._processes.items()
                           if (chat := next((by_process[one] for one in processes if one in by_process), None))}
            changed = before != {session: known.chat for session, known in self._known.items()}
            self._read_at, self._reading = now, False
        if changed:
            self._changed()


__all__ = ["ChatNames", "KnownChat"]
