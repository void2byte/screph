"""Frame materialization checks for action CV ingestion."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from ..domain.models import ActionCvDiagnostic, ActionImageRef

FrameResolutionStatus = Literal["durable_path", "missing_path", "not_materialized"]


@dataclass(frozen=True)
class FrameResolution:
    image_ref: ActionImageRef
    status: FrameResolutionStatus
    path: Path | None = None
    diagnostic: ActionCvDiagnostic | None = None

    @property
    def is_usable_offline(self) -> bool:
        return self.status == "durable_path" and self.path is not None


class FrameResolver(Protocol):
    def resolve(self, image_ref: ActionImageRef) -> FrameResolution:
        """Resolve an action image reference to an offline-usable frame path."""


@dataclass(frozen=True)
class FilesystemFrameResolver:
    root: Path

    def resolve(self, image_ref: ActionImageRef) -> FrameResolution:
        raw_path = image_ref.path.strip()
        if not raw_path:
            return FrameResolution(
                image_ref=image_ref,
                status="not_materialized",
                diagnostic=ActionCvDiagnostic(
                    code="frame_not_materialized",
                    message=(
                        "Frame has no durable image path; offline CV needs "
                        "a materialized frame path."
                    ),
                    severity="warning",
                    frame_id=image_ref.frame_id,
                    event_id=image_ref.event_id,
                    details={
                        "phase": image_ref.phase,
                        "storage_mode": image_ref.storage_mode,
                    },
                ),
            )
        path = Path(raw_path)
        if not path.is_absolute():
            path = self.root / path
        if path.exists():
            return FrameResolution(
                image_ref=image_ref,
                status="durable_path",
                path=path,
            )
        return FrameResolution(
            image_ref=image_ref,
            status="missing_path",
            path=path,
            diagnostic=ActionCvDiagnostic(
                code="frame_path_missing",
                message="Frame path is recorded but the image file does not exist.",
                severity="error",
                frame_id=image_ref.frame_id,
                event_id=image_ref.event_id,
                details={"path": str(path), "phase": image_ref.phase},
            ),
        )
