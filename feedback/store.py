"""Explicit local persistence and export for reviewed feedback context."""

from __future__ import annotations

import json
import hashlib
import os
from pathlib import Path
import tempfile

from ui_common.context_picker.contracts import ContextEnvelope, canonical_bytes

from .draft import FeedbackDraft
from runtime.filesystem.locking import exclusive_file_lock


MAX_DRAFT_BYTES = 2 * 1024 * 1024
STORE_SCHEMA = "feedback-store.v1"


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: str | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", dir=path.parent,
                                         prefix=f".{path.name}.", suffix=".tmp",
                                         delete=False) as handle:
            temporary = handle.name
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass


class FeedbackStore:
    def __init__(self, path: str | os.PathLike[str]) -> None:
        self.path = Path(path)
        self._expected_digest: str | None = None

    def _read_bytes(self) -> bytes:
        with self.path.open("rb") as handle:
            data = handle.read(MAX_DRAFT_BYTES + 1)
        if len(data) > MAX_DRAFT_BYTES:
            raise ValueError("Feedback draft exceeds byte limit")
        return data

    def save(self, draft: FeedbackDraft) -> None:
        if not isinstance(draft, FeedbackDraft):
            raise TypeError("Expected FeedbackDraft")
        payload = draft.to_dict()
        # A selected legacy attachment is an in-process user choice, not a
        # durable permission to access this path again after restart.
        payload["image_file_path"] = ""
        if not draft.observations:
            # The facts are collected at every start, and an older program cannot read them.
            payload["runtime"] = None
        digest = hashlib.sha256(canonical_bytes(payload)).hexdigest()
        data = canonical_bytes({"schema": STORE_SCHEMA, "draft": payload,
                                "sha256": digest})
        if len(data) > MAX_DRAFT_BYTES:
            raise ValueError("Feedback draft exceeds byte limit")
        with exclusive_file_lock(self.path.with_suffix(".lock")):
            try:
                previous = self._read_bytes()
            except FileNotFoundError:
                actual_digest = None
            else:
                actual_digest = hashlib.sha256(previous).hexdigest()
            if actual_digest != self._expected_digest:
                raise OSError("Feedback draft changed in another process")
            _atomic_write(self.path, data)
            self._expected_digest = hashlib.sha256(data).hexdigest()

    def load(self) -> FeedbackDraft:
        data = self._read_bytes()
        try:
            value = json.loads(data.decode("utf-8"))
        except (UnicodeError, ValueError, RecursionError) as exc:
            raise ValueError("Invalid feedback draft JSON") from exc
        if (type(value) is not dict or set(value) != {"schema", "draft", "sha256"}
                or value["schema"] != STORE_SCHEMA or type(value["sha256"]) is not str):
            raise ValueError("Invalid feedback store schema")
        try:
            digest = hashlib.sha256(canonical_bytes(value["draft"])).hexdigest()
        except (TypeError, ValueError, RecursionError) as exc:
            raise ValueError("Invalid feedback draft payload") from exc
        if digest != value["sha256"]:
            raise ValueError("Feedback draft integrity mismatch")
        draft = FeedbackDraft.from_dict(value["draft"])
        payload = draft.to_dict()
        payload["image_file_path"] = ""
        self._expected_digest = hashlib.sha256(data).hexdigest()
        return FeedbackDraft.from_dict(payload)


def export_context(envelope: ContextEnvelope, path: str | os.PathLike[str]) -> None:
    """Save structured context at a path the caller explicitly chose."""
    if not isinstance(envelope, ContextEnvelope):
        raise TypeError("Expected ContextEnvelope")
    _atomic_write(Path(path), canonical_bytes(envelope.to_dict()))
