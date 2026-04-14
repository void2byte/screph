from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QLabel,
    QLineEdit,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from screen_selector.capture.domain.capture_settings import CaptureSettings
from screen_selector.capture.ui.mode_catalog import (
    combo_current_mode,
    populate_mode_combo,
    set_combo_mode,
)
from screen_selector.cv.timeline.settings import (
    load_timeline_settings,
    save_timeline_settings,
)
from screen_selector.cv.panel.capture_bar import refresh_capture_bar


class CaptureSettingsTab(QWidget):
    settings_changed = Signal()

    SOURCE_TYPES = (
        ("screen", "Экран"),
        ("camera", "Камера"),
        ("video_file", "Видео файл"),
        ("image_sequence", "Папка кадров"),
        ("stream", "Поток / URL"),
    )
    BACKENDS = (
        ("auto", "Auto"),
        ("msmf", "MSMF"),
        ("dshow", "DirectShow"),
        ("ffmpeg", "FFmpeg"),
        ("gstreamer", "GStreamer"),
    )

    def __init__(self, settings_manager=None, parent=None):
        super().__init__(parent)
        self.settings_manager = settings_manager
        self._building = False
        self.capture_settings = self._resolve_capture_settings()
        self.timeline_settings = load_timeline_settings()
        self._setup_ui()
        self.load_settings()
        self._connect_signals()

    def _resolve_capture_settings(self) -> CaptureSettings:
        app = QApplication.instance()
        if app is not None:
            for widget in app.topLevelWidgets():
                capture_widget = getattr(widget, "screen_capture_widget", None)
                try:
                    if capture_widget and hasattr(capture_widget, "controller"):
                        return capture_widget.controller.model.capture_settings
                except Exception:
                    continue
        return CaptureSettings()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        layout.addWidget(scroll)

        content = QWidget(scroll)
        self.content_layout = QVBoxLayout(content)
        self.content_layout.setContentsMargins(12, 12, 12, 12)
        self.content_layout.setSpacing(8)

        intro = QLabel(
            self.tr(
                "Эта вкладка управляет capture-панелью: источником, записью, playback и автосохранением. "
                "Параметры сохраняются в runtime-настройках capture."
            ),
            content,
        )
        intro.setWordWrap(True)
        self.content_layout.addWidget(intro)

        self.source_type_combo = QComboBox(content)
        for key, label in self.SOURCE_TYPES:
            self.source_type_combo.addItem(self.tr(label), key)

        self.camera_index_spin = QSpinBox(content)
        self.camera_index_spin.setRange(0, 16)

        self.backend_combo = QComboBox(content)
        for key, label in self.BACKENDS:
            self.backend_combo.addItem(label, key)

        self.source_path_edit = QLineEdit(content)
        self.stream_url_edit = QLineEdit(content)
        self.auto_start_stream_chk = QCheckBox(self.tr("Автостарт live-источника"), content)

        self.fps_spin = QSpinBox(content)
        self.fps_spin.setRange(1, 60)

        self.mode_combo = QComboBox(content)

        self.playback_speed_spin = QDoubleSpinBox(content)
        self.playback_speed_spin.setRange(0.25, 5.0)
        self.playback_speed_spin.setSingleStep(0.25)
        self.playback_speed_spin.setSuffix("x")

        self.loop_playback_chk = QCheckBox(self.tr("Зациклить playback"), content)
        self.auto_save_chk = QCheckBox(self.tr("Автосохранение"), content)
        self.timeline_enabled_chk = QCheckBox(
            self.tr("Включить расширенный таймлайн"),
            content,
        )
        self.timeline_impl_combo = QComboBox(content)
        self.timeline_impl_combo.addItem(self.tr("Legacy"), "legacy")
        self.timeline_impl_combo.addItem(self.tr("Advanced"), "advanced")

        self.content_layout.addWidget(
            self._build_section(
                self.tr("Источник"),
                [
                    (self.tr("Тип источника"), self.source_type_combo),
                    (self.tr("Индекс камеры"), self.camera_index_spin),
                    (self.tr("Backend OpenCV"), self.backend_combo),
                    (self.tr("Путь к видео / папке"), self.source_path_edit),
                    (self.tr("URL потока"), self.stream_url_edit),
                    ("", self.auto_start_stream_chk),
                ],
            )
        )
        self.content_layout.addWidget(
            self._build_section(
                self.tr("Запись"),
                [
                    (self.tr("FPS"), self.fps_spin),
                    (self.tr("Режим хранения"), self.mode_combo),
                    ("", self.auto_save_chk),
                ],
            )
        )
        self.content_layout.addWidget(
            self._build_section(
                self.tr("Playback"),
                [
                    (self.tr("Скорость"), self.playback_speed_spin),
                    ("", self.loop_playback_chk),
                ],
            )
        )
        self.content_layout.addWidget(
            self._build_section(
                self.tr("Timeline"),
                [
                    ("", self.timeline_enabled_chk),
                    (self.tr("Реализация"), self.timeline_impl_combo),
                ],
            )
        )

        note = QLabel(
            self.tr(
                "Экран использует встроенный screen capture, а камера, поток и внешние видео работают через OpenCV."
            ),
            content,
        )
        note.setWordWrap(True)
        self.content_layout.addWidget(note)
        self.content_layout.addStretch(1)

        scroll.setWidget(content)

    def _build_section(self, title: str, rows: list[tuple[str, QWidget]]) -> QWidget:
        box = QFrame(self)
        box.setFrameShape(QFrame.Shape.StyledPanel)
        layout = QVBoxLayout(box)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        heading = QLabel(title, box)
        layout.addWidget(heading)
        host = QWidget(box)
        form = QFormLayout(host)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(6)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        for label, widget in rows:
            form.addRow(label, widget)
        layout.addWidget(host)
        return box

    def _connect_signals(self) -> None:
        self.source_type_combo.currentIndexChanged.connect(self._save_settings)
        self.camera_index_spin.valueChanged.connect(self._save_settings)
        self.backend_combo.currentIndexChanged.connect(self._save_settings)
        self.source_path_edit.editingFinished.connect(self._save_settings)
        self.stream_url_edit.editingFinished.connect(self._save_settings)
        self.auto_start_stream_chk.toggled.connect(self._save_settings)
        self.fps_spin.valueChanged.connect(self._save_settings)
        self.mode_combo.currentIndexChanged.connect(self._save_settings)
        self.playback_speed_spin.valueChanged.connect(self._save_settings)
        self.loop_playback_chk.toggled.connect(self._save_settings)
        self.auto_save_chk.toggled.connect(self._save_settings)
        self.timeline_enabled_chk.toggled.connect(self._save_settings)
        self.timeline_impl_combo.currentIndexChanged.connect(self._save_settings)

    def load_settings(self) -> None:
        self._building = True
        try:
            settings = self.capture_settings
            populate_mode_combo(self.mode_combo, self.tr, settings.current_mode)
            set_combo_mode(self.mode_combo, settings.current_mode)
            self.fps_spin.setValue(int(settings.fps))
            self.auto_save_chk.setChecked(bool(settings.auto_save))
            self.playback_speed_spin.setValue(float(settings.playback_settings.speed))
            self.loop_playback_chk.setChecked(bool(settings.playback_settings.loop))
            self.timeline_settings = load_timeline_settings()
            self.timeline_enabled_chk.setChecked(
                bool(self.timeline_settings.advanced_enabled)
            )
            self._set_combo_value(
                self.timeline_impl_combo,
                self.timeline_settings.normalized_implementation(),
            )

            source_settings = settings.source_settings
            self._set_combo_value(self.source_type_combo, source_settings.source_type)
            self._set_combo_value(self.backend_combo, source_settings.backend)
            self.camera_index_spin.setValue(int(source_settings.camera_index))
            self.source_path_edit.setText(source_settings.source_path or "")
            self.stream_url_edit.setText(source_settings.stream_url or "")
            self.auto_start_stream_chk.setChecked(
                bool(source_settings.auto_start_stream)
            )
        finally:
            self._building = False

    def _set_combo_value(self, combo: QComboBox, value: str) -> None:
        for index in range(combo.count()):
            if combo.itemData(index) == value:
                combo.setCurrentIndex(index)
                return

    def _save_settings(self, *args) -> None:
        if self._building:
            return
        self.capture_settings.set_fps(int(self.fps_spin.value()))
        self.capture_settings.set_mode(combo_current_mode(self.mode_combo))
        self.capture_settings.auto_save = bool(self.auto_save_chk.isChecked())
        self.capture_settings.update_playback_settings(
            speed=float(self.playback_speed_spin.value()),
            loop=bool(self.loop_playback_chk.isChecked()),
        )
        self.capture_settings.update_source_settings(
            source_type=str(self.source_type_combo.currentData() or "screen"),
            source_path=self.source_path_edit.text().strip(),
            stream_url=self.stream_url_edit.text().strip(),
            camera_index=int(self.camera_index_spin.value()),
            backend=str(self.backend_combo.currentData() or "auto"),
            auto_start_stream=bool(self.auto_start_stream_chk.isChecked()),
        )
        self.timeline_settings.advanced_enabled = bool(
            self.timeline_enabled_chk.isChecked()
        )
        self.timeline_settings.implementation = str(
            self.timeline_impl_combo.currentData() or "legacy"
        )
        save_timeline_settings(self.timeline_settings)
        self._refresh_runtime_timeline_implementation()
        self.settings_changed.emit()

    def _refresh_runtime_timeline_implementation(self) -> None:
        for widget in QApplication.topLevelWidgets():
            direct_refresher = getattr(widget, "refresh_timeline_implementation", None)
            if callable(direct_refresher):
                direct_refresher()

            capture_widget = getattr(widget, "screen_capture_widget", None)
            if capture_widget is not None:
                refresher = getattr(capture_widget, "refresh_timeline_implementation", None)
                if callable(refresher):
                    refresher()

            cv_panel_widget = getattr(widget, "cv_panel_widget", None)
            if cv_panel_widget is not None:
                refresh_capture_bar(cv_panel_widget)

    def retranslate_ui(self) -> None:
        current_mode = combo_current_mode(self.mode_combo)
        populate_mode_combo(self.mode_combo, self.tr, current_mode)
