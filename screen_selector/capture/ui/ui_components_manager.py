"""Composite UI manager for the capture panel."""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from PySide6.QtCore import QCoreApplication, QObject, Qt, Signal
from PySide6.QtGui import QAction, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QBoxLayout,
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)
from screph_process.platform_support import supports_screen_capture, supports_action_recording
from ui_common.compact_icons import set_compact_icon

from screen_selector.cv.timeline.header_controls import ACCESSORY_PLACEMENT_PROPERTY
from screen_selector.cv.timeline.integration import (
    TimelineHostContext,
    TimelineImplementationFactory,
)
from screen_selector.shared.translation import TranslationManager
from ..domain.capture_settings import CaptureScopeSettings

from .capture_export_panel import CaptureExportPanel
from .capture_preview_panel import CapturePreviewPanel
from .capture_source_panel import CaptureSourcePanel
from .capture_statistics_panel import CaptureStatisticsPanel
from .capture_timeline_record_bar import CaptureTimelineRecordBar
from .mode_catalog import (
    combo_current_recording_strategy,
    normalize_recording_strategy,
    populate_recording_strategy_combo,
)
from . import capture_ui_tokens as tokens

logger = logging.getLogger(__name__)

try:
    import shiboken6
except Exception:  # pragma: no cover - depends on PySide runtime packaging
    shiboken6 = None

class UIComponentsManager(QObject):
    """Creates and updates capture UI blocks."""

    fps_changed = Signal(int)
    mode_changed = Signal(str)
    recording_strategy_changed = Signal(str)
    action_cv_delegate_changed = Signal(bool)
    action_cv_manual_run_requested = Signal()
    action_cv_cancel_requested = Signal()
    record_clicked = Signal()
    pause_clicked = Signal()
    stop_clicked = Signal()
    play_clicked = Signal()
    prev_frame_clicked = Signal()
    next_frame_clicked = Signal()
    first_frame_clicked = Signal()
    last_frame_clicked = Signal()
    timeline_changed = Signal(int)
    timeline_track_item_clicked = Signal(str, object)
    timeline_presentation_host_changed = Signal(object)
    timeline_selection_changed = Signal()
    timeline_clip_remove_requested = Signal(object)
    timeline_clip_describe_requested = Signal(object)
    timeline_clip_reorder_requested = Signal(object)
    timeline_media_clear_requested = Signal()
    timeline_frame_image_attach_requested = Signal(int, str)
    timeline_frame_layout_edit_requested = Signal(int, str)
    playback_speed_changed = Signal(float)
    loop_playback_toggled = Signal(bool)
    export_png_clicked = Signal()
    export_video_clicked = Signal()
    clear_frames_clicked = Signal()
    advanced_settings_clicked = Signal()
    timeline_settings_clicked = Signal()
    storage_settings_clicked = Signal()
    buffer_settings_clicked = Signal()
    auto_save_toggled = Signal(bool)
    open_folder_clicked = Signal()
    source_type_changed = Signal(str)
    camera_index_changed = Signal(int)
    source_path_changed = Signal(str)
    stream_url_changed = Signal(str)
    backend_changed = Signal(str)
    auto_start_stream_changed = Signal(bool)
    open_source_requested = Signal(str, object)
    cancel_import_requested = Signal()
    start_stream_requested = Signal()
    stop_stream_requested = Signal()
    clear_source_requested = Signal()
    delete_selected_frames_requested = Signal()
    capture_scope_changed = Signal(str)
    capture_scope_target_changed = Signal(dict)
    capture_scope_cursor_changed = Signal(bool)

    def __init__(self, parent: QWidget, translation_manager: TranslationManager):
        super().__init__(parent)
        self.parent_widget = parent
        self.translation_manager = translation_manager
        self.preview_panel: Optional[CapturePreviewPanel] = None
        self.capture_bar: Optional[QWidget] = None
        self.capture_bar_adapter = None
        self._frame_bound_series_source = None
        self.source_panel: Optional[CaptureSourcePanel] = None
        self.export_panel: Optional[CaptureExportPanel] = None
        self.statistics_panel: Optional[CaptureStatisticsPanel] = None
        self.frame_actions: Optional[QWidget] = None
        self.clear_frames_btn: Optional[QToolButton] = None
        self.storage_settings_btn: Optional[QToolButton] = None
        self.settings_group: Optional[QGroupBox] = None
        self.fps_label_widget: Optional[QLabel] = None
        self.recording_strategy_label_widget: Optional[QLabel] = None
        self.fps_spinbox: Optional[QSpinBox] = None
        self.recording_strategy_combo: Optional[QComboBox] = None
        self.buffer_settings_btn: Optional[QPushButton] = None
        self.advanced_settings_btn: Optional[QPushButton] = None
        self._recording_state = "stopped"
        self._recording_strategy = "timed"
        self._action_cv_delegate_enabled = False
        self._action_cv_consumer_running = False
        self._action_cv_input_available = False
        self._playback_state = "stopped"
        self._source_type = "screen"
        self._stream_active = False
        self._stream_state = "stopped"
        self._frame_count = 0
        self._timeline_selection_snapshot = None
        self._container: Optional[QWidget] = None
        self._main_layout: Optional[QVBoxLayout] = None
        self._top_row: Optional[QBoxLayout] = None
        self._timeline_slot: Optional[QWidget] = None
        self._timeline_slot_layout: Optional[QVBoxLayout] = None
        self._timeline_presentation_mount: Optional[QWidget] = None
        self._controls_slot: Optional[QWidget] = None
        self._controls_slot_layout: Optional[QVBoxLayout] = None
        self._bottom_row: Optional[QBoxLayout] = None
        self._timeline_runtime_feedback_message = ""
        self._timeline_frame_context = ""
        self._source_status_text = ""
        self._compact_mode = False
        self._active_project_file_path: str | None = None
        self._active_project_name = ""
        self._delete_selected_frames_shortcut: Optional[QShortcut] = None
        self.clip_group_browser = None
        self.clip_group_window = None
        self.clip_group_action = None
        self.timeline_settings_action = QAction(self)
        self.timeline_settings_action.setObjectName("captureTimelineSettingsAction")
        # Opens a settings page: listed in the timeline's view menu, not on the strip.
        self.timeline_settings_action.setProperty(ACCESSORY_PLACEMENT_PROPERTY, "menu")
        self.timeline_settings_action.triggered.connect(self.timeline_settings_clicked.emit)
        self._retranslate_timeline_settings_action()

    def _retranslate_timeline_settings_action(self) -> None:
        set_compact_icon(
            self.timeline_settings_action, self.tr("Настройки таймлайна"), glyph="settings",
            tooltip=self.tr("Открыть настройки таймлайна: дорожки, удаление кадров, перестановка при группировке"),
        )

    def _publish_timeline_accessories(self) -> None:
        """Host-owned actions shown in the timeline control strip of either implementation."""
        actions = [action for action in (self.clip_group_action, self.timeline_settings_action)
                   if action is not None]
        self._capture_bar_call("set_timeline_accessory_actions", actions)

    def bind_clip_groups(self, controller) -> None:
        from .clip_group_browser import ClipGroupWindow

        if self.clip_group_window is not None:
            raise RuntimeError("Capture clip group browser is already bound")
        self.clip_group_window = ClipGroupWindow(controller, self.parent_widget)
        self.clip_group_browser = self.clip_group_window.browser
        self.clip_group_action = QAction(self)
        self.clip_group_action.setObjectName("captureClipGroupsAction")
        self.clip_group_action.setCheckable(True)
        self.clip_group_action.triggered.connect(self._toggle_clip_group_window)
        self.clip_group_window.visibility_changed.connect(self.clip_group_action.setChecked)
        self.clip_group_browser.source_lane_visibility_changed.connect(
            self._set_source_clip_lane_visible
        )
        self._retranslate_clip_group_window()
        self._mount_capture_bar_widgets()

    def _toggle_clip_group_window(self, checked: bool) -> None:
        if checked:
            self.clip_group_window.show()
            self.clip_group_window.raise_()
            self.clip_group_window.activateWindow()
        else:
            self.clip_group_window.close()

    def _retranslate_clip_group_window(self) -> None:
        if self.clip_group_window is None:
            return
        set_compact_icon(
            self.clip_group_action, self.tr("Клипы по разделам графа"), glyph="clip-groups",
            tooltip=self.tr("Открыть клипы по разделам графа в отдельном окне"),
        )
        self.clip_group_window.retranslate_ui()
        self._publish_timeline_accessories()

    def _set_source_clip_lane_visible(self, visible: bool) -> None:
        self._capture_bar_call("set_media_clip_lane_visible", visible)

    def setup_ui(self, layout: QHBoxLayout) -> None:
        self._create_panels()

        # The container owns both slots from the start. A slot made visible
        # while it has no parent opens as a window of its own for a moment:
        # it flashes at startup and takes the keyboard focus.
        self._container = QWidget()
        self._main_layout = QVBoxLayout(self._container)
        self._main_layout.setContentsMargins(0, 0, 0, 0)
        self._main_layout.setSpacing(tokens.SECTION_SPACING)

        self._timeline_slot = QWidget(self._container)
        self._timeline_slot_layout = QVBoxLayout(self._timeline_slot)
        self._timeline_slot_layout.setContentsMargins(0, 0, 0, 0)
        self._timeline_slot_layout.setSpacing(0)
        self._main_layout.addWidget(self._timeline_slot)

        self._top_row = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self._top_row.setContentsMargins(0, 0, 0, 0)
        self._top_row.setSpacing(tokens.SECTION_SPACING)
        self._top_row.addWidget(self.source_panel, 5)
        self._top_row.addWidget(self.settings_group, 3)

        self._controls_slot = QWidget(self._container)
        self._controls_slot_layout = QVBoxLayout(self._controls_slot)
        self._controls_slot_layout.setContentsMargins(0, 0, 0, 0)
        self._controls_slot_layout.setSpacing(0)
        self._top_row.addWidget(self._controls_slot, 4)
        self._mount_capture_bar_widgets()

        self._main_layout.addLayout(self._top_row)

        self._bottom_row = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self._bottom_row.setContentsMargins(0, 0, 0, 0)
        self._bottom_row.setSpacing(tokens.SECTION_SPACING)
        self._bottom_row.addWidget(self.statistics_panel, 2)
        self._bottom_row.addWidget(self.export_panel, 1)
        self._main_layout.addLayout(self._bottom_row)
        # Sections keep their content height; spare tab height stays below them.
        self._main_layout.addStretch(1)

        layout.addWidget(self._container)

        self._connect_signals()
        self._install_shortcuts()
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
        self.timeline_presentation_host_changed.emit(
            self.get_timeline_presentation_host()
        )
        self._capture_bar_call(
            "set_frame_bound_series_source",
            self._frame_bound_series_source,
        )
        self.source_panel = CaptureSourcePanel(
            self.translation_manager,
            self.parent_widget,
            settings_manager=getattr(getattr(self.parent_widget, "controller", None), "settings_manager", None),
        )
        self.source_panel.set_active_project_context(
            self._active_project_file_path,
            self._active_project_name,
        )
        self.export_panel = CaptureExportPanel(
            self.translation_manager,
            self.parent_widget,
        )
        self.statistics_panel = CaptureStatisticsPanel(
            self.translation_manager,
            self.parent_widget,
        )
        self.frame_actions = QWidget(self.parent_widget)
        self.frame_actions.setObjectName("captureFrameActions")
        frame_actions_layout = QHBoxLayout(self.frame_actions)
        frame_actions_layout.setContentsMargins(0, 0, 0, 0)
        frame_actions_layout.setSpacing(1)
        # The same flat icon buttons as the timeline strip they stand next to.
        self.clear_frames_btn = QToolButton(self.frame_actions)
        self.clear_frames_btn.setAutoRaise(True)
        self.clear_frames_btn.setObjectName("captureClearFramesButton")
        self.clear_frames_btn.setEnabled(False)
        self.clear_frames_btn.clicked.connect(self.clear_frames_clicked.emit)
        frame_actions_layout.addWidget(self.clear_frames_btn)
        # Project storage (disk usage, old frames, trash) lives in the main settings window.
        self.storage_settings_btn = QToolButton(self.frame_actions)
        self.storage_settings_btn.setAutoRaise(True)
        self.storage_settings_btn.setObjectName("captureProjectStorageButton")
        self.storage_settings_btn.clicked.connect(self.storage_settings_clicked.emit)
        frame_actions_layout.addWidget(self.storage_settings_btn)
        self._create_settings_group()
        self._apply_timeline_runtime_feedback()

    def _clear_layout(self, target_layout: QLayout | None) -> None:
        if target_layout is None:
            return
        while target_layout.count():
            item = target_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
            child_layout = item.layout()
            if child_layout is not None:
                self._clear_layout(child_layout)
                child_layout.deleteLater()

    def _mount_capture_bar_widgets(self) -> None:
        self._clear_layout(self._timeline_slot_layout)
        self._clear_layout(self._controls_slot_layout)

        external_layout = None
        if self._timeline_presentation_mount is not None:
            external_layout = self._timeline_presentation_mount.layout()
            if external_layout is not None:
                self._clear_layout(external_layout)

        if self.capture_bar is None:
            if self._timeline_slot is not None:
                self._timeline_slot.setVisible(False)
            if self._controls_slot is not None:
                self._controls_slot.setVisible(False)
            return

        controls_variant = "full"
        if external_layout is not None:
            # Dock-level hosts opt into full transport; Sequence portals default
            # to step navigation because their workspace provides run controls.
            controls_variant = str(
                self._timeline_presentation_mount.property(
                    "capture_timeline_controls_variant"
                )
                or "step_only"
            )
        self._capture_bar_call("set_controls_variant", controls_variant)

        if isinstance(self.capture_bar, CaptureTimelineRecordBar):
            timeline_widget = self.capture_bar.timeline_widget()
            controls_widget = self.capture_bar.controls_widget()
        else:
            timeline_widget = self.capture_bar
            controls_widget = None

        timeline_layout = external_layout if external_layout is not None else self._timeline_slot_layout
        controls_layout = external_layout if external_layout is not None else self._controls_slot_layout
        self._publish_timeline_accessories()
        if self.clip_group_browser is not None:
            self.clip_group_browser.refresh()
        if controls_widget is not None and timeline_widget is not None and timeline_layout is not None:
            timeline_layout.addWidget(timeline_widget)
        # A nested layout keeps the original widget parents and recorded demo
        # targets. The clear action shares the top row instead of a full footer.
        row_layout = controls_layout if controls_widget is not None else timeline_layout
        primary_widget = controls_widget if controls_widget is not None else timeline_widget
        if row_layout is not None:
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(tokens.SPACING_COMPACT)
            if primary_widget is not None:
                row.addWidget(primary_widget, 1)
            if self.frame_actions is not None:
                row.addWidget(self.frame_actions, 0, Qt.AlignmentFlag.AlignTop)
            row_layout.addLayout(row)

        if self._timeline_slot is not None:
            self._timeline_slot.setVisible(
                external_layout is None and timeline_widget is not None
            )
        if self._controls_slot is not None:
            self._controls_slot.setVisible(
                external_layout is None and controls_widget is not None
            )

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
        layout.setContentsMargins(*tokens.MARGINS)
        layout.setSpacing(tokens.SPACING)

        self.fps_label_widget = QLabel(self.settings_group)
        layout.addWidget(self.fps_label_widget)

        self.fps_spinbox = QSpinBox(self.settings_group)
        self.fps_spinbox.setRange(1, 60)
        self.fps_spinbox.setValue(4)
        self.fps_spinbox.setFixedWidth(70)
        self.fps_spinbox.setMaximumHeight(tokens.CONTROL_HEIGHT)
        layout.addWidget(self.fps_spinbox)

        self.recording_strategy_label_widget = QLabel(self.settings_group)
        layout.addWidget(self.recording_strategy_label_widget)

        self.recording_strategy_combo = QComboBox(self.settings_group)
        self.recording_strategy_combo.setMinimumWidth(155)
        self.recording_strategy_combo.setMaximumHeight(tokens.CONTROL_HEIGHT)
        layout.addWidget(self.recording_strategy_combo, 1)

        layout.addStretch(1)

        self.buffer_settings_btn = QPushButton(self.settings_group)
        self.buffer_settings_btn.setMaximumHeight(tokens.CONTROL_HEIGHT)
        layout.addWidget(self.buffer_settings_btn)

        self.advanced_settings_btn = QPushButton(self.settings_group)
        self.advanced_settings_btn.setMaximumHeight(tokens.CONTROL_HEIGHT)
        layout.addWidget(self.advanced_settings_btn)

    def _apply_size_constraints(self) -> None:
        c = self._compact_mode
        settings_max_height = tokens.group_max_height(c)
        if self.settings_group:
            self.settings_group.setMaximumHeight(settings_max_height)
        controls_group = getattr(self.capture_bar, "controls_group", None)
        if controls_group:
            controls_group.setMaximumHeight(settings_max_height)

    def _connect_signals(self) -> None:
        self.fps_spinbox.valueChanged.connect(self.fps_changed.emit)
        self.recording_strategy_combo.currentIndexChanged.connect(
            self._on_recording_strategy_changed
        )
        self.buffer_settings_btn.clicked.connect(self.buffer_settings_clicked.emit)
        self.advanced_settings_btn.clicked.connect(self.advanced_settings_clicked.emit)

        self._connect_capture_bar_signals()

        self.export_panel.export_png_clicked.connect(self.export_png_clicked.emit)
        self.export_panel.export_video_clicked.connect(self.export_video_clicked.emit)
        self.export_panel.delete_selected_frames_clicked.connect(
            self.delete_selected_frames_requested.emit
        )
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
        self.source_panel.recording_strategy_changed.connect(
            self._on_source_recording_strategy_changed
        )
        self.source_panel.action_cv_delegate_changed.connect(
            self.action_cv_delegate_changed.emit
        )
        self.source_panel.action_cv_manual_run_requested.connect(
            self.action_cv_manual_run_requested.emit
        )
        self.source_panel.action_cv_cancel_requested.connect(
            self.action_cv_cancel_requested.emit
        )
        self.source_panel.open_source_requested.connect(self.open_source_requested.emit)
        self.source_panel.cancel_import_requested.connect(self.cancel_import_requested.emit)
        self.source_panel.start_stream_requested.connect(self.start_stream_requested.emit)
        self.source_panel.stop_stream_requested.connect(self.stop_stream_requested.emit)
        self.source_panel.clear_source_requested.connect(self.clear_source_requested.emit)
        self.source_panel.preview_requested.connect(self.show_preview_window)
        self.source_panel.capture_scope_changed.connect(self.capture_scope_changed.emit)
        self.source_panel.capture_scope_target_changed.connect(
            self.capture_scope_target_changed.emit
        )
        self.source_panel.capture_scope_cursor_changed.connect(
            self.capture_scope_cursor_changed.emit
        )

    def _install_shortcuts(self) -> None:
        self._delete_selected_frames_shortcut = QShortcut(
            QKeySequence("Ctrl+Del"),
            self.parent_widget,
        )
        self._delete_selected_frames_shortcut.setContext(
            Qt.ShortcutContext.WidgetWithChildrenShortcut
        )
        self._delete_selected_frames_shortcut.activated.connect(
            self.delete_selected_frames_requested.emit
        )

    def _connect_capture_bar_signals(self) -> None:
        self._connect_capture_bar_signal(
            "interval_selection_changed", self._on_timeline_selection_changed,
        )
        self._connect_capture_bar_signal("record_clicked", self.record_clicked.emit)
        self._connect_capture_bar_signal("pause_clicked", self.pause_clicked.emit)
        self._connect_capture_bar_signal("stop_clicked", self.stop_clicked.emit)
        self._connect_capture_bar_signal(
            "track_item_clicked",
            self.timeline_track_item_clicked.emit,
        )
        self._connect_capture_bar_signal(
            "timeline_clip_remove_requested",
            self.timeline_clip_remove_requested.emit,
        )
        self._connect_capture_bar_signal(
            "timeline_clip_describe_requested",
            self.timeline_clip_describe_requested.emit,
        )
        self._connect_capture_bar_signal(
            "timeline_clip_reorder_requested",
            self.timeline_clip_reorder_requested.emit,
        )
        self._connect_capture_bar_signal(
            "timeline_media_clear_requested",
            self.timeline_media_clear_requested.emit,
        )
        self._connect_capture_bar_signal(
            "timeline_frame_image_attach_requested",
            self.timeline_frame_image_attach_requested.emit,
        )
        self._connect_capture_bar_signal(
            "timeline_frame_layout_edit_requested",
            self.timeline_frame_layout_edit_requested.emit,
        )
        self._connect_capture_bar_signal(
            "delete_selected_frames_requested",
            self.delete_selected_frames_requested.emit,
        )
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

    def _capture_bar_call(self, method_name: str, *args, default=None, **kwargs):
        bar = self.capture_bar
        if bar is None:
            return default
        if not _qt_object_is_valid(bar):
            self._drop_capture_bar_reference(
                f"{method_name}: timeline widget was already deleted"
            )
            return default
        try:
            method = getattr(bar, method_name, None)
        except RuntimeError as exc:
            if _is_deleted_qt_object_error(exc):
                self._drop_capture_bar_reference(
                    f"{method_name}: cannot access deleted timeline widget",
                    exc,
                )
                return default
            raise
        if not callable(method):
            return default
        try:
            return method(*args, **kwargs)
        except RuntimeError as exc:
            if _is_deleted_qt_object_error(exc):
                self._drop_capture_bar_reference(
                    f"{method_name}: deleted timeline widget rejected update",
                    exc,
                )
                return default
            raise

    def _drop_capture_bar_reference(
        self,
        reason: str,
        exc: RuntimeError | None = None,
    ) -> None:
        if exc is not None:
            logger.exception("Capture timeline reference dropped: %s", reason)
        else:
            logger.error("Capture timeline reference dropped: %s", reason)
        adapter = self.capture_bar_adapter
        self.capture_bar = None
        self.capture_bar_adapter = None
        self.timeline_presentation_host_changed.emit(None)
        if adapter is not None:
            unbind = getattr(adapter, "unbind", None)
            if callable(unbind):
                try:
                    unbind()
                except RuntimeError:
                    logger.exception("Failed to unbind deleted capture timeline adapter.")
        self._clear_layout(self._timeline_slot_layout)
        self._clear_layout(self._controls_slot_layout)
        if self._timeline_slot is not None:
            self._timeline_slot.setVisible(False)
        if self._controls_slot is not None:
            self._controls_slot.setVisible(False)

    def set_compact_mode(self, enabled: bool = True) -> None:
        self._compact_mode = bool(enabled)
        self._apply_compact_mode()

    def _apply_compact_mode(self) -> None:
        c = self._compact_mode
        sp = tokens.section_spacing(c)
        ch = tokens.control_height(c)

        if self._main_layout is not None:
            self._main_layout.setSpacing(sp)
        if self._top_row is not None:
            self._top_row.setSpacing(sp)
            self._top_row.setDirection(
                QBoxLayout.Direction.TopToBottom
                if c
                else QBoxLayout.Direction.LeftToRight
            )
            for index, stretch in enumerate((5, 3, 4)):
                self._top_row.setStretch(index, 0 if c else stretch)
        if self._bottom_row is not None:
            self._bottom_row.setSpacing(sp)
            self._bottom_row.setDirection(
                QBoxLayout.Direction.TopToBottom
                if c
                else QBoxLayout.Direction.LeftToRight
            )
            for index, stretch in enumerate((2, 1)):
                self._bottom_row.setStretch(index, 0 if c else stretch)

        settings_layout = self.settings_group.layout() if self.settings_group else None
        if settings_layout is not None:
            settings_layout.setContentsMargins(*tokens.margins(c))
            settings_layout.setSpacing(tokens.spacing(c))

        for widget in (
            self.fps_spinbox,
            self.recording_strategy_combo,
            self.buffer_settings_btn,
            self.advanced_settings_btn,
            self.clear_frames_btn,
        ):
            if widget is not None:
                widget.setMaximumHeight(ch)

        for child in (
            self.source_panel,
            self.statistics_panel,
            self.export_panel,
            # Advanced timeline disclosure belongs to its presentation settings.
            self.capture_bar if isinstance(self.capture_bar, CaptureTimelineRecordBar) else None,
        ):
            setter = getattr(child, "set_compact_mode", None)
            if callable(setter):
                setter(c)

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
        self.timeline_presentation_host_changed.emit(
            self.get_timeline_presentation_host()
        )
        self._capture_bar_call(
            "set_frame_bound_series_source",
            self._frame_bound_series_source,
        )
        self._mount_capture_bar_widgets()
        self._connect_capture_bar_signals()
        self._apply_timeline_runtime_feedback()
        self._apply_size_constraints()
        self.set_source_type(self._source_type)
        self.set_recording_state(self._recording_state)
        self.set_playback_state(self._playback_state)
        self.capture_bar_adapter.sync_from_backend()
        self.set_timeline_frame_context(self._timeline_frame_context)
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
            self._show_info_message(message)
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
        self._show_info_message(normalized)

    def _on_capture_bar_warning(self, message: str) -> None:
        normalized = str(message or "").strip()
        if normalized:
            self.update_info_message(normalized)

    def _on_capture_bar_ready_state_changed(self, ready: bool) -> None:
        if not bool(ready) and self._timeline_runtime_feedback_message:
            self.set_source_status(self._timeline_runtime_feedback_message)

    def _on_timeline_selection_changed(self, snapshot) -> None:
        self._timeline_selection_snapshot = snapshot
        self.timeline_selection_changed.emit()

    def get_timeline_selection_snapshot(self):
        snapshot = self._capture_bar_call(
            "get_interval_selection_snapshot",
            default=None,
        )
        if snapshot is not None:
            self._timeline_selection_snapshot = snapshot
            return snapshot
        return self._timeline_selection_snapshot

    def get_timeline_presentation_host(self):
        """Return the current host only when it exposes the public lane seam."""

        registrar = getattr(
            self.capture_bar,
            "register_timeline_plugin",
            None,
        )
        return self.capture_bar if callable(registrar) else None

    def mount_timeline_presentation(
        self,
        host: QWidget,
    ) -> QWidget | None:
        """Mount the single Capture-owned Timeline in another UI host."""

        if not isinstance(host, QWidget) or host.layout() is None:
            raise TypeError(
                "Timeline presentation host must be a QWidget with a layout."
            )
        if self._timeline_presentation_mount is not host:
            previous = self._timeline_presentation_mount
            if previous is not None and previous.layout() is not None:
                self._clear_layout(previous.layout())
            self._timeline_presentation_mount = host
        self._mount_capture_bar_widgets()
        return self.capture_bar

    def release_timeline_presentation(self, host: QWidget) -> None:
        """Return the shared Timeline to its Capture-owned default slot."""

        if self._timeline_presentation_mount is not host:
            return
        if host.layout() is not None:
            self._clear_layout(host.layout())
        self._timeline_presentation_mount = None
        self._mount_capture_bar_widgets()

    def apply_timeline_selection_snapshot(self, snapshot) -> None:
        self._timeline_selection_snapshot = snapshot
        self._capture_bar_call("apply_interval_selection_snapshot", snapshot)

    def capture_timeline_edit_state(self):
        return self._capture_bar_call("capture_timeline_edit_state", default={})

    def restore_timeline_edit_state(self, state):
        self._capture_bar_call("restore_timeline_edit_state", state)

    def set_timeline_edit_replaying(self, active):
        self._capture_bar_call("set_timeline_edit_replaying", active)

    def remap_timeline_reordered_frames(self, segments):
        self._capture_bar_call("remap_timeline_reordered_frames", segments)

    def count_timeline_frame_bound_data_in_ranges(self, ranges) -> dict[str, int]:
        result = self._capture_bar_call(
            "count_frame_bound_data_in_ranges",
            ranges,
            default={},
        )
        return dict(result or {}) if isinstance(result, dict) else {}

    def remap_timeline_frame_bound_data_after_delete(
        self,
        ranges,
        *,
        bound_data_policy: str = "delete",
    ) -> None:
        self._capture_bar_call(
            "remap_frame_bound_data_after_delete",
            ranges,
            bound_data_policy=bound_data_policy,
        )

    def _on_recording_strategy_changed(self, _index: int) -> None:
        strategy = combo_current_recording_strategy(self.recording_strategy_combo)
        self._apply_recording_strategy_from_user(strategy)

    def _on_source_recording_strategy_changed(self, strategy: str) -> None:
        self._apply_recording_strategy_from_user(strategy)

    def _apply_recording_strategy_from_user(self, strategy_name: str) -> None:
        strategy = normalize_recording_strategy(strategy_name)
        if self._source_type != "screen":
            strategy = "timed"
        self._recording_strategy = strategy
        self._sync_recording_strategy_controls(strategy)
        self.recording_strategy_changed.emit(strategy)
        self._update_ui_state()

    def _sync_recording_strategy_controls(self, strategy_name: str) -> None:
        strategy = normalize_recording_strategy(strategy_name)
        if self.recording_strategy_combo:
            self.recording_strategy_combo.blockSignals(True)
            populate_recording_strategy_combo(
                self.recording_strategy_combo,
                lambda text: QCoreApplication.translate("UIComponentsManager", text),
                strategy,
            )
            self.recording_strategy_combo.blockSignals(False)
        if self.source_panel:
            self.source_panel.set_recording_strategy(strategy)

    def _update_ui_state(self) -> None:
        has_frames = self._frame_count > 0
        is_recording = self._recording_state in {"starting", "recording"}
        screen_selected = (
            self._source_type == "screen" and supports_screen_capture()
        )
        is_action_sequence = (
            screen_selected and supports_action_recording() and self._recording_strategy == "action_sequence"
        )
        action_cv_delegate_available = (
            screen_selected
            and is_action_sequence
            and not is_recording
            and not self._action_cv_consumer_running
        )
        action_cv_manual_run_available = (
            screen_selected
            and is_action_sequence
            and has_frames
            and self._action_cv_input_available
            and not is_recording
            and not self._action_cv_consumer_running
        )
        action_cv_button_available = (
            self._action_cv_consumer_running or action_cv_manual_run_available
        )

        if self.capture_bar:
            self.capture_bar.set_source_type(self._source_type)
            self.capture_bar.set_recording_state(self._recording_state)
            self.capture_bar.set_playback_state(self._playback_state)

        if self.clear_frames_btn:
            self.clear_frames_btn.setEnabled(has_frames and not is_recording)
        if self.export_panel:
            self.export_panel.set_frames_available(has_frames, is_recording)

        if self.buffer_settings_btn:
            self.buffer_settings_btn.setEnabled(not is_recording)

        if self.fps_spinbox:
            self.fps_spinbox.setEnabled(not is_action_sequence and not is_recording)
            self.fps_spinbox.setToolTip(
                self.tr("В action-driven стратегии FPS-таймер не используется")
                if is_action_sequence
                else self.tr("Частота захвата кадров в секунду")
            )

        # The source panel shows the same choice next to the source. The
        # parameters row repeats it only without that panel: two "Recording
        # method" lists one under the other read as two different settings.
        strategy_shown_by_source = bool(
            self.source_panel and self.source_panel.recording_strategy_combo
        )
        show_strategy_here = screen_selected and not strategy_shown_by_source
        if self.recording_strategy_combo:
            self.recording_strategy_combo.setEnabled(not is_recording)
            self.recording_strategy_combo.setVisible(show_strategy_here)
        if self.recording_strategy_label_widget:
            self.recording_strategy_label_widget.setVisible(show_strategy_here)

        if self.source_panel and self.source_panel.recording_strategy_combo:
            self.source_panel.recording_strategy_combo.setEnabled(not is_recording)

        if self.source_panel:
            self.source_panel.set_stream_state(self._stream_state)
            if self.source_panel.action_cv_delegate_chk:
                self.source_panel.action_cv_delegate_chk.setEnabled(
                    action_cv_delegate_available
                )
            self.source_panel.set_action_cv_running(self._action_cv_consumer_running)
            if self.source_panel.action_cv_run_btn:
                self.source_panel.action_cv_run_btn.setEnabled(
                    action_cv_button_available
                )
        self._apply_size_constraints()

    def cleanup(self) -> None:
        if self.clip_group_window is not None:
            self.clip_group_action.setEnabled(False)
            self.clip_group_window.close()
            self.clip_group_window.deleteLater()
            self.clip_group_window = None
            self.clip_group_browser = None
        self.timeline_settings_action.setEnabled(False)
        self._capture_bar_call("set_timeline_accessory_actions", [])
        if self.preview_panel is not None:
            self.preview_panel.close()
        if self.capture_bar_adapter is not None:
            self.capture_bar_adapter.cleanup()
            self.capture_bar_adapter = None
        self.capture_bar = None
        self.timeline_presentation_host_changed.emit(None)
        if (
            self._timeline_presentation_mount is not None
            and self._timeline_presentation_mount.layout() is not None
        ):
            self._clear_layout(self._timeline_presentation_mount.layout())
        self._timeline_presentation_mount = None
        self._clear_layout(self._timeline_slot_layout)
        self._clear_layout(self._controls_slot_layout)
        if self.frame_actions is not None:
            self.frame_actions.setParent(self.parent_widget)
            self.frame_actions.hide()

    def show_preview_window(self) -> None:
        if self.preview_panel is not None:
            self.preview_panel.show_preview_window()

    def open_source_manager(self) -> bool:
        if self.source_panel is None:
            logger.error("Capture source manager requested without source panel.")
            raise RuntimeError("Capture source panel is not available.")
        return bool(self.source_panel.open_source_manager_dialog())

    def set_recording_state(self, state: str) -> None:
        self._recording_state = state
        self._update_ui_state()

    def set_frame_bound_series_source(self, source: object | None) -> None:
        self._frame_bound_series_source = source
        self._capture_bar_call("set_frame_bound_series_source", source)

    def refresh_frame_bound_series_markers(self) -> None:
        self._capture_bar_call("refresh_frame_bound_series_markers")

    def set_recording_strategy(self, strategy_name: str) -> None:
        self._recording_strategy = normalize_recording_strategy(strategy_name)
        self._sync_recording_strategy_controls(self._recording_strategy)
        self._update_ui_state()

    def set_action_cv_delegate_enabled(self, enabled: bool) -> None:
        self._action_cv_delegate_enabled = bool(enabled)
        if self.source_panel:
            self.source_panel.set_action_cv_delegate_enabled(
                self._action_cv_delegate_enabled
            )
        self._update_ui_state()

    def set_action_cv_consumer_running(self, running: bool) -> None:
        self._action_cv_consumer_running = bool(running)
        if self.source_panel:
            self.source_panel.set_action_cv_running(self._action_cv_consumer_running)
        self._update_ui_state()

    def set_action_cv_input_available(self, available: bool) -> None:
        self._action_cv_input_available = bool(available)
        self._update_ui_state()

    def set_playback_state(self, state: str) -> None:
        self._playback_state = state
        self._update_ui_state()

    def set_source_type(self, source_type: str) -> None:
        self._source_type = source_type or "screen"
        if self.source_panel:
            self.source_panel.set_source_type(self._source_type)
        if self._source_type != "screen" and self._recording_strategy != "timed":
            self._apply_recording_strategy_from_user("timed")
            return
        self._update_ui_state()

    def set_source_path(self, source_path: str) -> None:
        if self.source_panel:
            self.source_panel.set_source_path(source_path)

    def set_active_project_context(
        self,
        project_file_path: str | None,
        project_name: str | None = "",
    ) -> None:
        self._active_project_file_path = (
            str(project_file_path).strip() if project_file_path else None
        )
        self._active_project_name = str(project_name or "").strip()
        if self.source_panel:
            self.source_panel.set_active_project_context(
                self._active_project_file_path,
                self._active_project_name,
            )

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

    def set_capture_scope_settings(self, settings: CaptureScopeSettings) -> None:
        if self.source_panel:
            self.source_panel.set_capture_scope_settings(settings)

    def get_capture_scope_settings(self) -> Optional[CaptureScopeSettings]:
        if self.source_panel:
            return self.source_panel.get_capture_scope_settings()
        return None

    def set_stream_state(self, state: str) -> None:
        self._stream_state = state
        self._stream_active = state != "stopped"
        if self.source_panel:
            self.source_panel.set_stream_state(self._stream_state)
        self._update_ui_state()

    def update_preview(self, pixmap) -> None:
        if self.preview_panel:
            self.preview_panel.set_preview(pixmap)

    def set_action_cv_candidate_overlay(self, overlay: object | None) -> None:
        if self.preview_panel:
            self.preview_panel.set_action_cv_candidate_overlay(overlay)

    def clear_preview(self, text: Optional[str] = None) -> None:
        if self.preview_panel:
            self.preview_panel.clear_preview(text)

    def show_preview_loading(self, text: str, *, keep_current: bool = True) -> None:
        if self.preview_panel:
            self.preview_panel.show_loading(text, keep_current=keep_current)

    def update_timeline(self, current_frame: int, total_frames: int) -> None:
        self._frame_count = max(0, int(total_frames))
        self._capture_bar_call("update_timeline", current_frame, total_frames)
        self._update_ui_state()

    def update_timeline_position(self, frame_index: int) -> None:
        self._capture_bar_call("update_timeline_position", frame_index)

    def refresh_timeline_tracks(self) -> None:
        self._capture_bar_call("refresh_timeline_tracks")

    def set_timeline_frame_context(self, text: str) -> None:
        self._timeline_frame_context = str(text or "").strip()
        self._capture_bar_call(
            "set_timeline_frame_context",
            self._timeline_frame_context,
        )

    def update_frame_count_display(self, frame_count: int) -> None:
        if self.statistics_panel:
            self.statistics_panel.update_frame_count_display(frame_count)

    def update_statistics(self, stats: Dict[str, Any]) -> None:
        if self.statistics_panel:
            self.statistics_panel.update_statistics(stats)

    def update_info_message(self, message: str) -> None:
        # The source section already shows its own status line; repeating it
        # in "Information" only duplicated the same sentence twice in one tab.
        # Timeline errors are surfaced in both places on purpose (see below).
        if message and str(message).strip() == self._source_status_text:
            return
        self._show_info_message(message)

    def _show_info_message(self, message: str) -> None:
        if self.statistics_panel:
            self.statistics_panel.update_info_message(message)

    def update_output_path(self, path: str) -> None:
        if self.statistics_panel:
            self.statistics_panel.update_output_path(path)

    def set_source_status(self, text: str) -> None:
        self._source_status_text = str(text or "").strip()
        if self.source_panel:
            self.source_panel.set_source_status(text)
        if self.preview_panel:
            self.preview_panel.set_status(text)

    def set_source_busy(self, busy: bool, message: str = "") -> None:
        if self.source_panel:
            self.source_panel.set_source_busy(busy, message)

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
        del mode_name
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

    def update_recording_strategy(self, strategy_name: str) -> None:
        self.set_recording_strategy(strategy_name)

    def set_playback_speed(self, speed: float) -> None:
        self._capture_bar_call("set_playback_speed", speed)

    def set_loop_playback(self, enabled: bool) -> None:
        self._capture_bar_call("set_loop_enabled", enabled)

    def retranslate_ui(self) -> None:
        self._retranslate_timeline_settings_action()
        self._retranslate_clip_group_window()
        self._publish_timeline_accessories()
        if self.clear_frames_btn:
            set_compact_icon(self.clear_frames_btn, self.tr("Очистить кадры"), glyph="trash",
                             tooltip=self.tr("Удалить все кадры из текущей сессии"))
        if self.storage_settings_btn:
            set_compact_icon(self.storage_settings_btn, self.tr("Хранилище проектов"), glyph="storage",
                             tooltip=self.tr("Место на диске, старые кадры и корзина проектов: "
                                             "открыть настройки хранилища"))
        if self.settings_group:
            self.settings_group.setTitle(self.tr("Параметры"))
        if self.fps_label_widget:
            self.fps_label_widget.setText(self.tr("FPS:"))
        if self.recording_strategy_label_widget:
            self.recording_strategy_label_widget.setText(self.tr("Способ записи:"))
        if self.fps_spinbox:
            self.fps_spinbox.setToolTip(
                self.tr("Частота захвата кадров в секунду")
            )
        if self.recording_strategy_combo:
            current_strategy = combo_current_recording_strategy(
                self.recording_strategy_combo
            )
            self.recording_strategy_combo.blockSignals(True)
            populate_recording_strategy_combo(
                self.recording_strategy_combo,
                self.tr,
                current_strategy,
            )
            self.recording_strategy_combo.blockSignals(False)
            self.recording_strategy_combo.setToolTip(
                self.tr("Выберите запись по таймеру или по событиям ввода")
            )
        if self.buffer_settings_btn:
            self.buffer_settings_btn.setText(self.tr("Кэш кадров"))
            self.buffer_settings_btn.setToolTip(
                self.tr("Максимум памяти для адаптивного кэша; кадры сохраняются на диск")
            )
        if self.advanced_settings_btn:
            self.advanced_settings_btn.setText(self.tr("Расширенные"))
        if self.preview_panel:
            self.preview_panel.retranslate_ui()
        if self.capture_bar:
            self._capture_bar_call("retranslate_ui")
        if self.source_panel:
            self.source_panel.retranslate_ui()
            self.source_panel.set_recording_strategy(self._recording_strategy)
        if self.export_panel:
            self.export_panel.retranslate_ui()
        if self.statistics_panel:
            self.statistics_panel.retranslate_ui()


def _qt_object_is_valid(obj: object) -> bool:
    if obj is None:
        return False
    if not isinstance(obj, QObject):
        return True
    if shiboken6 is None:
        return True
    try:
        return bool(shiboken6.isValid(obj))
    except RuntimeError:
        return False
    except Exception:
        logger.exception("Could not validate Qt object lifetime: %r", obj)
        return True


def _is_deleted_qt_object_error(exc: RuntimeError) -> bool:
    message = str(exc).lower()
    return "already deleted" in message or "c++ object" in message

