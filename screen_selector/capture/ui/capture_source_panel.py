"""Source selection panel for screen, camera, file, image sequence, and URL capture."""

from __future__ import annotations

from ui_common.compact_icons import set_compact_icon

from ui_common import notifications
from ui_common.combobox import set_combo_item_enabled

import json
import logging
from pathlib import Path
from typing import Iterable, Optional
from shiboken6 import isValid
from PySide6.QtCore import (
    QCoreApplication,
    QT_TRANSLATE_NOOP,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QGroupBox,
    QHBoxLayout,
    QLineEdit,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)
from screen_selector.shared.translation import TranslationManager
from screph_process import platform_support
from screph_process.platform_support import supports_screen_capture, supports_action_recording, supports_live_source_capture
from ..platform_messages import screen_capture_unavailable_message, live_source_unavailable_message
from screen_selector.capture.domain.capture_settings import CaptureScopeSettings
from screen_selector.capture.domain.media_source_history import (
    GLOBAL_MEDIA_SOURCE_PROJECT_KEY,
    MediaSourceHistoryStore,
    media_source_project_key,
    media_source_project_label,
)
from screen_selector.capture.domain.external_sources import (
    MediaSourceSpec,
    normalize_media_source_specs,
    serialize_media_source_specs,
)
from . import capture_ui_tokens as tokens
from .mode_catalog import (
    combo_current_recording_strategy,
    populate_recording_strategy_combo,
)
from .scope_picker import CaptureScopePicker
from . import media_source_picker
from .source_presentation import format_source_selection, plain_tooltip_html


logger = logging.getLogger(__name__)


class _BusySpinner(QWidget):
    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._angle = 0
        self._running = False
        self._timer = QTimer(self)
        self._timer.setInterval(80)
        self._timer.timeout.connect(self._tick)
        self.setFixedSize(18, 18)
        self.hide()

    def sizeHint(self) -> QSize:
        return QSize(18, 18)

    def set_running(self, running: bool) -> None:
        running = bool(running)
        if self._running == running:
            self.setVisible(running)
            return
        self._running = running
        self.setVisible(running)
        if running:
            self._timer.start()
        else:
            self._timer.stop()
        self.update()

    def is_running(self) -> bool:
        return self._running

    def _tick(self) -> None:
        self._angle = (self._angle + 30) % 360
        self.update()

    def paintEvent(self, event) -> None:
        del event
        if not self._running:
            return
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.translate(self.width() / 2, self.height() / 2)
            painter.rotate(self._angle)
            radius = min(self.width(), self.height()) / 2 - 2
            for index in range(12):
                alpha = int(55 + (200 * (index + 1) / 12))
                color = self.palette().highlight().color()
                color.setAlpha(alpha)
                painter.setPen(
                    QPen(
                        color,
                        2,
                        Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.RoundCap,
                    )
                )
                painter.drawLine(0, int(-radius), 0, int(-radius + 4))
                painter.rotate(30)


class CaptureSourcePanel(QWidget):
    """Source selection, source-specific settings and import feedback."""

    recording_strategy_changed = Signal(str)
    action_cv_delegate_changed = Signal(bool)
    action_cv_manual_run_requested = Signal()
    action_cv_cancel_requested = Signal()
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
    preview_requested = Signal()
    calibration_requested = Signal()
    action_recording_requested = Signal()
    capture_scope_changed = Signal(str)
    capture_scope_target_changed = Signal(dict)
    capture_scope_cursor_changed = Signal(bool)

    SOURCE_TYPES = (
        ("screen", QT_TRANSLATE_NOOP("CaptureSourcePanel", "Экран")),
        ("camera", QT_TRANSLATE_NOOP("CaptureSourcePanel", "Камера")),
        (
            "media_files",
            QT_TRANSLATE_NOOP("CaptureSourcePanel", "Файлы / папки"),
        ),
        ("stream", QT_TRANSLATE_NOOP("CaptureSourcePanel", "Поток / URL")),
    )
    STATIC_SOURCE_TYPES = {"media_files", "video_file", "image_sequence"}
    BACKENDS = (
        ("auto", "Auto"),
        ("msmf", "MSMF"),
        ("dshow", "DirectShow"),
        ("ffmpeg", "FFmpeg"),
        ("gstreamer", "GStreamer"),
    )

    def __init__(
        self,
        translation_manager: Optional[TranslationManager] = None,
        parent: Optional[QWidget] = None,
        *, settings_manager=None,
    ) -> None:
        super().__init__(parent)
        self.translation_manager = translation_manager
        self.settings_manager = settings_manager
        self.group: Optional[QGroupBox] = None
        self.row_layout: Optional[QHBoxLayout] = None
        self.recording_strategy_label: Optional[QLabel] = None
        self.source_type_label: Optional[QLabel] = None
        self.action_cv_delegate_chk: Optional[QCheckBox] = None
        self.action_cv_run_btn: Optional[QPushButton] = None
        self.action_cv_busy_spinner: Optional[_BusySpinner] = None
        self.camera_index_label: Optional[QLabel] = None
        self.backend_label: Optional[QLabel] = None
        self.source_selection_label: Optional[QLineEdit] = None
        self.source_busy_spinner: Optional[_BusySpinner] = None
        self.stream_url_label: Optional[QLabel] = None
        self.recording_strategy_combo: Optional[QComboBox] = None
        self.source_type_combo: Optional[QComboBox] = None
        self.backend_combo: Optional[QComboBox] = None
        self.camera_index_spin: Optional[QSpinBox] = None
        self.stream_url_edit: Optional[QLineEdit] = None
        self.auto_start_stream_chk: Optional[QCheckBox] = None
        self.preview_btn: Optional[QPushButton] = None
        self.browse_btn: Optional[QPushButton] = None
        self.start_stream_btn: Optional[QPushButton] = None
        self.stop_stream_btn: Optional[QPushButton] = None


        self._last_browse_directory = ""
        self._selected_source_specs: list[MediaSourceSpec] = []
        self._media_history_store = MediaSourceHistoryStore()
        self._media_project_key = GLOBAL_MEDIA_SOURCE_PROJECT_KEY
        self._media_project_label = media_source_project_label(None, "")
        self._stream_state = "stopped"
        self._source_status = ""
        self._unavailable_source_message = ""
        self._source_busy = False
        self._source_busy_message = ""
        self._hint_text = ""
        self._compact_mode = False
        self._action_cv_running = False
        self._calibration_available = False
        self._action_recording_available = False
        self._setup_ui()
        self.retranslate_ui()
        self._sync_visibility()

    def _setup_ui(self) -> None:
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.group = QGroupBox(self)
        group_layout = QVBoxLayout(self.group)
        group_layout.setContentsMargins(*tokens.MARGINS)
        group_layout.setSpacing(4)

        # Keep shared actions separate from source-specific settings so that
        # a URL or a recording strategy cannot push them outside a dock.
        self.row_layout = QHBoxLayout()
        self.row_layout.setContentsMargins(0, 0, 0, 0)
        self.row_layout.setSpacing(tokens.SPACING)

        self.source_type_label = QLabel(self.group)
        self.row_layout.addWidget(self.source_type_label)

        self.source_type_combo = QComboBox(self.group)
        self.source_type_combo.setMinimumWidth(150)
        self.source_type_combo.currentIndexChanged.connect(self._on_source_type_changed)
        self.row_layout.addWidget(self.source_type_combo)

        self.action_recording_btn = QPushButton(self.group)
        self.action_recording_btn.setObjectName("captureActionRecording")
        self.action_recording_btn.clicked.connect(self.action_recording_requested.emit)
        self.row_layout.addWidget(self.action_recording_btn)
        self.row_layout.addStretch(1)

        self.preview_btn = QPushButton(self.group)
        set_compact_icon(
            self.preview_btn, self.tr("Предпросмотр источника"), glyph="eye"
        )
        self.preview_btn.clicked.connect(self.preview_requested.emit)
        self.row_layout.addWidget(self.preview_btn)

        self.browse_btn = QPushButton(self.group)
        set_compact_icon(
            self.browse_btn, self.tr("Выбрать файлы и папки"), glyph="folder-open"
        )
        self.browse_btn.clicked.connect(self._on_browse_clicked)
        self.row_layout.addWidget(self.browse_btn)
        from application_test_lab.context_help import DemoHelpButton
        self.demonstration_help_button = DemoHelpButton("recording", self.settings_manager, self.group)
        self.row_layout.addWidget(self.demonstration_help_button)
        group_layout.addLayout(self.row_layout)

        self.source_options = QWidget(self.group)
        self.options_layout = QHBoxLayout(self.source_options)
        self.options_layout.setContentsMargins(0, 0, 0, 0)
        self.options_layout.setSpacing(tokens.SPACING)

        self.recording_strategy_label = QLabel(self.group)
        self.options_layout.addWidget(self.recording_strategy_label)

        self.recording_strategy_combo = QComboBox(self.group)
        self.recording_strategy_combo.setMinimumWidth(155)
        self.recording_strategy_combo.currentIndexChanged.connect(
            self._on_recording_strategy_changed
        )
        self.options_layout.addWidget(self.recording_strategy_combo)

        self.action_cv_delegate_chk = QCheckBox(self.group)
        self.action_cv_delegate_chk.toggled.connect(
            self.action_cv_delegate_changed.emit
        )
        self.options_layout.addWidget(self.action_cv_delegate_chk)

        self.action_cv_run_btn = QPushButton(self.group)
        self.action_cv_run_btn.clicked.connect(self._on_action_cv_run_button_clicked)
        self.options_layout.addWidget(self.action_cv_run_btn)

        self.action_cv_busy_spinner = _BusySpinner(self.group)
        self.options_layout.addWidget(self.action_cv_busy_spinner)

        self.camera_index_label = QLabel(self.group)
        self.options_layout.addWidget(self.camera_index_label)

        self.camera_index_spin = QSpinBox(self.group)
        # The owner only sets a minimum; use QSpinBox's native integer ceiling.
        self.camera_index_spin.setRange(0, 2**31 - 1)
        self.camera_index_spin.valueChanged.connect(self.camera_index_changed.emit)
        self.options_layout.addWidget(self.camera_index_spin)

        self.backend_label = QLabel(self.group)
        self.options_layout.addWidget(self.backend_label)

        self.backend_combo = QComboBox(self.group)
        self.backend_combo.currentIndexChanged.connect(self._on_backend_changed)
        self.options_layout.addWidget(self.backend_combo)

        self.auto_start_stream_chk = QCheckBox(self.group)
        self.auto_start_stream_chk.toggled.connect(self.auto_start_stream_changed.emit)
        self.options_layout.addWidget(self.auto_start_stream_chk)
        self.options_layout.addStretch(1)

        self.start_stream_btn = QPushButton(self.group)
        set_compact_icon(
            self.start_stream_btn, self.tr("Запустить поток"), glyph="play"
        )
        self.start_stream_btn.setObjectName("captureLiveStart")
        self.start_stream_btn.clicked.connect(self.start_stream_requested.emit)
        self.options_layout.addWidget(self.start_stream_btn)

        self.stop_stream_btn = QPushButton(self.group)
        set_compact_icon(
            self.stop_stream_btn, self.tr("Остановить поток"), glyph="stop"
        )
        self.stop_stream_btn.setObjectName("captureLiveStop")
        self.stop_stream_btn.clicked.connect(self.stop_stream_requested.emit)
        self.options_layout.addWidget(self.stop_stream_btn)
        group_layout.addWidget(self.source_options)

        self.calibration_row = QWidget(self.group)
        calibration_layout = QHBoxLayout(self.calibration_row)
        calibration_layout.setContentsMargins(0, 0, 0, 0)
        self.calibration_btn = QPushButton(self.calibration_row)
        self.calibration_btn.setObjectName("captureCameraCalibration")
        self.calibration_btn.clicked.connect(self.calibration_requested.emit)
        calibration_layout.addWidget(self.calibration_btn)
        calibration_layout.addStretch()
        group_layout.addWidget(self.calibration_row)

        # A read-only field keeps long names selectable and keyboard-scrollable
        # without making the entire panel as wide as the filename.
        self.source_selection_label = QLineEdit(self.group)
        self.source_selection_label.setObjectName("captureSourceSelection")
        self.source_selection_label.setReadOnly(True)
        group_layout.addWidget(self.source_selection_label)

        self.stream_address = QWidget(self.group)
        self.address_layout = QHBoxLayout(self.stream_address)
        self.address_layout.setContentsMargins(0, 0, 0, 0)
        self.stream_url_label = QLabel(self.stream_address)
        self.address_layout.addWidget(self.stream_url_label)
        self.stream_url_edit = QLineEdit(self.stream_address)
        self.stream_url_edit.setPlaceholderText("rtsp://, http://, udp:// ...")
        self.stream_url_edit.editingFinished.connect(
            lambda: self.stream_url_changed.emit(self.stream_url_edit.text().strip())
        )
        self.address_layout.addWidget(self.stream_url_edit, 1)
        group_layout.addWidget(self.stream_address)

        self.scope_picker = CaptureScopePicker(self.group)
        self.scope_picker.mode_changed.connect(self.capture_scope_changed.emit)
        self.scope_picker.target_changed.connect(self.capture_scope_target_changed.emit)
        self.scope_picker.cursor_changed.connect(self.capture_scope_cursor_changed.emit)
        group_layout.addWidget(self.scope_picker)

        self.status_row = QWidget(self.group)
        self.status_layout = QHBoxLayout(self.status_row)
        self.status_layout.setContentsMargins(0, 0, 0, 0)
        self.source_busy_spinner = _BusySpinner(self.status_row)
        self.status_layout.addWidget(self.source_busy_spinner)
        self.source_status_label = QLineEdit(self.status_row)
        self.source_status_label.setObjectName("captureSourceStatus")
        self.source_status_label.setReadOnly(True)
        self.source_status_label.setFrame(False)
        self.source_status_label.setStyleSheet("QLineEdit { background: transparent; }")
        self.status_layout.addWidget(self.source_status_label, 1)
        self.cancel_import_btn = QPushButton(self.status_row)
        self.cancel_import_btn.setObjectName("captureCancelImport")
        self.cancel_import_btn.clicked.connect(self.cancel_import_requested.emit)
        self.status_layout.addWidget(self.cancel_import_btn)
        group_layout.addWidget(self.status_row)

        layout.addWidget(self.group)

    def set_compact_mode(self, enabled: bool = True) -> None:
        self._compact_mode = bool(enabled)
        c = self._compact_mode
        self.scope_picker.set_compact_mode(c)
        self.group.layout().setContentsMargins(*tokens.margins(c))
        self.group.layout().setSpacing(tokens.spacing(c))
        for row in (
            self.row_layout, self.options_layout, self.address_layout, self.status_layout,
        ):
            row.setSpacing(tokens.spacing(c))

    def set_capture_scope_settings(self, settings: CaptureScopeSettings) -> None:
        self.scope_picker.set_settings(settings)

    def get_capture_scope_settings(self) -> CaptureScopeSettings:
        return self.scope_picker.get_settings()

    def _on_recording_strategy_changed(self, index: int) -> None:
        if self.recording_strategy_combo is None:
            return
        strategy = self.recording_strategy_combo.itemData(index)
        if strategy:
            self.recording_strategy_changed.emit(str(strategy))

    def _on_source_type_changed(self, index: int) -> None:
        if self.source_type_combo is None:
            return
        source_type = self.source_type_combo.itemData(index)
        if source_type:
            self.source_type_changed.emit(str(source_type))
        self._sync_visibility()

    def _on_backend_changed(self, index: int) -> None:
        if self.backend_combo is None:
            return
        backend = self.backend_combo.itemData(index)
        if backend:
            self.backend_changed.emit(backend)

    def open_source_manager_dialog(self) -> bool:
        import time
        logger.info("[PERF] open_source_manager_dialog started")
        current_source_type = self.current_source_type()
        if current_source_type not in self.STATIC_SOURCE_TYPES:
            logger.error(
                "Capture source manager requested for unsupported source type: %s",
                current_source_type,
            )
            raise RuntimeError(
                self.tr(
                    "Менеджер источников доступен только для медиафайлов и последовательностей изображений."
                )
            )

        t_init_start = time.perf_counter()
        dialog = media_source_picker._MediaSourcePickerDialog(
            self._last_browse_directory,
            initial_sources=self._selected_source_specs,
            backend=self.current_backend(),
            history_store=self._media_history_store,
            project_key=self._media_project_key,
            project_label=self._media_project_label,
            parent=self,
        )
        logger.info(f"[PERF] _MediaSourcePickerDialog initialized in {time.perf_counter() - t_init_start:.4f}s")

        try:
            t_exec_start = time.perf_counter()
            res = dialog.exec()
            logger.info(f"[PERF] dialog.exec() finished in {time.perf_counter() - t_exec_start:.4f}s")

            if res != QDialog.DialogCode.Accepted:
                logger.info("Capture source manager closed without selection changes.")
                return False
            specs = dialog.selected_sources()
            if not specs:
                logger.warning("Capture source manager accepted without selected sources.")
                return False
            self._last_browse_directory = self._directory_for_specs(specs)
            self.open_source_requested.emit(
                "media_files",
                serialize_media_source_specs(specs),
            )
            return True
        finally:
            if isValid(dialog):
                dialog.deleteLater()

    def _on_browse_clicked(self) -> None:
        try:
            self.open_source_manager_dialog()
        except Exception as exc:
            logger.exception("Failed to open capture source manager dialog.")
            notifications.warning(
                self,
                self.tr("Ошибка"),
                self.tr(
                    "Не удалось открыть менеджер источников capture: {error}"
                ).format(error=exc),
            )

    def current_source_type(self) -> str:
        if self.source_type_combo is None:
            return "screen"
        return str(self.source_type_combo.currentData() or "screen")

    def current_recording_strategy(self) -> str:
        return combo_current_recording_strategy(self.recording_strategy_combo)

    def current_source_path(self) -> str:
        if not self._selected_source_specs:
            return ""
        return json.dumps(
            serialize_media_source_specs(self._selected_source_specs),
            ensure_ascii=False,
        )

    def current_backend(self) -> str:
        if self.backend_combo is None:
            return "auto"
        return str(self.backend_combo.currentData() or "auto")

    def set_recording_strategy(self, strategy_name: str) -> None:
        if self.recording_strategy_combo is None:
            return
        self.recording_strategy_combo.blockSignals(True)
        populate_recording_strategy_combo(
            self.recording_strategy_combo,
            lambda text: QCoreApplication.translate("UIComponentsManager", text),
            strategy_name,
        )
        self.recording_strategy_combo.blockSignals(False)

    def set_source_type(self, source_type: str) -> None:
        if self.source_type_combo is None:
            return
        normalized_source_type = self._normalize_source_type(source_type)
        if (
            normalized_source_type == "screen"
            and not supports_screen_capture()
            and self.source_type_combo.findData("screen") < 0
        ):
            self.source_type_combo.addItem(
                QCoreApplication.translate(
                    "CaptureSourcePanel",
                    "Экран (недоступен на этой платформе)",
                ),
                "screen",
            )
            set_combo_item_enabled(
                self.source_type_combo, self.source_type_combo.count() - 1, False
            )
        for index in range(self.source_type_combo.count()):
            if self.source_type_combo.itemData(index) == normalized_source_type:
                self.source_type_combo.blockSignals(True)
                self.source_type_combo.setCurrentIndex(index)
                self.source_type_combo.blockSignals(False)
                break
        self._sync_visibility()

    def set_source_path(self, source_path: object) -> None:
        self._selected_source_specs = normalize_media_source_specs(source_path)
        text, tooltip = format_source_selection(self._selected_source_specs)
        if self.source_selection_label is None:
            return
        self.source_selection_label.setText(text)
        self.source_selection_label.setCursorPosition(0)
        self.source_selection_label.setToolTip(
            plain_tooltip_html(tooltip)
            if tooltip
            else self.tr("После выбора здесь будет показан краткий список источников.")
        )

    def set_active_project_context(
        self,
        project_file_path: str | Path | None,
        project_name: str | None = "",
    ) -> None:
        project_key = media_source_project_key(project_file_path, project_name)
        project_label = media_source_project_label(project_file_path, project_name)
        if (
            project_key == self._media_project_key
            and project_label == self._media_project_label
        ):
            return
        self._media_project_key = project_key
        self._media_project_label = project_label
        current_sources = self._media_history_store.current_sources(project_key)
        self.set_source_path(current_sources)
        if current_sources:
            self._last_browse_directory = self._directory_for_specs(current_sources)

    @staticmethod
    def _normalize_source_type(source_type: str) -> str:
        if source_type in {"video_file", "image_sequence"}:
            return "media_files"
        return source_type or "screen"

    @staticmethod
    def _directory_for_specs(specs: Iterable[MediaSourceSpec]) -> str:
        for spec in specs:
            path = Path(spec.path)
            if path.is_dir():
                return str(path)
            if path.parent:
                return str(path.parent)
        return ""

    def set_stream_url(self, stream_url: str) -> None:
        if self.stream_url_edit is None:
            return
        self.stream_url_edit.blockSignals(True)
        self.stream_url_edit.setText(stream_url or "")
        self.stream_url_edit.blockSignals(False)

    def set_action_cv_delegate_enabled(self, enabled: bool) -> None:
        if self.action_cv_delegate_chk is None:
            return
        self.action_cv_delegate_chk.blockSignals(True)
        self.action_cv_delegate_chk.setChecked(bool(enabled))
        self.action_cv_delegate_chk.blockSignals(False)

    def set_camera_index(self, camera_index: int) -> None:
        if self.camera_index_spin is None:
            return
        self.camera_index_spin.blockSignals(True)
        self.camera_index_spin.setValue(max(0, int(camera_index)))
        self.camera_index_spin.blockSignals(False)

    def set_backend(self, backend: str) -> None:
        if self.backend_combo is None:
            return
        for index in range(self.backend_combo.count()):
            if self.backend_combo.itemData(index) == backend:
                self.backend_combo.blockSignals(True)
                self.backend_combo.setCurrentIndex(index)
                self.backend_combo.blockSignals(False)
                return

    def set_auto_start_stream(self, enabled: bool) -> None:
        if self.auto_start_stream_chk is None:
            return
        self.auto_start_stream_chk.blockSignals(True)
        self.auto_start_stream_chk.setChecked(bool(enabled))
        self.auto_start_stream_chk.blockSignals(False)

    def set_stream_state(self, state: str) -> None:
        if state not in {"stopped", "starting", "playing", "stopping", "shutdown_blocked"}:
            raise ValueError("Unknown live stream state")
        self._stream_state = state
        if self.start_stream_btn:
            self.start_stream_btn.setEnabled(state == "stopped" and supports_live_source_capture())
        if self.stop_stream_btn:
            self.stop_stream_btn.setEnabled(state in {"starting", "playing"})
        self._update_source_feedback()

    def set_source_status(self, text: str) -> None:
        self._source_status = text or ""
        self._update_source_feedback()
        self._update_tooltips()

    def set_source_busy(self, busy: bool, message: str = "") -> None:
        self._source_busy = bool(busy)
        self._source_busy_message = str(message or "").strip()
        self._update_source_feedback()
        self._update_tooltips()

    def _update_source_feedback(self) -> None:
        busy = self._source_busy
        message = self._source_busy_message if busy else self._source_status
        if not busy and self._stream_state == "starting":
            message = self.tr("Подключение источника… Стоп отменяет запрос.")
        elif not busy and self._stream_state == "stopping":
            message = self.tr("Остановка источника… Ожидание завершения отдельного процесса.")
        if self._stream_state == "shutdown_blocked":
            message = self.tr("Завершение live-процесса не подтверждено. Новый запуск заблокирован.")
        self.source_status_label.setText(message)
        self.source_status_label.setCursorPosition(0)
        self.source_status_label.setToolTip(plain_tooltip_html(message) if message else "")
        self.source_busy_spinner.set_running(busy)
        self.cancel_import_btn.setVisible(busy)
        self.status_row.setVisible(bool(message) or busy)
        self.browse_btn.setEnabled(not busy)

    def _sync_visibility(self) -> None:
        source_type = self.current_source_type()
        self.calibration_row.setVisible(self._calibration_available and source_type != "screen")
        is_camera = source_type == "camera"
        is_stream = source_type == "stream"
        is_static = source_type in self.STATIC_SOURCE_TYPES
        is_screen = source_type == "screen" and supports_screen_capture()
        previous_unavailable_message = self._unavailable_source_message
        unavailable_message = (
            screen_capture_unavailable_message() if source_type == "screen"
            else live_source_unavailable_message() if is_camera or is_stream else ""
        )
        self._unavailable_source_message = unavailable_message
        if unavailable_message:
            if self._source_status != unavailable_message:
                self.set_source_status(unavailable_message)
        elif previous_unavailable_message and self._source_status == previous_unavailable_message:
            self.set_source_status("")

        screen_demo_available = is_screen and platform_support.current_platform() == "windows"
        self.demonstration_help_button.setVisible(screen_demo_available or is_static)
        if screen_demo_available or is_static:
            self.demonstration_help_button.set_topic("recording" if is_screen else "video")

        if self.recording_strategy_combo:
            self.recording_strategy_combo.setVisible(is_screen)
        if self.recording_strategy_label:
            self.recording_strategy_label.setVisible(is_screen)
        if self.action_cv_delegate_chk:
            self.action_cv_delegate_chk.setVisible(is_screen and supports_action_recording())
        if self.action_cv_run_btn:
            self.action_cv_run_btn.setVisible(is_screen and supports_action_recording())
        if self.action_cv_busy_spinner:
            self.action_cv_busy_spinner.set_running(is_screen and supports_action_recording() and self._action_cv_running)
        # A recording on the timeline is a folder of files: the next one starts from there as well.
        self.action_recording_btn.setVisible((is_screen or is_static) and self._action_recording_available)
        if self.camera_index_spin:
            self.camera_index_spin.setVisible(is_camera)
        if self.camera_index_label:
            self.camera_index_label.setVisible(is_camera)
        if self.backend_combo:
            self.backend_combo.setVisible(is_camera or is_stream)
        if self.backend_label:
            self.backend_label.setVisible(is_camera or is_stream)
        if self.source_selection_label:
            self.source_selection_label.setVisible(is_static)
        if self.stream_url_edit:
            self.stream_url_edit.setVisible(is_stream)
        if self.stream_url_label:
            self.stream_url_label.setVisible(is_stream)
        if self.auto_start_stream_chk:
            self.auto_start_stream_chk.setVisible(is_camera or is_stream)
        if self.browse_btn:
            self.browse_btn.setVisible(is_static)
        if self.start_stream_btn:
            self.start_stream_btn.setVisible(is_camera or is_stream)
        if self.auto_start_stream_chk:
            self.auto_start_stream_chk.setEnabled(supports_live_source_capture())
        if self.stop_stream_btn:
            self.stop_stream_btn.setVisible(is_camera or is_stream)

        self.scope_picker.setVisible(is_screen)
        self.source_options.setVisible(not is_static)
        self.stream_address.setVisible(is_stream)

        self.set_stream_state(self._stream_state)
        self._update_source_feedback()
        self._update_hint()

    def set_calibration_available(self, available: bool) -> None:
        """Project whole-program admission supplied by the Selector owner."""
        self._calibration_available = bool(available)
        self.calibration_btn.setEnabled(self._calibration_available)
        self.calibration_row.setVisible(self._calibration_available and self.current_source_type() != "screen")

    def set_action_recording_available(self, available: bool) -> None:
        """Recording into a folder belongs to the program mode that automates graphical interfaces."""
        self._action_recording_available = bool(available)
        self._sync_visibility()

    def _update_hint(self) -> None:
        source_type = self.current_source_type()
        hints = {
            "screen": self.tr("Экран использует встроенный захват приложения."),
            "camera": self.tr("Камера и поток работают через OpenCV VideoCapture."),
            "media_files": self.tr(
                "Выберите изображения, видео или папки с PNG, JPG, JPEG и BMP кадрами."
            ),
            "stream": self.tr("Поддерживаются RTSP, HTTP и другие URL, доступные OpenCV."),
        }
        self._hint_text = hints.get(source_type, "")
        self._update_tooltips()

    def _update_tooltips(self) -> None:
        tooltip = "\n".join(
            part
            for part in (
                self._source_busy_message if self._source_busy else "",
                self._source_status,
                self._hint_text,
            )
            if part
        )
        safe_tooltip = plain_tooltip_html(tooltip) if tooltip else ""
        for widget in (self.group, self.source_type_combo):
            if widget is not None:
                widget.setToolTip(safe_tooltip)
        if self.preview_btn is not None:
            set_compact_icon(
                self.preview_btn,
                self.tr("Предпросмотр источника"),
                glyph="eye",
                tooltip=safe_tooltip,
            )

    def _on_action_cv_run_button_clicked(self) -> None:
        if self._action_cv_running:
            self.action_cv_cancel_requested.emit()
        else:
            self.action_cv_manual_run_requested.emit()

    def set_action_cv_running(self, running: bool) -> None:
        self._action_cv_running = bool(running)
        self._sync_action_cv_run_button_text()
        self._sync_action_cv_run_button_tooltip()
        self._sync_visibility()

    def _sync_action_cv_run_button_text(self) -> None:
        if not self.action_cv_run_btn:
            return
        text = self.tr("Отмена") if self._action_cv_running else self.tr("Разметить VLM")
        self.action_cv_run_btn.setText(text)

    def _sync_action_cv_run_button_tooltip(self) -> None:
        if not self.action_cv_run_btn:
            return
        if self._action_cv_running:
            self.action_cv_run_btn.setToolTip(
                self.tr("Запросить остановку текущего анализа Action CV между действиями.")
            )
            return
        self.action_cv_run_btn.setToolTip(
            self.tr(
                "Заново запустить анализ Action CV для текущей записи. "
                "VLM: модель, которая анализирует изображения; старые Action CV артефакты этой записи будут очищены."
            )
        )

    def _apply_static_tooltips(self) -> None:
        strategy_tooltip = self.tr(
            "Выберите запись по таймеру или по событиям ввода. Action sequence работает только для источника «Экран»."
        )
        if self.recording_strategy_combo:
            self.recording_strategy_combo.setToolTip(strategy_tooltip)
        if self.recording_strategy_label:
            self.recording_strategy_label.setToolTip(strategy_tooltip)
        if self.camera_index_spin:
            self.camera_index_spin.setToolTip(
                self.tr(
                    "Индекс камеры OpenCV. Обычно 0 — встроенная или первая камера, 1 и выше — внешние устройства."
                )
            )
        if self.backend_combo:
            self.backend_combo.setToolTip(
                self.tr(
                    "Backend OpenCV для камеры и URL-потоков. Auto подходит по умолчанию; MSMF, DirectShow, "
                    "FFmpeg или GStreamer могут помочь, если источник открывается нестабильно."
                )
            )
        if self.stream_url_edit:
            self.stream_url_edit.setToolTip(
                self.tr(
                    "URL live-потока, например RTSP, HTTP или UDP-адрес, который поддерживает выбранный backend."
                )
            )
        if self.auto_start_stream_chk:
            self.auto_start_stream_chk.setToolTip(
                self.tr(
                    "Сохраняет предпочтение автостарта для камеры или потока. Поток можно запустить вручную кнопкой «Старт»."
                )
            )
        if self.action_cv_delegate_chk:
            self.action_cv_delegate_chk.setToolTip(
                self.tr(
                    "После остановки записи по событиям ввода подготовит кадры действий для Action CV. "
                    "VLM анализирует privacy-prepared изображения, а найденные кандидаты остаются на проверке."
                )
            )
        self._sync_action_cv_run_button_tooltip()
        if self.browse_btn:
            set_compact_icon(
                self.browse_btn,
                self.tr("Выбрать файлы и папки"),
                glyph="folder-open",
                tooltip=self.tr(
                    "Выбрать поддерживаемые изображения, видео и папки с изображениями."
                ),
            )
        if self.start_stream_btn:
            set_compact_icon(
                self.start_stream_btn,
                self.tr("Запустить поток"),
                glyph="play",
                tooltip=self.tr(
                    "Открыть камеру или URL-поток через OpenCV и показать live-preview."
                ),
            )
        if self.stop_stream_btn:
            set_compact_icon(
                self.stop_stream_btn,
                self.tr("Остановить поток"),
                glyph="stop",
                tooltip=self.tr(
                    "Остановить live-источник и освободить камеру или сетевой поток."
                ),
            )

    def retranslate_ui(self) -> None:
        self.calibration_btn.setText(self.tr("Калибровка камеры…"))
        self.calibration_btn.setToolTip(self.tr("Собрать кадры мишени, рассчитать оптику и проверить профиль камеры."))
        self.action_recording_btn.setText(self.tr("Запись в папку…"))
        self.action_recording_btn.setToolTip(self.tr(
            "Записать действия и снимки окна этого или другого компьютера в отдельную папку и добавить запись "
            "на таймлайн клипом с описанием для агента."))
        self.cancel_import_btn.setText(self.tr("Отмена"))
        self.cancel_import_btn.setToolTip(self.tr("Отменить загрузку источников кадров."))
        self.source_selection_label.setAccessibleName(self.tr("Файлы / папки"))
        if self.group:
            self.group.setTitle(self.tr("Источник"))
        if self.recording_strategy_label:
            self.recording_strategy_label.setText(self.tr("Способ записи:"))
        if self.source_type_label:
            self.source_type_label.setText(self.tr("Источник:"))
        if self.camera_index_label:
            self.camera_index_label.setText(self.tr("Камера:"))
        if self.backend_label:
            self.backend_label.setText(self.tr("Backend:"))
        if self.stream_url_label:
            self.stream_url_label.setText(self.tr("URL:"))

        current_source_type = self._normalize_source_type(self.current_source_type())
        source_types = self.SOURCE_TYPES
        if not supports_screen_capture():
            source_types = tuple(
                item for item in source_types if item[0] != "screen"
            )
        if self.source_type_combo:
            self.source_type_combo.blockSignals(True)
            self.source_type_combo.clear()
            for source_type, label in source_types:
                self.source_type_combo.addItem(
                    QCoreApplication.translate("CaptureSourcePanel", label),
                    source_type,
                )
                if source_type in {"camera", "stream"} and not supports_live_source_capture():
                    index = self.source_type_combo.count() - 1
                    set_combo_item_enabled(self.source_type_combo, index, False)
                    self.source_type_combo.setItemData(
                        index, live_source_unavailable_message(), Qt.ItemDataRole.ToolTipRole,
                    )
            if current_source_type == "screen" and not supports_screen_capture():
                self.source_type_combo.addItem(
                    QCoreApplication.translate(
                        "CaptureSourcePanel",
                        "Экран (недоступен на этой платформе)",
                    ),
                    "screen",
                )
                set_combo_item_enabled(
                    self.source_type_combo, self.source_type_combo.count() - 1, False
                )
            for index in range(self.source_type_combo.count()):
                if self.source_type_combo.itemData(index) == current_source_type:
                    self.source_type_combo.setCurrentIndex(index)
                    break
            self.source_type_combo.blockSignals(False)
            if self.source_type_combo.currentIndex() < 0 and self.source_type_combo.count():
                self.source_type_combo.setCurrentIndex(0)

        current_strategy = self.current_recording_strategy()
        if self.recording_strategy_combo:
            self.recording_strategy_combo.blockSignals(True)
            populate_recording_strategy_combo(
                self.recording_strategy_combo,
                lambda text: QCoreApplication.translate("UIComponentsManager", text),
                current_strategy,
            )
            self.recording_strategy_combo.blockSignals(False)

        current_backend = (
            str(self.backend_combo.currentData() or "auto") if self.backend_combo else "auto"
        )
        if self.backend_combo:
            self.backend_combo.blockSignals(True)
            self.backend_combo.clear()
            for backend_key, label in self.BACKENDS:
                self.backend_combo.addItem(label, backend_key)
            for index in range(self.backend_combo.count()):
                if self.backend_combo.itemData(index) == current_backend:
                    self.backend_combo.setCurrentIndex(index)
                    break
            self.backend_combo.blockSignals(False)

        self.scope_picker.retranslate_ui()

        if self.auto_start_stream_chk:
            self.auto_start_stream_chk.setText(self.tr("Автостарт"))
        if self.action_cv_delegate_chk:
            self.action_cv_delegate_chk.setText(self.tr("Делегировать разметку VLM"))
        self._sync_action_cv_run_button_text()
        if self.preview_btn:
            set_compact_icon(
                self.preview_btn, self.tr("Предпросмотр источника"), glyph="eye"
            )
        if self.browse_btn:
            set_compact_icon(
                self.browse_btn, self.tr("Выбрать файлы и папки"), glyph="folder-open"
            )
        if self.start_stream_btn:
            set_compact_icon(
                self.start_stream_btn, self.tr("Запустить поток"), glyph="play"
            )
        if self.stop_stream_btn:
            set_compact_icon(
                self.stop_stream_btn, self.tr("Остановить поток"), glyph="stop"
            )

        self._apply_static_tooltips()
        self.set_source_path(self._selected_source_specs)
        self._update_hint()
        self._sync_visibility()
