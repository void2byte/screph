"""One durable unresolved delivery, retained across edits and restarts."""

import json
import os
import hashlib
from pathlib import Path
from uuid import uuid4

from ui_common.context_picker.contracts import canonical_bytes
from .store import _atomic_write, MAX_DRAFT_BYTES
from runtime.filesystem.locking import exclusive_file_lock
from .submission import Submission, validate_wire, validate_receipt
from .media_submission import submission_class, validate_submission_wire


class DeliveryStore:
    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> tuple[Submission, bool] | None:
        try:
            with self.path.open("rb") as handle:
                data = handle.read(MAX_DRAFT_BYTES + 1)
        except FileNotFoundError:
            return None
        if len(data) > MAX_DRAFT_BYTES:
            raise ValueError("Submission store exceeds limit")
        envelope = json.loads(data)
        if (type(envelope) is not dict or set(envelope) != {"record", "sha256"}
                or hashlib.sha256(canonical_bytes(envelope["record"])).hexdigest() != envelope["sha256"]):
            raise ValueError("Submission store integrity mismatch")
        value = envelope["record"]
        fields = {"schema", "submission", "draft_id", "revision", "base_url", "receipt"}
        if (type(value) is not dict or not (
                value.get("schema") == "feedback-delivery-store.v1" and set(value) == fields
                or value.get("schema") == "feedback-delivery-store.v2" and set(value) == fields | {"source_sha256"})
                or type(value["draft_id"]) is not str or not value["draft_id"]
                or type(value["revision"]) is not int or value["revision"] < 0
                or type(value["base_url"]) is not str or not value["base_url"]):
            raise ValueError("Invalid submission store")
        source_sha256 = value.get("source_sha256")
        if source_sha256 is not None and (type(source_sha256) is not str
                or len(source_sha256) != 64 or any(c not in "0123456789abcdef" for c in source_sha256)):
            raise ValueError("Invalid submission source digest")
        wire = validate_submission_wire(value["submission"])
        if value["receipt"] is not None:
            validate_receipt({"receipt": value["receipt"], "thread": {"messages": []}}, wire)
        return (submission_class(wire)(canonical_bytes(wire), value["draft_id"], value["revision"],
                           value["base_url"], source_sha256), value["receipt"] is not None)

    def save(self, submission: Submission, *, receipt: dict | None = None) -> None:
        with self._locked():
            self._save_locked(submission, receipt=receipt)

    def _save_locked(self, submission: Submission, *, receipt: dict | None = None) -> None:
        existing = self.load()
        if existing is not None and not existing[1] and existing[0] != submission:
            raise ValueError("Previous delivery outcome is unknown")
        if existing is not None and existing[0] == submission and existing[1] and receipt is None:
            raise ValueError("Delivery is already accepted; refresh local state")
        payload = {"schema": "feedback-delivery-store.v2", "submission": submission.wire,
                   "draft_id": submission.draft_id, "revision": submission.revision,
                   "base_url": submission.base_url, "source_sha256": submission.source_sha256,
                   "receipt": receipt}
        if receipt is not None:
            validate_receipt({"receipt": receipt, "thread": {"messages": []}}, submission.wire)
        data = canonical_bytes({"record": payload,
                                "sha256": hashlib.sha256(canonical_bytes(payload)).hexdigest()})
        if len(data) > MAX_DRAFT_BYTES:
            raise ValueError("Submission store exceeds limit")
        if receipt is None:
            _atomic_write(self.path, data)
            return
        _atomic_write(self._receipt_path(submission), data)
        # Nothing waits any more. An older program in the same folder would refuse every message
        # because of a record that it cannot read.
        self.path.unlink(missing_ok=True)

    def _receipt_path(self, submission: Submission) -> Path:
        identity = [submission.draft_id, submission.revision, submission.base_url,
                    submission.wire["sha256"]]
        key = hashlib.sha256(canonical_bytes(identity)).hexdigest()
        return self.path.parent / "delivery-receipts" / (key + ".json")

    def accepted_submission(self, submission: Submission) -> Submission | None:
        record = DeliveryStore(self._receipt_path(submission)).load()
        if record and record[1] and (
            record[0].draft_id, record[0].revision, record[0].base_url, record[0].wire["sha256"]
        ) == (submission.draft_id, submission.revision, submission.base_url, submission.wire["sha256"]):
            return record[0]
        return None

    def withdraw(self, submission: Submission) -> None:
        """Forget a message that the server certainly never got; its content stays in the draft."""
        with self._locked():
            if self.load() != (submission, False):
                raise ValueError("Pending submission changed")
            self.path.unlink()

    def archive(self, submission: Submission) -> None:
        with self._locked():
            self._archive_locked(submission)

    def _archive_locked(self, submission: Submission) -> None:
        existing = self.load()
        if existing is None or existing[0] != submission:
            raise ValueError("Pending submission changed")
        self._move_to_archive(submission.wire["idempotency_key"])

    def archive_unreadable(self) -> None:
        """Set aside a record that this program cannot read; only the person decides that."""
        with self._locked():
            self._move_to_archive(f"unreadable-{uuid4().hex}")

    def _move_to_archive(self, name: str) -> None:
        destination = self.path.parent / "delivery-archive" / (name + ".json")
        destination.parent.mkdir(parents=True, exist_ok=True)
        os.replace(self.path, destination)

    def _locked(self):
        return exclusive_file_lock(self.path.with_suffix(".lock"))
