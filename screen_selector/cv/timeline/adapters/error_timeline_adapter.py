from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from ..integration.validation import TimelineRuntimeValidationReport


class TimelineInitializationErrorWidget(QWidget):
    ready_state_changed = Signal(bool)
    error_occurred = Signal(str)
    status_message_changed = Signal(str)

    def __init__(
        self,
        report: TimelineRuntimeValidationReport,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._report = report

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        title = QLabel(self.tr("Advanced timeline is unavailable"), self)
        detail = QLabel(report.summary, self)
        detail.setWordWrap(True)
        details = QLabel(report.details_text(), self)
        details.setWordWrap(True)
        details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        layout.addWidget(title)
        layout.addWidget(detail)
        layout.addWidget(details)
        layout.addStretch(1)

    def emit_startup_feedback(self) -> None:
        self.ready_state_changed.emit(False)
        self.error_occurred.emit(self._report.summary)
        self.status_message_changed.emit(self._report.summary)

    @property
    def validation_report(self) -> TimelineRuntimeValidationReport:
        return self._report

    def timeline_widget(self) -> QWidget:
        return self

    def controls_widget(self) -> QWidget | None:
        return None

    def retranslate_ui(self) -> None:
        return None

    def update_timeline(self, current_frame: int, total_frames: int) -> None:
        del current_frame, total_frames

    def update_timeline_position(self, frame_index: int) -> None:
        del frame_index

    def set_source_type(self, source_type: str) -> None:
        del source_type

    def set_recording_state(self, state: str) -> None:
        del state

    def set_playback_state(self, state: str) -> None:
        del state

    def set_playback_speed(self, speed: float) -> None:
        del speed

    def set_loop_enabled(self, enabled: bool) -> None:
        del enabled

    def get_interval_selection_snapshot(self):
        return None

    def apply_interval_selection_snapshot(self, snapshot) -> None:
        del snapshot


class ErrorTimelineAdapter:
    def __init__(
        self,
        host: QWidget,
        report: TimelineRuntimeValidationReport,
    ) -> None:
        self._widget = TimelineInitializationErrorWidget(report, parent=host)

    @property
    def validation_report(self) -> TimelineRuntimeValidationReport:
        return self._widget.validation_report

    def widget(self) -> QWidget:
        return self._widget

    def bind(self) -> None:
        self._widget.emit_startup_feedback()

    def unbind(self) -> None:
        return None

    def sync_from_backend(self) -> None:
        return None

    def cleanup(self) -> None:
        self._widget.setParent(None)
        self._widget.deleteLater()
