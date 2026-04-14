from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from PySide6.QtWidgets import QFileDialog, QWidget

from ..interchange import (
    load_otio_like_as_selection_manifest,
    save_selection_snapshot_as_otio_like,
)
from .models import TimelineSelectionSnapshot
from .persistence import (
    load_timeline_selection_manifest,
    save_timeline_selection_manifest,
    snapshot_from_mapping,
)


@dataclass(frozen=True, slots=True)
class TimelineSelectionTransferResult:
    path: Path | None = None
    snapshot: TimelineSelectionSnapshot | None = None
    status_message: str = ""
    event_name: str = ""
    event_payload: dict[str, Any] | None = None
    success: bool = True

    @property
    def cancelled(self) -> bool:
        return not self.success and not self.status_message and not self.event_name


class TimelineSelectionTransferService:
    def build_empty_export_result(self) -> TimelineSelectionTransferResult:
        return TimelineSelectionTransferResult(
            success=False,
            status_message="Нет selection для экспорта",
        )

    def export_manifest(
        self,
        host: QWidget,
        snapshot: TimelineSelectionSnapshot,
        context: Mapping[str, object] | None = None,
    ) -> TimelineSelectionTransferResult | None:
        file_path, _ = QFileDialog.getSaveFileName(
            host,
            "Сохранить selection manifest",
            str(Path.cwd() / "timeline_selection_manifest.json"),
            "JSON Files (*.json)",
        )
        if not file_path:
            return None
        target_path = save_timeline_selection_manifest(
            snapshot,
            path=Path(file_path),
            context=context,
        )
        return TimelineSelectionTransferResult(
            path=target_path,
            status_message="Selection manifest сохранён",
            event_name="interval_selection_manifest_exported",
            event_payload={"path": str(target_path)},
        )

    def export_otio_like(
        self,
        host: QWidget,
        snapshot: TimelineSelectionSnapshot,
        context: Mapping[str, object] | None = None,
    ) -> TimelineSelectionTransferResult | None:
        file_path, _ = QFileDialog.getSaveFileName(
            host,
            "Сохранить OTIO-like selection export",
            str(Path.cwd() / "timeline_selection_otio_like.json"),
            "JSON Files (*.json)",
        )
        if not file_path:
            return None
        target_path = save_selection_snapshot_as_otio_like(
            snapshot,
            path=Path(file_path),
            context=context,
        )
        return TimelineSelectionTransferResult(
            path=target_path,
            status_message="OTIO-like selection export сохранён",
            event_name="interval_selection_otio_like_exported",
            event_payload={"path": str(target_path)},
        )

    def import_manifest(
        self,
        host: QWidget,
    ) -> TimelineSelectionTransferResult | None:
        file_path, _ = QFileDialog.getOpenFileName(
            host,
            "Открыть selection manifest",
            str(Path.cwd()),
            "JSON Files (*.json)",
        )
        if not file_path:
            return None
        target_path = Path(file_path)
        snapshot = load_timeline_selection_manifest(target_path)
        return TimelineSelectionTransferResult(
            path=target_path,
            snapshot=snapshot,
            status_message="Selection manifest загружен",
            event_name="interval_selection_manifest_imported",
            event_payload={"path": str(target_path)},
        )

    def import_otio_like(
        self,
        host: QWidget,
    ) -> TimelineSelectionTransferResult | None:
        file_path, _ = QFileDialog.getOpenFileName(
            host,
            "Открыть OTIO-like selection export",
            str(Path.cwd()),
            "JSON Files (*.json)",
        )
        if not file_path:
            return None
        target_path = Path(file_path)
        manifest = load_otio_like_as_selection_manifest(target_path)
        snapshot = snapshot_from_mapping(manifest.get("timeline_selection"))
        return TimelineSelectionTransferResult(
            path=target_path,
            snapshot=snapshot,
            status_message="OTIO-like selection export загружен",
            event_name="interval_selection_otio_like_imported",
            event_payload={"path": str(target_path)},
        )
