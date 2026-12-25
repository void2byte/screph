from __future__ import annotations

import json
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Iterable, Iterator

from .contracts import (
    AgentIdeActionRecord,
    AgentIdeActionRequest,
    AgentIdeActionResolution,
    validate_bounded_id,
)


class AgentIdeActionRequestStore:
    """Durable, session-scoped broker for agent-to-host requests.

    The broker never executes a Screph action. It only persists typed requests
    and terminal resolutions. The main application and Agent must still
    apply their normal preview, permission, and confirmation policies.
    """

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)
        self.records_dir = self.root / "records"
        self.locks_dir = self.root / "locks"

    def _ensure_dirs(self) -> None:
        self.records_dir.mkdir(parents=True, exist_ok=True)
        self.locks_dir.mkdir(parents=True, exist_ok=True)

    def _record_path(self, request_id: str) -> Path:
        validated = validate_bounded_id(request_id, field_name="request_id")
        return self.records_dir / f"{validated}.json"

    @staticmethod
    def _write_json_atomic(path: Path, payload: dict[str, object]) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary_text = tempfile.mkstemp(
            prefix=f".{path.name}.",
            suffix=".tmp",
            dir=str(path.parent),
        )
        temporary = Path(temporary_text)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                json.dump(payload, stream, ensure_ascii=False, indent=2, allow_nan=False)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
            return path
        except Exception:
            temporary.unlink(missing_ok=True)
            raise

    @contextmanager
    def _exclusive_record(self, request_id: str) -> Iterator[None]:
        self._ensure_dirs()
        validated = validate_bounded_id(request_id, field_name="request_id")
        lock_path = self.locks_dir / f"{validated}.lock"
        try:
            descriptor = os.open(
                lock_path,
                os.O_CREAT | os.O_EXCL | os.O_WRONLY,
            )
        except FileExistsError as exc:
            raise RuntimeError(f"action request is busy: {request_id}") from exc
        try:
            os.close(descriptor)
            yield
        finally:
            lock_path.unlink(missing_ok=True)

    def submit(self, request: AgentIdeActionRequest) -> AgentIdeActionRecord:
        normalized = AgentIdeActionRequest.from_dict(request.as_dict())
        path = self._record_path(normalized.request_id)
        with self._exclusive_record(normalized.request_id):
            if path.exists():
                existing = self.get(normalized.request_id)
                if existing.request == normalized:
                    return existing
                raise ValueError(
                    f"action request identity already exists: {normalized.request_id}"
                )
            record = AgentIdeActionRecord(request=normalized)
            self._write_json_atomic(path, record.as_dict())
            return record

    def get(self, request_id: str) -> AgentIdeActionRecord:
        path = self._record_path(request_id)
        if not path.is_file():
            raise FileNotFoundError(f"action request not found: {request_id}")
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("action record must be an object")
        return AgentIdeActionRecord.from_dict(payload)

    def list_records(
        self,
        *,
        statuses: Iterable[str] | None = None,
        targets: Iterable[str] | None = None,
        session_id: str | None = None,
        conversation_id: str | None = None,
    ) -> list[AgentIdeActionRecord]:
        if not self.records_dir.is_dir():
            return []
        allowed_statuses = {str(value).strip().lower() for value in statuses or ()}
        allowed_targets = {str(value).strip().lower() for value in targets or ()}
        records: list[AgentIdeActionRecord] = []
        for path in sorted(self.records_dir.glob("*.json")):
            try:
                record = AgentIdeActionRecord.from_dict(
                    json.loads(path.read_text(encoding="utf-8"))
                )
            except Exception:
                continue
            request = record.request
            if allowed_statuses and record.status not in allowed_statuses:
                continue
            if allowed_targets and request.target not in allowed_targets:
                continue
            if session_id and request.session_id != str(session_id):
                continue
            if conversation_id and request.conversation_id != str(conversation_id):
                continue
            records.append(record)
        records.sort(key=lambda item: (item.request.created_at, item.request.request_id))
        return records

    def resolve(
        self,
        resolution: AgentIdeActionResolution,
    ) -> AgentIdeActionRecord:
        normalized = AgentIdeActionResolution.from_dict(resolution.as_dict())
        path = self._record_path(normalized.request_id)
        with self._exclusive_record(normalized.request_id):
            if not path.is_file():
                raise FileNotFoundError(
                    f"action request not found: {normalized.request_id}"
                )
            record = self.get(normalized.request_id)
            if record.status != "pending":
                if record.resolution == normalized:
                    return record
                raise ValueError(
                    f"action request is already terminal: {normalized.request_id}"
                )
            resolved = AgentIdeActionRecord(
                request=record.request,
                status=normalized.status,
                resolution=normalized,
            )
            self._write_json_atomic(path, resolved.as_dict())
            return resolved
