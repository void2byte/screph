"""One-way diagnostic events. Routes are host bindings, never model or event data."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import heapq
import json
import os
from pathlib import Path
import re
from typing import Literal, Protocol
from uuid import uuid4


@dataclass(frozen=True, slots=True)
class Notice:
    event_id: str
    subject: str
    body: str
    kind: Literal["notice", "request"] = "notice"

    def __post_init__(self):
        if (not isinstance(self.event_id, str) or not self.event_id.strip()
                or len(self.event_id) > 1024 or self.kind not in ("notice", "request")):
            raise ValueError("notice.invalid_event")
        if (not isinstance(self.subject, str) or not self.subject.strip()
                or len(self.subject) > 200 or self.subject.splitlines() != [self.subject]):
            raise ValueError("notice.invalid_subject")
        if not isinstance(self.body, str) or len(self.body.encode("utf-8")) > 64 * 1024:
            raise ValueError("notice.invalid_body")


class NoticeSink(Protocol):
    """Return a queue receipt only after accepting the event. Never execute it."""

    def enqueue(self, notice: Notice) -> str: ...


class NoticeConflict(ValueError):
    """The same incident ID must not replace an earlier, different report."""


@dataclass(frozen=True, slots=True)
class NoticeReceipt:
    event_id: str
    status: Literal["queued", "failed"]
    message_id: str = ""
    error: str = ""


def report(sink: NoticeSink, notice: Notice) -> NoticeReceipt:
    """Called by the observer, outside the capture and command deadlines."""
    try:
        message_id = sink.enqueue(notice)
        if not isinstance(message_id, str) or not message_id.strip():
            raise ValueError("notice.missing_receipt")
    except Exception as error:
        # A transport exception can carry a private path or connection string.
        return NoticeReceipt(notice.event_id, "failed", error=type(error).__name__)
    return NoticeReceipt(notice.event_id, "queued", message_id)


@dataclass(frozen=True, slots=True)
class FileMailbox:
    """Local mailbox v1. One immutable file per route and incident, including after restart."""

    root: Path
    sender: str
    recipient: str

    def __post_init__(self):
        for value in (self.sender, self.recipient):
            if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}", value):
                raise ValueError("notice.invalid_route")
        if not self.root.is_absolute():
            raise ValueError("notice.absolute_root_required")

    def _key(self, event_id: str) -> str:
        identity = json.dumps([self.sender, self.recipient, event_id], ensure_ascii=False)
        return hashlib.sha256(identity.encode("utf-8")).hexdigest()

    def enqueue(self, notice: Notice) -> str:
        key = self._key(notice.event_id)
        folder = self.root / "messages"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{key}.json"
        # Keep the existing 12-hex chat message ID. The full digest addresses
        # the incident, the short ID is used only by the relay/ack protocol.
        letter = {
            "schema": 1, "id": key[:12], "created_utc": datetime.now(timezone.utc).isoformat(),
            "from": self.sender, "to": self.recipient, "kind": notice.kind,
            "subject": notice.subject, "body": notice.body, "reply_to": None,
            "refs": [notice.event_id], "attachments": [],
        }
        temporary = folder / f".tmp-{uuid4().hex}"
        try:
            with temporary.open("x", encoding="utf-8") as handle:
                json.dump(letter, handle, ensure_ascii=False)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                # Atomic create without replacement. Unsupported filesystems
                # must report failure; overwriting another notice is unsafe.
                os.link(temporary, path)
            except FileExistsError:
                saved = json.loads(path.read_text(encoding="utf-8"))
                if any(saved.get(k) != v for k, v in letter.items() if k != "created_utc"):
                    raise NoticeConflict("notice.event_conflict") from None
        finally:
            temporary.unlink(missing_ok=True)
        return letter["id"]

    def _validate(self, saved, event_id):
        if not isinstance(saved, dict) or saved.get("schema") != 1 or (
                saved.get("id"), saved.get("from"), saved.get("to"), saved.get("refs")) != (
                self._key(event_id)[:12], self.sender, self.recipient, [event_id]):
            raise NoticeConflict("notice.event_conflict")
        return Notice(event_id, saved["subject"], saved["body"], saved["kind"])

    def _read(self, event_id: str) -> dict | None:
        key = self._key(event_id)
        path = self.root / "messages" / f"{key}.json"
        if not path.is_file():
            return None
        saved = json.loads(path.read_text(encoding="utf-8"))
        self._validate(saved, event_id)
        return saved

    def _ack_path(self, message_id: str) -> Path:
        return self.root / "acks" / self.recipient / message_id

    def status(self, event_id: str) -> Literal["missing", "queued", "acknowledged"]:
        """Only the recipient's acknowledgement records handling, independently of queue acceptance."""
        message = self._read(event_id)
        if message is None:
            return "missing"
        if self._ack_path(message["id"]).is_file():
            return "acknowledged"
        return "queued"

    def _pending(self):
        for path in (self.root / "messages").glob("*.json"):
            # A v1 mailbox can also contain manual messages with attachments.
            if not re.fullmatch(r"[a-f0-9]{64}", path.stem):
                continue
            saved = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(saved, dict) or (saved.get("from"), saved.get("to")) != (self.sender, self.recipient):
                continue
            refs = saved.get("refs")
            if not isinstance(refs, list) or len(refs) != 1 or self._key(refs[0]) != path.stem:
                raise NoticeConflict("notice.event_conflict")
            event = self._validate(saved, refs[0])
            if not self._ack_path(saved["id"]).is_file():
                yield {"event_id": event.event_id, "message_id": saved["id"], "kind": event.kind,
                       "created_utc": saved["created_utc"], "subject": event.subject, "body": event.body}

    def pending(self, *, limit: int = 20) -> list[dict]:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("notice.invalid_limit")
        return heapq.nsmallest(limit, self._pending(), key=lambda row: (row["created_utc"], row["message_id"]))

    def acknowledge(self, event_id: str, message_id: str) -> None:
        """Explicit handling receipt, scoped to this route and to both IDs shown in the inbox."""
        saved = self._read(event_id)
        if saved is None or saved["id"] != message_id:
            raise ValueError("notice.receipt_mismatch")
        marker = self._ack_path(saved["id"])
        marker.parent.mkdir(parents=True, exist_ok=True)
        try:
            with marker.open("x", encoding="utf-8") as handle:
                handle.write(datetime.now(timezone.utc).isoformat())
        except FileExistsError:
            if not marker.is_file():
                raise
