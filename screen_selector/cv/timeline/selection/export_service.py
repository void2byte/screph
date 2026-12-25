from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from PySide6.QtCore import QCoreApplication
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
    feedback_level: str = "info"

    @property
    def cancelled(self) -> bool:
        return not self.success and not self.status_message and not self.event_name


class TimelineSelectionTransferService:
    def build_empty_export_result(
        self,
        target_label: str | None = None,
    ) -> TimelineSelectionTransferResult:
        resolved_target = target_label or QCoreApplication.translate(
            "TimelineSelectionTransferService",
            "экспорта",
        )
        return TimelineSelectionTransferResult(
            success=False,
            status_message=QCoreApplication.translate(
                "TimelineSelectionTransferService",
                "Нет интервалов для {target}.",
            ).format(target=resolved_target),
            feedback_level="warning",
        )

    def build_cancelled_result(self, action_label: str) -> TimelineSelectionTransferResult:
        return TimelineSelectionTransferResult(
            success=False,
            status_message=QCoreApplication.translate(
                "TimelineSelectionTransferService",
                "{action} отменён.",
            ).format(action=action_label),
            feedback_level="warning",
        )

    def build_error_result(
        self,
        action_label: str,
        exc: Exception,
    ) -> TimelineSelectionTransferResult:
        return TimelineSelectionTransferResult(
            success=False,
            status_message=QCoreApplication.translate(
                "TimelineSelectionTransferService",
                "Не удалось выполнить '{action}': {error}",
            ).format(action=action_label, error=exc),
            feedback_level="error",
        )

    def export_manifest(
        self,
        host: QWidget,
        snapshot: TimelineSelectionSnapshot,
        context: Mapping[str, object] | None = None,
    ) -> TimelineSelectionTransferResult | None:
        action_label = QCoreApplication.translate(
            "TimelineSelectionTransferService",
            "Экспорт manifest",
        )
        try:
            file_path, _ = QFileDialog.getSaveFileName(
                host,
                QCoreApplication.translate(
                    "TimelineSelectionTransferService",
                    "Сохранить manifest интервалов",
                ),
                str(Path.cwd() / "timeline_selection_manifest.json"),
                QCoreApplication.translate(
                    "TimelineSelectionTransferService",
                    "JSON Files (*.json)",
                ),
            )
            if not file_path:
                return self.build_cancelled_result(action_label)
            target_path = save_timeline_selection_manifest(
                snapshot,
                path=Path(file_path),
                context=context,
            )
            return TimelineSelectionTransferResult(
                path=target_path,
                status_message=QCoreApplication.translate(
                    "TimelineSelectionTransferService",
                    "Manifest сохранён: {name}",
                ).format(name=target_path.name),
                event_name="interval_selection_manifest_exported",
                event_payload={"path": str(target_path)},
            )
        except Exception as exc:
            return self.build_error_result(action_label, exc)

    def export_otio_like(
        self,
        host: QWidget,
        snapshot: TimelineSelectionSnapshot,
        context: Mapping[str, object] | None = None,
    ) -> TimelineSelectionTransferResult | None:
        action_label = QCoreApplication.translate(
            "TimelineSelectionTransferService",
            "Экспорт OTIO-like",
        )
        try:
            file_path, _ = QFileDialog.getSaveFileName(
                host,
                QCoreApplication.translate(
                    "TimelineSelectionTransferService",
                    "Сохранить OTIO-like экспорт интервалов",
                ),
                str(Path.cwd() / "timeline_selection_otio_like.json"),
                QCoreApplication.translate(
                    "TimelineSelectionTransferService",
                    "JSON Files (*.json)",
                ),
            )
            if not file_path:
                return self.build_cancelled_result(action_label)
            target_path = save_selection_snapshot_as_otio_like(
                snapshot,
                path=Path(file_path),
                context=context,
            )
            return TimelineSelectionTransferResult(
                path=target_path,
                status_message=QCoreApplication.translate(
                    "TimelineSelectionTransferService",
                    "OTIO-like экспорт сохранён: {name}",
                ).format(name=target_path.name),
                event_name="interval_selection_otio_like_exported",
                event_payload={"path": str(target_path)},
            )
        except Exception as exc:
            return self.build_error_result(action_label, exc)

    def import_manifest(
        self,
        host: QWidget,
    ) -> TimelineSelectionTransferResult | None:
        action_label = QCoreApplication.translate(
            "TimelineSelectionTransferService",
            "Импорт manifest",
        )
        try:
            file_path, _ = QFileDialog.getOpenFileName(
                host,
                QCoreApplication.translate(
                    "TimelineSelectionTransferService",
                    "Открыть manifest интервалов",
                ),
                str(Path.cwd()),
                QCoreApplication.translate(
                    "TimelineSelectionTransferService",
                    "JSON Files (*.json)",
                ),
            )
            if not file_path:
                return self.build_cancelled_result(action_label)
            target_path = Path(file_path)
            snapshot = load_timeline_selection_manifest(target_path)
            return TimelineSelectionTransferResult(
                path=target_path,
                snapshot=snapshot,
                status_message=QCoreApplication.translate(
                    "TimelineSelectionTransferService",
                    "Manifest загружен: {name}",
                ).format(name=target_path.name),
                event_name="interval_selection_manifest_imported",
                event_payload={"path": str(target_path)},
            )
        except Exception as exc:
            return self.build_error_result(action_label, exc)

    def import_otio_like(
        self,
        host: QWidget,
    ) -> TimelineSelectionTransferResult | None:
        action_label = QCoreApplication.translate(
            "TimelineSelectionTransferService",
            "Импорт OTIO-like",
        )
        try:
            file_path, _ = QFileDialog.getOpenFileName(
                host,
                QCoreApplication.translate(
                    "TimelineSelectionTransferService",
                    "Открыть OTIO-like экспорт интервалов",
                ),
                str(Path.cwd()),
                QCoreApplication.translate(
                    "TimelineSelectionTransferService",
                    "JSON Files (*.json)",
                ),
            )
            if not file_path:
                return self.build_cancelled_result(action_label)
            target_path = Path(file_path)
            manifest = load_otio_like_as_selection_manifest(target_path)
            snapshot = snapshot_from_mapping(manifest.get("timeline_selection"))
            return TimelineSelectionTransferResult(
                path=target_path,
                snapshot=snapshot,
                status_message=QCoreApplication.translate(
                    "TimelineSelectionTransferService",
                    "OTIO-like импорт загружен: {name}",
                ).format(name=target_path.name),
                event_name="interval_selection_otio_like_imported",
                event_payload={"path": str(target_path)},
            )
        except Exception as exc:
            return self.build_error_result(action_label, exc)
