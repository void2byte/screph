from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class FeatureLifecycleResult:
    operation: str
    subject_kind: str
    subject_id: str
    ok: bool
    status: str
    removed_relation_ids: tuple[str, ...] = ()
    removed_match_ids: tuple[str, ...] = ()
    error: str = ""
    recorded_at: str = field(default_factory=_utc_now_iso)

    def __bool__(self) -> bool:
        return self.ok

    def as_dict(self) -> dict[str, object]:
        return {
            "operation": self.operation,
            "subject_kind": self.subject_kind,
            "subject_id": self.subject_id,
            "ok": self.ok,
            "status": self.status,
            "removed_relation_ids": list(self.removed_relation_ids),
            "removed_match_ids": list(self.removed_match_ids),
            "error": self.error,
            "recorded_at": self.recorded_at,
        }
