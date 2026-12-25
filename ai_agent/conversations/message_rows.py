"""The rows of one dialogue and the state they fold into, read from its file (ADR-051)."""

from __future__ import annotations

import json
import logging
from typing import Any, Callable, Mapping

from ..chat.workspace_store import AgentWorkspaceStore
from .message_log import MessageLog

logger = logging.getLogger(__name__)


class MessageRows:
    """What this program has read of one dialogue so far. Its owner keeps other threads out."""

    def __init__(self, store: AgentWorkspaceStore, conversation_id: str, *,
                 keep: Callable[[Mapping[str, Any]], bool] = lambda _row: True) -> None:
        """``keep`` says which messages stay in memory: answers of the embedded agent are large."""
        self._keep = keep
        self.store = store
        self.id = conversation_id
        self.log = MessageLog(conversation_id)
        self.rows: dict[str, dict[str, Any]] = {}
        self.times: dict[int, str] = {}  # when each numbered row was written
        self._file = None
        self._offset = 0

    def refresh(self) -> None:
        """Read the rows added since the last time, by this program or by another one."""
        path = self.store.paths.messages_jsonl
        try:
            stat = path.stat()
        except FileNotFoundError:
            return
        if self._file not in (None, stat.st_ino) or stat.st_size < self._offset:
            holder, self.log = self.log.holder, MessageLog(self.id)  # an archive has put the file back
            self.log.holder = holder
            self.rows, self.times, self._offset = {}, {}, 0
        self._file = stat.st_ino
        if stat.st_size == self._offset:
            return
        with path.open("rb") as stream:
            stream.seek(self._offset)
            data = stream.read()
        data = data[:data.rfind(b"\n") + 1]  # another program may be writing the last row
        self._offset += len(data)
        for line in data.splitlines():
            try:
                row = json.loads(line)
                if "log" in row:
                    self.log.apply(row["log"])
                    self.times[self.log.row] = row["created_at"]
                if "role" in row and self._keep(row):
                    self.rows[row["id"]] = row
            except (KeyError, TypeError, ValueError):
                logger.exception("agent.conversation.invalid_row session=%s", self.store.session_id)

    def write(self, row: dict | None, **message: Any) -> None:
        """Write a row and read it back: the state is always what the file says."""
        if row is None:
            return
        if message:
            self.store.append_message(message_id=row["id"], log=row, **message)
        else:
            self.store.append_delivery(row)
        self.refresh()
