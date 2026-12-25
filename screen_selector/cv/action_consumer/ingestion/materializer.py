"""Materialize action-frame references into durable action_cv input artifacts."""

from __future__ import annotations

import shutil
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal, Protocol

from ..domain.manifests import ActionCvArtifactLayout
from ..domain.models import ActionBundle, ActionCvDiagnostic, ActionImageRef

FrameMaterializationStatus = Literal[
    "copied",
    "saved_live_frame",
    "already_materialized",
    "would_copy",
    "would_save_live_frame",
    "requires_live_frame",
    "live_frame_missing",
    "missing_path",
    "save_failed",
]


class LiveFrameProvider(Protocol):
    def get_frame(self, frame_index: int) -> Any | None:
        """Return a live frame object for `frame_index`, usually a QPixmap."""


@dataclass(frozen=True)
class FrameMaterializationRecord:
    action_id: str
    event_id: str
    frame_id: str
    frame_index: int
    phase: str
    status: FrameMaterializationStatus
    source_path: str = ""
    materialized_path: str = ""
    diagnostic: ActionCvDiagnostic | None = None

    @property
    def is_materialized(self) -> bool:
        return self.status in {
            "copied",
            "saved_live_frame",
            "already_materialized",
            "would_copy",
            "would_save_live_frame",
        }

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "action_id": self.action_id,
            "event_id": self.event_id,
            "frame_id": self.frame_id,
            "frame_index": self.frame_index,
            "phase": self.phase,
            "status": self.status,
        }
        if self.source_path:
            payload["source_path"] = self.source_path
        if self.materialized_path:
            payload["materialized_path"] = self.materialized_path
        if self.diagnostic is not None:
            payload["diagnostic"] = self.diagnostic.to_dict()
        return payload


@dataclass(frozen=True)
class MaterializedActionBundle:
    bundle: ActionBundle
    records: tuple[FrameMaterializationRecord, ...]
    diagnostics: tuple[ActionCvDiagnostic, ...]


@dataclass(frozen=True)
class FrameMaterializer:
    session_dir: Path
    layout: ActionCvArtifactLayout
    frame_provider: LiveFrameProvider | None = None
    image_format: str = "PNG"
    overwrite: bool = False
    dry_run: bool = False

    def materialize_bundle(self, bundle: ActionBundle) -> MaterializedActionBundle:
        records: list[FrameMaterializationRecord] = []
        diagnostics: list[ActionCvDiagnostic] = []
        updated_frames: list[ActionImageRef] = []

        for frame in bundle.frames:
            updated_frame, record = self._materialize_frame(bundle.action_id, frame)
            updated_frames.append(updated_frame)
            records.append(record)
            if record.diagnostic is not None:
                diagnostics.append(record.diagnostic)

        updated_bundle = replace(
            bundle,
            frames=tuple(updated_frames),
            diagnostics=tuple(
                (
                    *_without_resolved_materialization_warnings(
                        bundle.diagnostics,
                        records,
                    ),
                    *diagnostics,
                )
            ),
        )
        return MaterializedActionBundle(
            bundle=updated_bundle,
            records=tuple(records),
            diagnostics=tuple(diagnostics),
        )

    def _materialize_frame(
        self,
        action_id: str,
        frame: ActionImageRef,
    ) -> tuple[ActionImageRef, FrameMaterializationRecord]:
        raw_path = frame.path.strip()
        if raw_path:
            source_path = _resolve_path(self.session_dir, raw_path)
            return self._materialize_disk_frame(action_id, frame, source_path)
        return self._materialize_live_frame(action_id, frame)

    def _materialize_disk_frame(
        self,
        action_id: str,
        frame: ActionImageRef,
        source_path: Path,
    ) -> tuple[ActionImageRef, FrameMaterializationRecord]:
        target_path = self._target_path(action_id, frame, source_path.suffix or ".png")
        source_text = str(source_path)
        target_text = _relative_path(target_path, self.layout.root)

        if not source_path.exists():
            diagnostic = ActionCvDiagnostic(
                code="frame_path_missing",
                message="Frame path is recorded but the image file does not exist.",
                severity="error",
                action_id=action_id,
                event_id=frame.event_id,
                frame_id=frame.frame_id,
                details={"path": source_text, "phase": frame.phase},
            )
            return frame, self._record(
                action_id,
                frame,
                "missing_path",
                source_path=source_text,
                materialized_path=target_text,
                diagnostic=diagnostic,
            )

        if self.dry_run:
            updated = _with_materialized_path(
                frame,
                target_text,
                original_path=raw_or_relative(source_path, self.session_dir),
                materialized_from="disk_path",
            )
            return updated, self._record(
                action_id,
                frame,
                "would_copy",
                source_path=source_text,
                materialized_path=target_text,
            )

        target_path.parent.mkdir(parents=True, exist_ok=True)
        if target_path.exists() and not self.overwrite:
            status: FrameMaterializationStatus = "already_materialized"
        else:
            shutil.copy2(source_path, target_path)
            status = "copied"

        updated = _with_materialized_path(
            frame,
            target_text,
            original_path=raw_or_relative(source_path, self.session_dir),
            materialized_from="disk_path",
        )
        return updated, self._record(
            action_id,
            frame,
            status,
            source_path=source_text,
            materialized_path=target_text,
        )

    def _materialize_live_frame(
        self,
        action_id: str,
        frame: ActionImageRef,
    ) -> tuple[ActionImageRef, FrameMaterializationRecord]:
        target_path = self._target_path(action_id, frame, ".png")
        target_text = _relative_path(target_path, self.layout.root)

        if self.frame_provider is None:
            severity = "warning" if self.dry_run else "error"
            diagnostic = ActionCvDiagnostic(
                code="frame_materialization_requires_live_frame",
                message=(
                    "Frame has no durable path and requires an in-process live "
                    "FrameManager for materialization."
                ),
                severity=severity,
                action_id=action_id,
                event_id=frame.event_id,
                frame_id=frame.frame_id,
                details={"phase": frame.phase, "storage_mode": frame.storage_mode},
            )
            return frame, self._record(
                action_id,
                frame,
                "requires_live_frame",
                materialized_path=target_text,
                diagnostic=diagnostic,
            )

        live_frame = self.frame_provider.get_frame(frame.frame_index)
        if live_frame is None:
            diagnostic = ActionCvDiagnostic(
                code="live_frame_missing",
                message="Live frame provider did not return a frame for this index.",
                severity="error",
                action_id=action_id,
                event_id=frame.event_id,
                frame_id=frame.frame_id,
                details={"frame_index": frame.frame_index, "phase": frame.phase},
            )
            return frame, self._record(
                action_id,
                frame,
                "live_frame_missing",
                materialized_path=target_text,
                diagnostic=diagnostic,
            )

        if self.dry_run:
            updated = _with_materialized_path(
                frame,
                target_text,
                original_path="",
                materialized_from="live_frame",
            )
            return updated, self._record(
                action_id,
                frame,
                "would_save_live_frame",
                materialized_path=target_text,
            )

        target_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            _save_live_frame(live_frame, target_path, self.image_format)
        except Exception as exc:
            diagnostic = ActionCvDiagnostic(
                code="live_frame_save_failed",
                message=f"Failed to save live frame: {exc}",
                severity="error",
                action_id=action_id,
                event_id=frame.event_id,
                frame_id=frame.frame_id,
                details={"path": str(target_path), "phase": frame.phase},
            )
            return frame, self._record(
                action_id,
                frame,
                "save_failed",
                materialized_path=target_text,
                diagnostic=diagnostic,
            )

        updated = _with_materialized_path(
            frame,
            target_text,
            original_path="",
            materialized_from="live_frame",
        )
        return updated, self._record(
            action_id,
            frame,
            "saved_live_frame",
            materialized_path=target_text,
        )

    def _target_path(self, action_id: str, frame: ActionImageRef, suffix: str) -> Path:
        normalized_suffix = suffix if suffix.startswith(".") else f".{suffix}"
        return self.layout.materialized_frame_path(
            action_id=action_id,
            phase=frame.phase,
            frame_id=frame.frame_id,
            frame_index=frame.frame_index,
            extension=normalized_suffix.lower(),
        )

    @staticmethod
    def _record(
        action_id: str,
        frame: ActionImageRef,
        status: FrameMaterializationStatus,
        *,
        source_path: str = "",
        materialized_path: str = "",
        diagnostic: ActionCvDiagnostic | None = None,
    ) -> FrameMaterializationRecord:
        return FrameMaterializationRecord(
            action_id=action_id,
            event_id=frame.event_id,
            frame_id=frame.frame_id,
            frame_index=frame.frame_index,
            phase=frame.phase,
            status=status,
            source_path=source_path,
            materialized_path=materialized_path,
            diagnostic=diagnostic,
        )


def _with_materialized_path(
    frame: ActionImageRef,
    path: str,
    *,
    original_path: str,
    materialized_from: str,
) -> ActionImageRef:
    extra = dict(frame.extra)
    if original_path:
        extra["original_path"] = original_path
    extra["materialized_from"] = materialized_from
    return replace(frame, path=path, extra=extra)


def _without_resolved_materialization_warnings(
    diagnostics: tuple[ActionCvDiagnostic, ...],
    records: list[FrameMaterializationRecord],
) -> tuple[ActionCvDiagnostic, ...]:
    resolved_frame_ids = {
        record.frame_id for record in records if record.is_materialized
    }
    if not resolved_frame_ids:
        return diagnostics
    return tuple(
        diagnostic
        for diagnostic in diagnostics
        if not (
            diagnostic.code == "frame_not_materialized"
            and diagnostic.frame_id in resolved_frame_ids
        )
    )


def _resolve_path(root: Path, raw_path: str) -> Path:
    path = Path(raw_path)
    return path if path.is_absolute() else root / path


def _relative_path(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def raw_or_relative(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)
def _save_live_frame(frame: Any, path: Path, image_format: str) -> None:
    if isinstance(frame, bytes):
        path.write_bytes(frame)
        return
    save = getattr(frame, "save", None)
    if callable(save):
        ok = save(str(path), image_format)
        if ok is False:
            raise RuntimeError("frame.save returned False")
        return
    to_image = getattr(frame, "toImage", None)
    if callable(to_image):
        image = to_image()
        save_image = getattr(image, "save", None)
        if callable(save_image):
            ok = save_image(str(path), image_format)
            if ok is False:
                raise RuntimeError("image.save returned False")
            return
    raise TypeError("live frame object does not support save(path, format)")
