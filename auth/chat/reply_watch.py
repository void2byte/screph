"""One quiet look at the conversation after a restart, only while something is awaited.

The record names the server, the recipient and what has already been read; it holds no words of
the conversation. It exists while an answer or an open request is awaited or an answer is unread.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import logging
from pathlib import Path

from feedback.paths import get_feedback_dir
from feedback.store import _atomic_write

logger = logging.getLogger(__name__)

SCHEMA = "support-reply-watch.v1"
FILE_NAME = "reply-watch.json"
MAX_BYTES = 64 * 1024
# The program has started by then, and the update check has already gone out.
START_DELAY_MS = 8_000


@dataclass(frozen=True, slots=True)
class ReplyRecord:
    origin: str
    recipient: str
    read_message_id: int
    requests: dict[int, int]  # number -> state version that the person has seen


class ReplyRecordStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._kept: ReplyRecord | None = None

    def load(self) -> ReplyRecord | None:
        try:
            with self.path.open("rb") as stream:
                data = stream.read(MAX_BYTES + 1)
            value = json.loads(data) if len(data) <= MAX_BYTES else None
            if (type(value) is not dict or set(value) != {"schema", "origin", "recipient", "read_message_id",
                                                         "requests"}
                    or value["schema"] != SCHEMA or type(value["origin"]) is not str
                    or type(value["recipient"]) is not str or not value["recipient"]
                    or type(value["read_message_id"]) is not int or type(value["requests"]) is not dict
                    or any(type(version) is not int for version in value["requests"].values())):
                raise ValueError("unknown format")
            return ReplyRecord(value["origin"], value["recipient"], value["read_message_id"],
                               {int(number): version for number, version in value["requests"].items()})
        except FileNotFoundError:
            return None
        except (OSError, ValueError, RecursionError) as error:
            logger.warning("The record of awaited replies is not readable: %s", type(error).__name__)
            return None

    def keep(self, record: ReplyRecord) -> None:
        if record == self._kept:
            return
        try:
            _atomic_write(self.path, json.dumps({"schema": SCHEMA, **asdict(record)}).encode("utf-8"))
            self._kept = record
        except OSError as error:
            logger.warning("The record of awaited replies is not saved: %s", type(error).__name__)

    def forget(self, origin: str, recipient: str) -> None:
        """Nothing is awaited in this conversation; a record of another one stays."""
        record = self.load()
        if record is not None and (record.origin, record.recipient) != (origin, recipient):
            return
        try:
            self.path.unlink(missing_ok=True)
            self._kept = None
        except OSError as error:
            logger.warning("The record of awaited replies is not removed: %s", type(error).__name__)


def schedule_reply_check(main_window, settings_manager) -> None:
    """Called once at start. Without a record neither the chat nor the network is touched."""
    from PySide6.QtCore import QTimer
    from settings_modules.support_chat_schema import CHECK_REPLIES_KEY

    workspace = getattr(main_window, "feedback_workspace", None)
    if (workspace is None or not (get_feedback_dir() / FILE_NAME).is_file()
            or not settings_manager.get_setting(CHECK_REPLIES_KEY, True, expected_type=bool)):
        return

    def check() -> None:
        try:
            session = workspace.support_session()
            if session is not None:
                session.check_saved_replies()
        except Exception as error:  # a missing answer mark must not disturb the program
            logger.warning("Replies are not checked after the start: %s", type(error).__name__)

    QTimer.singleShot(START_DELAY_MS, workspace, check)
