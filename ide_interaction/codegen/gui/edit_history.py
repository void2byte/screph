from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional


@dataclass
class PendingEdit:
    timestamp: str
    edit_message: str
    before_code: str
    file_path: Optional[str]


class EditHistory:
    def __init__(self, max_entries: int = 50):
        self._max_entries = max_entries
        self._entries: List[Dict[str, Any]] = []
        self._pending: Optional[PendingEdit] = None

    @property
    def entries(self) -> List[Dict[str, Any]]:
        return list(self._entries)

    def can_undo(self) -> bool:
        return len(self._entries) > 0

    def begin_edit(self, edit_message: str, before_code: str, file_path: Optional[str]) -> None:
        self._pending = PendingEdit(
            timestamp=datetime.now().isoformat(timespec="seconds"),
            edit_message=edit_message,
            before_code=before_code,
            file_path=file_path,
        )

    def cancel_pending(self) -> None:
        self._pending = None

    def commit_edit(self, after_code: str, validation_failed: bool = False) -> None:
        if self._pending is None:
            return

        self.record_edit(
            edit_message=self._pending.edit_message,
            before_code=self._pending.before_code,
            after_code=after_code,
            file_path=self._pending.file_path,
            before_exists=True,
            after_exists=True,
            validation_failed=validation_failed,
        )
        self._pending = None

    def record_edit(
        self,
        *,
        edit_message: str,
        before_code: str,
        after_code: str,
        file_path: Optional[str],
        before_exists: bool = True,
        after_exists: bool = True,
        validation_failed: bool = False,
        request_id: str = "",
        source: str = "",
    ) -> None:
        self._entries.append(
            {
                "timestamp": datetime.now().isoformat(timespec="seconds"),
                "edit_message": str(edit_message or ""),
                "file_path": file_path,
                "before_code": str(before_code or ""),
                "after_code": str(after_code or ""),
                "before_exists": bool(before_exists),
                "after_exists": bool(after_exists),
                "validation_failed": bool(validation_failed),
                "request_id": str(request_id or ""),
                "source": str(source or ""),
            }
        )
        if len(self._entries) > self._max_entries:
            self._entries = self._entries[-self._max_entries :]

    def replace_entries(self, entries: List[Dict[str, Any]]) -> None:
        normalized = [dict(entry) for entry in entries if isinstance(entry, dict)]
        self._entries = normalized[-self._max_entries :]
        self._pending = None

    def peek_last(self) -> Optional[Dict[str, Any]]:
        if not self._entries:
            return None
        return dict(self._entries[-1])

    def pop_last(self) -> Optional[Dict[str, Any]]:
        if not self._entries:
            return None
        return self._entries.pop()

    def truncate_to(self, index_exclusive: int) -> None:
        if index_exclusive < 0:
            self._entries = []
        else:
            self._entries = self._entries[:index_exclusive]

