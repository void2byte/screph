from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


UAV_CV_COLLECTION_SCHEMA = "uav-cv-collection.v1"
UAV_COLLECTION_LABEL_TRUST = {"unreviewed", "reviewed"}


@dataclass(frozen=True)
class UavCollectionManifest:
    session_id: str
    samples: tuple[dict[str, Any], ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)
    schema_version: str = UAV_CV_COLLECTION_SCHEMA
    training_performed_by_screph: bool = False

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "UavCollectionManifest":
        if not isinstance(payload, dict):
            raise ValueError("UAV collection manifest must be an object.")
        schema_version = str(payload.get("schema_version") or "")
        if schema_version != UAV_CV_COLLECTION_SCHEMA:
            raise ValueError("UAV collection manifest has an unsupported schema_version.")
        return cls(
            session_id=str(payload.get("session_id") or ""),
            samples=tuple(
                dict(item)
                for item in payload.get("samples", []) or []
                if isinstance(item, dict)
            ),
            metadata=dict(payload.get("metadata", {}) or {}),
            training_performed_by_screph=False,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "session_id": self.session_id,
            "samples": [dict(item) for item in self.samples],
            "metadata": dict(self.metadata or {}),
            "training_performed_by_screph": False,
        }

