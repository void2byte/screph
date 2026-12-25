from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .manifests import utc_now


INDUSTRIAL_CV_COLLECTION_SCHEMA = "industrial-cv-collection.v1"
INDUSTRIAL_COLLECTION_LABEL_TRUST = {"unreviewed", "reviewed"}


@dataclass(frozen=True)
class IndustrialCollectionManifest:
    session_id: str
    samples: tuple[dict[str, Any], ...]
    created_at: str = field(default_factory=utc_now)
    metadata: dict[str, Any] = field(default_factory=dict)
    schema_version: str = INDUSTRIAL_CV_COLLECTION_SCHEMA
    training_performed_by_screph: bool = False

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "IndustrialCollectionManifest":
        if not isinstance(payload, dict):
            raise ValueError("Industrial collection manifest must be an object.")
        schema_version = str(payload.get("schema_version") or "")
        if schema_version != INDUSTRIAL_CV_COLLECTION_SCHEMA:
            raise ValueError(
                "Industrial collection manifest has an unsupported schema_version."
            )
        if payload.get("training_performed_by_screph") is not False:
            raise ValueError(
                "Industrial collection manifest must not mark training_performed_by_screph."
            )
        return cls(
            session_id=str(payload.get("session_id") or ""),
            samples=tuple(
                dict(item)
                for item in payload.get("samples", []) or []
                if isinstance(item, dict)
            ),
            created_at=str(payload.get("created_at") or ""),
            metadata=dict(payload.get("metadata", {}) or {}),
        )

    def to_dict(self) -> dict[str, Any]:
        samples = [dict(item) for item in self.samples]
        return {
            "schema_version": self.schema_version,
            "session_id": self.session_id,
            "created_at": self.created_at,
            "sample": dict(samples[0]) if samples else {},
            "samples": samples,
            "metadata": dict(self.metadata or {}),
            "training_performed_by_screph": False,
        }
