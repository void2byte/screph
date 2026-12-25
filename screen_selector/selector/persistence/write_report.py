from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from project_core.storage import ArtifactRecord


@dataclass
class WriteReport:
    artifacts_written: List[Dict[str, Any]]
    warnings: List[Dict[str, Any]]
    errors: List[Dict[str, Any]]

    @classmethod
    def create(cls) -> "WriteReport":
        return cls(artifacts_written=[], warnings=[], errors=[])

    def add_artifact(
        self,
        kind: str,
        record: Optional[ArtifactRecord] = None,
        *,
        artifact_ref: str = "",
        path: str = "",
        role: str = "",
        mime: str = "",
        sha256: str = "",
    ) -> None:
        ref = str(artifact_ref or getattr(record, "artifact_ref", "") or "")
        if not ref:
            return
        payload: Dict[str, Any] = {
            "kind": str(kind or "artifact"),
            "ref": ref,
            "artifact_ref": ref,
            "path": str(path or ""),
            "role": str(role or ""),
            "mime": str(mime or getattr(record, "media_type", "") or ""),
            "sha256": str(
                sha256 or getattr(record, "content_sha256", "") or ""
            ).removeprefix("sha256:"),
        }
        self.artifacts_written.append(
            {key: value for key, value in payload.items() if value}
        )

    def warn(self, message: str, **context: Any) -> None:
        self.warnings.append(
            {
                "message": str(message or ""),
                **{
                    key: value
                    for key, value in context.items()
                    if value not in ("", None)
                },
            }
        )

    def error(self, message: str, **context: Any) -> None:
        self.errors.append(
            {
                "message": str(message or ""),
                **{
                    key: value
                    for key, value in context.items()
                    if value not in ("", None)
                },
            }
        )

    def to_dict(self) -> Dict[str, Any]:
        status = "ok"
        if self.errors:
            status = "failed" if not self.artifacts_written else "partial"
        elif self.warnings:
            status = "partial"
        return {
            "status": status,
            "artifacts_written": list(self.artifacts_written),
            "warnings": list(self.warnings),
            "errors": list(self.errors),
        }
