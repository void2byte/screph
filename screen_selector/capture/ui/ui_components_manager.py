"""Composite UI manager for the capture panel."""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from screen_selector.cv.timeline.integration import (
    TimelineHostContext,
    TimelineImplementationFactory,
)
from screen_selector.shared.translation import TranslationManager

from .capture_export_panel import CaptureExportPanel
from .capture_preview_panel import CapturePreviewPanel
from .capture_source_panel import CaptureSourcePanel
from .capture_statistics_panel import CaptureStatisticsPanel
from .capture_timeline_record_bar import CaptureTimelineRecordBar
from .mode_catalog import combo_current_mode, populate_mode_combo, set_combo_mode

logger = logging.getLogger(__name__)

BUFFER_CAPABLE_MODES = {"ram_images"}
TOP_ROW_MAX_HEIGHT = 78
COMPACT_TOP_ROW_MAX_HEIGHT = 66
DEFAULT_SECTION_SPACING = 8
COMPACT_SECTION_SPACING = 4
DEFAULT_CONTROL_HEIGHT = 28
COMPACT_CONTROL_HEIGHT = 24


class UIComponentsManager(QObject):
    """Creates and updates capture UI blocks."""

    fps_changed = Signal(int)
    mode_changed = Signal(str)
    record_clicked = Signal()
    pause_clicked = Signal()
    stop_clicked = Signal()
    play_clicked = Signal()
    prev_frame_clicked = Signal()
    next_frame_clicked = Signal()
    first_frame_clicked = Signal()
    last_frame_clicked = Signal()
    timeline_changed = Signal(int)
    playback_speed_changed = Signal(float)
    loop_playback_toggled = Signal(bool)
    export_png_clicked = Signal()
    clear_frames_clicked = Signal()
    advanced_settings_clicked = Signal()
    buffer_settings_clicked = Signal()
    auto_save_toggled = Signal(bool)
    open_folder_clicked = Signal()
    source_type_changed = Signal(str)
    camera_index_changed = Signal(int)
    source_path_changed = Signal(str)
    stream_url_changed = Signal(str)
    backend_changed = Signal(str)
    auto_start_stream_changed = Signal(bool)
    open_source_requested = Signal(str, str)
    start_stream_requested = Signal()
    stop_stream_requested = Signal()
    clear_source_requested = Signal()

    def __init__(self, parent: QWidget, translation_manager: TranslationManager):
        super().__init__(parent)
        self.parent_widget = parent
        self.translation_manager = translation_manager
        self.preview_panel: Optional[CapturePreviewPanel] = None
        self.capture_bar: Optional[QWidget] = None
        self.capture_bar_adapter = None
        self.source_panel: Optional[CaptureSourcePanel] = None
        self.export_panel: Optional[CaptureExportPanel] = None
        self.statistics_panel: Optional[CaptureStatisticsPanel] = None
        self.settings_group: Optional[QGroupBox] = None
        self.fps_label_widget: Optional[QLabel] = None
        self.mode_label_widget: Optional[QLabel] = None
        self.fps_spinbox: Optional[QSpinBox] = None
        self.mode_combo: Optional[QComboBox] = None
        self.buffer_settings_btn: Optional[QPushButton] = None
        self.advanced_settings_btn: Optional[QPushButton] = None
        self._recording_state = "stopped"
        self._playback_state = "stopped"
        self._source_type = "screen"
        self._stream_active = False
        self._frame_count = 0
        self._timeline_selection_snapshot = None
        self._container: Optional[QWidget] = None
        self._main_layout: Optional[QVBoxLayout] = None
        self._top_row: Optional[QHBoxLayout] = None
        self._timeline_slot: Optional[QWidget] = None
        self._timeline_slot_layout: Optional[QVBoxLayout] = None
        self._controls_slot: Optional[QWidget] = None
        self._controls_slot_layout: Optional[QVBoxLayout] = None
        self._bottom_row: Optional[QHBoxLayout] = None
        self._timeline_runtime_feedback_message = ""
        self._compact_mode = False

    def setup_ui(self, layout: QHBoxLayout) -> None:
        self._create_panels()

        self._main_layout = QVBoxLayout()
        self._main_layout.setContentsMargins(0, 0, 0, 0)
        self._main_layout.setSpacing(DEFAULT_SECTION_SPACING)

        self._timeline_slot = QWidget()
        self._timeline_slot_layout = QVBoxLayout(self._timeline_slot)
        self._timeline_slot_layout.setContentsMargins(0, 0, 0, 0)
        self._timeline_slot_layout.setSpacing(0)
        self._main_layout.addWidget(self._timeline_slot)

        self._top_row = QHBoxLayout()
        self._top_row.setContentsMargins(0, 0, 0, 0)
        self._top_row.setSpacing(DEFAULT_SECTION_SPACING)
        self._top_row.addWidget(self.source_panel, 5)
        self._top_row.addWidget(self.settings_group, 3)

        self._controls_slot = QWidget()
        self._controls_slot_layout = QVBoxLayout(self._controls_slot)
        self._controls_slot_layout.setContentsMargins(0, 0, 0, 0)
        self._controls_slot_layout.setSpacing(0)
        self._top_row.addWidget(self._controls_slot, 4)
        self._mount_capture_bar_widgets()

        self._main_layout.addLayout(self._top_row)

        self._bottom_row = QHBoxLayout()
        self._bottom_row.setContentsMargins(0, 0, 0, 0)
        self._bottom_row.setSpacing(DEFAULT_SECTION_SPACING)
        self._bottom_row.addWidget(self.statistics_panel, 2)
        self._bottom_row.addWidget(self.export_panel, 1)
        self._main_layout.addLayout(self._bottom_row)

        self._container = QWidget()
        self._container.setLayout(self._main_layout)
        layout.addWidget(self._container)

        self._connect_signals()
        self._apply_size_constraints()
        self.retranslate_ui()
        self.translation_manager.register_widget(self)
        self._apply_compact_mode()
        self._update_ui_state()
        self._apply_timeline_runtime_feedback()

    def _create_panels(self) -> None:
        self.preview_panel = CapturePreviewPanel(
            self.translation_manager,
            self.parent_widget,
        )
        self.capture_bar_adapter = TimelineImplementationFactory().create_capture_timeline(
            self.parent_widget,
            self._build_timeline_context(),
        )
        self.capture_bar = self.capture_bar_adapter.widget()
        self.capture_bar_adapter.bind()
        self.source_panel = CaptureSourcePanel(
            self.translation_manager,
            self.parent_widget,
        )
        self.export_panel = CaptureExportPanel(
            self.translation_manager,
            self.parent_widget,
        )
        self.statistics_panel = CaptureStatisticsPanel(
            self.translation_manager,
            self.parent_widget,
        )
        self._create_settings_group()
        self._apply_timeline_runtime_feedback()

    def _clear_layout(self, target_layout: QVBoxLayout | None) -> None:
        if target_layout is None:
            return
        while target_layout.count():
            item = target_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)

    def _mount_capture_bar_widgets(self) -> None:
        self._clear_layout(self._timeline_slot_layout)
        self._clear_layout(self._controls_slot_layout)

        if self.capture_bar is None:
            if self._timeline_slot is not None:
                self._timeline_slot.setVisible(False)
            if self._controls_slot is not None:
                self._controls_slot.setVisible(False)
            return

        if isinstance(self.capture_bar, CaptureTimelineRecordBar):
            timeline_widget = self.capture_bar.timeline_widget()
            controls_widget = self.capture_bar.controls_widget()
        else:
            timeline_widget = self.capture_bar
            controls_widget = None

        if self._timeline_slot_layout is not None and timeline_widget is not None:
            self._timeline_slot_layout.addWidget(timeline_widget)
        if self._controls_slot_layout is not None and controls_widget is not None:
            self._controls_slot_layout.addWidget(controls_widget)

        if self._timeline_slot is not None:
            self._timeline_slot.setVisible(timeline_widget is not None)
        if self._controls_slot is not None:
            self._controls_slot.setVisible(controls_widget is not None)

    def _build_timeline_context(self) -> TimelineHostContext:
        controller = getattr(self.parent_widget, "controller", None)
        model = getattr(controller, "model", None)
        capture_settings = getattr(model, "capture_settings", None)
        source_settings = getattr(capture_settings, "source_settings", None)
        source_type = str(getattr(source_settings, "source_type", "screen") or "screen")
        return TimelineHostContext(
            host_id="screen-capture-ui",
            source_type=source_type,
            parent_widget=self.parent_widget,
            playback_backend=getattr(controller, "playback_controller", None),
            frame_source=model,
            settings_provider=capture_settings,
        )

    def _create_settings_group(self) -> None:
        self.settings_group = QGroupBox(self.parent_widget)
        layout = QHBoxLayout(self.settings_group)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        self.fps_label_widget = QLabel(self.settings_group)
        layout.addWidget(self.fps_label_widget)

        self.fps_spinbox = QSpinBox(self.settings_group)
        self.fps_spinbox.setRange(1, 60)
        self.fps_spinbox.setValue(4)
        self.fps_spinbox.setFixedWidth(70)
        self.fps_spinbox.setMaximumHeight(DEFAULT_CONTROL_HEIGHT)
        layout.addWidget(self.fps_spinbox)

        self.mode_label_widget = QLabel(self.settings_group)
        layout.addWidget(self.mode_label_widget)

        self.mode_combo = QComboBox(self.settings_group)
        self.mode_combo.setMinimumWidth(150)
        self.mode_combo.setMaximumHeight(DEFAULT_CONTROL_HEIGHT)
        layout.addWidget(self.mode_combo, 1)

        layout.addStretch(1)

        self.buffer_settings_btn = QPushButton(self.settings_group)
        self.buffer_settings_btn.setMaximumHeight(DEFAULT_CONTROL_HEIGHT)
        layout.addWidget(self.buffer_settings_btn)

        self.advanced_settings_btn = QPushButton(self.settings_group)
        self.advanced_settings_btn.setMaximumHeight(DEFAULT_CONTROL_HEIGHT)
        layout.addWidget(self.advanced_settings_btn)

    def _apply_size_constraints(self) -> None:
        max_height = (
            COMPACT_TOP_ROW_MAX_HEIGHT if self._compact_mode else TOP_ROW_MAX_HEIGHT
        )
        if self.source_panel:
            self.source_panel.setMaximumHeight(max_height)
        if self.settings_group:
            self.settings_group.setMaximumHeight(max_height)
        controls_group = getattr(self.capture_bar, "controls_group", None)
        if controls_group:
            controls_group.setMaximumHeight(max_height)

    def _connect_signals(self) -> None:
        self.fps_spinbox.valueChanged.connect(self.fps_changed.emit)
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        self.buffer_settings_btn.clicked.connect(self.buffer_settings_clicked.emit)
        self.advanced_settings_btn.clicked.connect(self.advanced_settings_clicked.emit)

        self._connect_capture_bar_signals()

        self.export_panel.export_png_clicked.connect(self.export_png_clicked.emit)
        self.export_panel.clear_frames_clicked.connect(self.clear_frames_clicked.emit)
        self.export_panel.auto_save_toggled.connect(self.auto_save_toggled.emit)

        self.statistics_panel.open_folder_clicked.connect(self.open_folder_clicked.emit)

        self.source_panel.source_type_changed.connect(self.source_type_changed.emit)
        self.source_panel.camera_index_changed.connect(self.camera_index_changed.emit)
        self.source_panel.source_path_changed.connect(self.source_path_changed.emit)
        self.source_panel.stream_url_changed.connect(self.stream_url_changed.emit)
        self.source_panel.backend_changed.connect(self.backend_changed.emit)
        self.source_panel.auto_start_stream_changed.connect(
            self.auto_start_stream_changed.emit
        )
        self.source_panel.open_source_requested.connect(self.open_source_requested.emit)
        self.source_panel.start_stream_requested.connect(self.start_stream_requested.emit)
        self.source_panel.stop_stream_requested.connect(self.stop_stream_requested.emit)
        self.source_panel.clear_source_requested.connect(self.clear_source_requested.emit)
        self.source_panel.preview_requested.connect(self.show_preview_window)

    def _connect_capture_bar_signals(self) -> None:
        self._connect_capture_bar_signal("record_clicked", self.record_clicked.emit)
        self._connect_capture_bar_signal("pause_clicked", self.pause_clicked.emit)
        self._connect_capture_bar_signal("stop_clicked", self.stop_clicked.emit)
        self._connect_capture_bar_signal(
            "status_message_changed",
            self._on_capture_bar_status_message_changed,
        )
        self._connect_capture_bar_signal("error_occurred", self._on_capture_bar_error)
        self._connect_capture_bar_signal(
            "warning_emitted",
            self._on_capture_bar_warning,
        )
        self._connect_capture_bar_signal(
            "ready_state_changed",
            self._on_capture_bar_ready_state_changed,
        )

    def _connect_capture_bar_signal(self, signal_name: str, handler) -> None:
        if self.capture_bar is None:
            return
        signal = getattr(self.capture_bar, signal_name, None)
        if signal is not None and hasattr(signal, "connect"):
            signal.connect(handler)

    def set_compact_mode(self, enabled: bool = True) -> None:
        self._compact_mode = bool(enabled)
        self._apply_compact_mode()

    def _apply_compact_mode(self) -> None:
        spacing = COMPACT_SECTION_SPACING if self._compact_mode else DEFAULT_SECTION_SPACING
        control_height = (
            COMPACT_CONTROL_HEIGHT if self._compact_mode else DEFAULT_CONTROL_HEIGHT
        )

        if self._main_layout is not None:
            self._main_layout.setSpacing(spacing)
        if self._top_row is not None:
            self._top_row.setSpacing(spacing)
        if self._bottom_row is not None:
            self._bottom_row.setSpacing(spacing)

        settings_layout = self.settings_group.layout() if self.settings_group else None
        if settings_layout is not None:
            settings_layout.setContentsMargins(
                6 if self._compact_mode else 8,
                5 if self._compact_mode else 8,
                6 if self._compact_mode else 8,
                5 if self._compact_mode else 8,
            )
            settings_layout.setSpacing(4 if self._compact_mode else 6)

        for widget in (
            self.fps_spinbox,
            self.mode_combo,
            self.buffer_settings_btn,
            self.advanced_settings_btn,
        ):
            if widget is not None:
                widget.setMaximumHeight(control_height)

        for child in (
            self.source_panel,
            self.statistics_panel,
            self.export_panel,
            self.capture_bar,
        ):
            setter = getattr(child, "set_compact_mode", None)
            if callable(setter):
                setter(self._compact_mode)

        self._apply_size_constraints()

    def refresh_timeline_implementation(self) -> None:
        previous_adapter = self.capture_bar_adapter
        previous_bar = self.capture_bar

        if previous_adapter is not None:
            previous_adapter.cleanup()
        elif previous_bar is not None:
            previous_bar.setParent(None)

        self.capture_bar_adapter = TimelineImplementationFactory().create_capture_timeline(
            self.parent_widget,
            self._build_timeline_context(),
        )
        self.capture_bar = self.capture_bar_adapter.widget()
        self.capture_bar_adapter.bind()
        self._mount_capture_bar_widgets()
        self._connect_capture_bar_signals()
        self._apply_timeline_runtime_feedback()
        self._apply_size_constraints()
        self.set_source_type(self._source_type)
        self.set_recording_state(self._recording_state)
        self.set_playback_state(self._playback_state)
        self.capture_bar_adapter.sync_from_backend()
        if self._timeline_selection_snapshot is not None:
            self.apply_timeline_selection_snapshot(self._timeline_selection_snapshot)
        self._update_ui_state()

    def _timeline_validation_report(self):
        report = getattr(self.capture_bar_adapter, "validation_report", None)
        if report is not None:
            return report
        return getattr(self.capture_bar, "validation_report", None)

    def _apply_timeline_runtime_feedback(self) -> None:
        report = self._timeline_validation_report()
        message = ""
        if report is not None and not bool(getattr(report, "is_valid", True)):
            message = str(getattr(report, "summary", "") or "").strip()

        previous_message = self._timeline_runtime_feedback_message
        self._timeline_runtime_feedback_message = message

        if message:
            logger.warning("Timeline runtime issue: %s", message)
            self.set_source_status(message)
            self.update_info_message(message)
            return

        if previous_message:
            self.set_source_status("")
            if (
                self.statistics_panel is not None
                and getattr(self.statistics_panel, "info_label", None) is not None
                and self.statistics_panel.info_label.text() == previous_message
            ):
                self.statistics_panel.update_info_message(self.tr("Путь: —"))

    def _on_capture_bar_status_message_changed(self, message: str) -> None:
        normalized = str(message or "").strip()
        if normalized:
            self.update_info_message(normalized)

    def _on_capture_bar_error(self, message: str) -> None:
        normalized = str(message or "").strip()
        if not normalized:
            return
        self.set_source_status(normalized)
        self.update_info_message(normalized)

    def _on_capture_bar_warning(self, message: str) -> None:
        normalized = str(message or "").strip()
        if normalized:
            self.update_info_message(normalized)

    def _on_capture_bar_ready_state_changed(self, ready: bool) -> None:
        if not bool(ready) and self._timeline_runtime_feedback_message:
            self.set_source_status(self._timeline_runtime_feedback_message)

    def get_timeline_selection_snapshot(self):
        getter = getattr(self.capture_bar, "get_interval_selection_snapshot", None)
        if callable(getter):
            self._timeline_selection_snapshot = getter()
            return self._timeline_selection_snapshot
        return self._timeline_selection_snapshot

    def apply_timeline_selection_snapshot(self, snapshot) -> None:
        self._timeline_selection_snapshot = snapshot
        applier = getattr(self.capture_bar, "apply_interval_selection_snapshot", None)
        if callable(applier):
            applier(snapshot)

    def _on_mode_changed(self, _index: int) -> None:
        self.mode_changed.emit(combo_current_mode(self.mode_combo))

    def _update_ui_state(self) -> None:
        has_frames = self._frame_count > 0
        is_recording = self._recording_state == "recording"

        if self.capture_bar:
            self.capture_bar.set_source_type(self._source_type)
            self.capture_bar.set_recording_state(self._recording_state)
            self.capture_bar.set_playback_state(self._playback_state)

        if self.export_panel:
            self.export_panel.set_frames_available(has_frames, is_recording)

        if self.buffer_settings_btn:
            self.buffer_settings_btn.setEnabled(
                combo_current_mode(self.mode_combo) in BUFFER_CAPABLE_MODES
                and not is_recording
            )

        if self.source_panel:
            self.source_panel.set_stream_state(self._stream_active)

    def cleanup(self) -> None:
        if self.preview_panel is not None:
            self.preview_panel.close()
        if self.capture_bar_adapter is not None:
            self.capture_bar_adapter.cleanup()
            self.capture_bar_adapter = None

    def show_preview_window(self) -> None:
        if self.preview_panel is not None:
            self.preview_panel.show_preview_window()

    def set_recording_state(self, state: str) -> None:
        self._recording_state = state
        self._update_ui_state()

    def set_playback_state(self, state: str) -> None:
        self._playback_state = state
        self._update_ui_state()

    def set_source_type(self, source_type: str) -> None:
        self._source_type = source_type or "screen"
        if self.source_panel:
            self.source_panel.set_source_type(self._source_type)
        self._update_ui_state()

    def set_source_path(self, source_path: str) -> None:
        if self.source_panel:
            self.source_panel.set_source_path(source_path)

    def set_stream_url(self, stream_url: str) -> None:
        if self.source_panel:
            self.source_panel.set_stream_url(stream_url)

    def set_camera_index(self, camera_index: int) -> None:
        if self.source_panel:
            self.source_panel.set_camera_index(camera_index)

    def set_source_backend(self, backend: str) -> None:
        if self.source_panel:
            self.source_panel.set_backend(backend)

    def set_auto_start_stream(self, enabled: bool) -> None:
        if self.source_panel:
            self.source_panel.set_auto_start_stream(enabled)

    def set_stream_state(self, active: bool) -> None:
        self._stream_active = bool(active)
        if self.source_panel:
            self.source_panel.set_stream_state(self._stream_active)
        self._update_ui_state()

    def update_preview(self, pixmap) -> None:
        if self.preview_panel:
            self.preview_panel.set_preview(pixmap)

    def clear_preview(self, text: Optional[str] = None) -> None:
        if self.preview_panel:
            self.preview_panel.clear_preview(text)

    def update_timeline(self, current_frame: int, total_frames: int) -> None:
        self._frame_count = max(0, int(total_frames))
        if self.capture_bar:
            updater = getattr(self.capture_bar, "update_timeline", None)
            if callable(updater):
                updater(current_frame, total_frames)
        self._update_ui_state()

    def update_timeline_position(self, frame_index: int) -> None:
        if self.capture_bar:
            updater = getattr(self.capture_bar, "update_timeline_position", None)
            if callable(updater):
                updater(frame_index)

    def update_frame_count_display(self, frame_count: int) -> None:
        if self.statistics_panel:
            self.statistics_panel.update_frame_count_display(frame_count)

    def update_statistics(self, stats: Dict[str, Any]) -> None:
        if self.statistics_panel:
            self.statistics_panel.update_statistics(stats)

    def update_info_message(self, message: str) -> None:
        if self.statistics_panel:
            self.statistics_panel.update_info_message(message)

    def update_output_path(self, path: str) -> None:
        if self.statistics_panel:
            self.statistics_panel.update_output_path(path)

    def set_source_status(self, text: str) -> None:
        if self.source_panel:
            self.source_panel.set_source_status(text)
        if self.preview_panel:
            self.preview_panel.set_status(text)

    def show_export_progress(self, visible: bool = True) -> None:
        if self.export_panel:
            self.export_panel.show_export_progress(visible)

    def update_export_progress(self, value: int, maximum: int = 100) -> None:
        if self.export_panel:
            self.export_panel.update_export_progress(value, maximum)

    def set_fps(self, fps: int) -> None:
        self.fps_spinbox.blockSignals(True)
        self.fps_spinbox.setValue(fps)
        self.fps_spinbox.blockSignals(False)

    def set_mode(self, mode_name: str) -> None:
        self.mode_combo.blockSignals(True)
        set_combo_mode(self.mode_combo, mode_name)
        self.mode_combo.blockSignals(False)
        self._update_ui_state()

    def set_auto_save(self, enabled: bool) -> None:
        if self.export_panel:
            self.export_panel.set_auto_save(enabled)

    def update_buffer_info(self, buffer_settings: Dict[str, Any]) -> None:
        if self.statistics_panel:
            self.statistics_panel.update_buffer_info(buffer_settings)

    def update_memory_usage(self, memory_mb: float, is_warning: bool = False) -> None:
        if self.statistics_panel:
            self.statistics_panel.update_memory_usage(memory_mb, is_warning)

    def update_fps_display(self, fps: int) -> None:
        self.set_fps(fps)

    def update_capture_mode(self, mode_name: str) -> None:
        self.set_mode(mode_name)

    def set_playback_speed(self, speed: float) -> None:
        if self.capture_bar:
            setter = getattr(self.capture_bar, "set_playback_speed", None)
            if callable(setter):
                setter(speed)

    def set_loop_playback(self, enabled: bool) -> None:
        if self.capture_bar:
            setter = getattr(self.capture_bar, "set_loop_enabled", None)
            if callable(setter):
                setter(enabled)

    def retranslate_ui(self) -> None:
        if self.settings_group:
            self.settings_group.setTitle(self.tr("Параметры"))
        if self.fps_label_widget:
            self.fps_label_widget.setText(self.tr("FPS:"))
        if self.mode_label_widget:
            self.mode_label_widget.setText(self.tr("Режим:"))
        if self.fps_spinbox:
            self.fps_spinbox.setToolTip(
                self.tr("Частота захвата кадров в секунду")
            )
        if self.mode_combo:
            current_mode = combo_current_mode(self.mode_combo)
            self.mode_combo.blockSignals(True)
            populate_mode_combo(self.mode_combo, self.tr, current_mode)
            self.mode_combo.blockSignals(False)
            self.mode_combo.setToolTip(
                self.tr("Выберите способ записи и хранения кадров")
            )
        if self.buffer_settings_btn:
            self.buffer_settings_btn.setText(self.tr("Буфер"))
        if self.advanced_settings_btn:
            self.advanced_settings_btn.setText(self.tr("Расширенные"))
        if self.preview_panel:
            self.preview_panel.retranslate_ui()
        if self.capture_bar:
            translator = getattr(self.capture_bar, "retranslate_ui", None)
            if callable(translator):
                translator()
        if self.source_panel:
            self.source_panel.retranslate_ui()
        if self.export_panel:
            self.export_panel.retranslate_ui()
        if self.statistics_panel:
            self.statistics_panel.retranslate_ui()

    def tr(self, text: str) -> str:
        from PySide6.QtCore import QCoreApplication

        return QCoreApplication.translate("UIComponentsManager", text)
