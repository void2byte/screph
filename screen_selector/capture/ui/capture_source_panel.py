"""Source selection panel for screen, camera, file, image sequence, and URL capture."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLineEdit,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from screen_selector.shared.translation import TranslationManager


class CaptureSourcePanel(QWidget):
    """Lets the user choose a capture source in a single compact row."""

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
    preview_requested = Signal()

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

    def __init__(
        self,
        translation_manager: Optional[TranslationManager] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.translation_manager = translation_manager
        self.group: Optional[QGroupBox] = None
        self.row_layout: Optional[QHBoxLayout] = None
        self.source_type_label: Optional[QLabel] = None
        self.camera_index_label: Optional[QLabel] = None
        self.backend_label: Optional[QLabel] = None
        self.source_path_label: Optional[QLabel] = None
        self.stream_url_label: Optional[QLabel] = None
        self.source_type_combo: Optional[QComboBox] = None
        self.backend_combo: Optional[QComboBox] = None
        self.camera_index_spin: Optional[QSpinBox] = None
        self.source_path_edit: Optional[QLineEdit] = None
        self.stream_url_edit: Optional[QLineEdit] = None
        self.auto_start_stream_chk: Optional[QCheckBox] = None
        self.preview_btn: Optional[QPushButton] = None
        self.browse_btn: Optional[QPushButton] = None
        self.open_btn: Optional[QPushButton] = None
        self.start_stream_btn: Optional[QPushButton] = None
        self.stop_stream_btn: Optional[QPushButton] = None
        self.clear_btn: Optional[QPushButton] = None

        self._last_browse_directory = ""
        self._stream_active = False
        self._source_status = ""
        self._hint_text = ""
        self._compact_mode = False
        self._setup_ui()
        self.retranslate_ui()
        self._sync_visibility()

    def tr(self, text: str) -> str:
        if self.translation_manager:
            return self.translation_manager.translate(text)
        return text

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.group = QGroupBox(self)
        self.group.setMaximumHeight(76)
        self.row_layout = QHBoxLayout(self.group)
        self.row_layout.setContentsMargins(8, 8, 8, 8)
        self.row_layout.setSpacing(6)

        self.source_type_label = QLabel(self.group)
        self.row_layout.addWidget(self.source_type_label)

        self.source_type_combo = QComboBox(self.group)
        self.source_type_combo.setMinimumWidth(150)
        self.source_type_combo.currentIndexChanged.connect(self._on_source_type_changed)
        self.row_layout.addWidget(self.source_type_combo)

        self.preview_btn = QPushButton(self.group)
        self.preview_btn.clicked.connect(self.preview_requested.emit)
        self.row_layout.addWidget(self.preview_btn)

        self.camera_index_label = QLabel(self.group)
        self.row_layout.addWidget(self.camera_index_label)

        self.camera_index_spin = QSpinBox(self.group)
        self.camera_index_spin.setRange(0, 16)
        self.camera_index_spin.valueChanged.connect(self.camera_index_changed.emit)
        self.row_layout.addWidget(self.camera_index_spin)

        self.backend_label = QLabel(self.group)
        self.row_layout.addWidget(self.backend_label)

        self.backend_combo = QComboBox(self.group)
        self.backend_combo.currentIndexChanged.connect(self._on_backend_changed)
        self.row_layout.addWidget(self.backend_combo)

        self.source_path_label = QLabel(self.group)
        self.row_layout.addWidget(self.source_path_label)

        self.source_path_edit = QLineEdit(self.group)
        self.source_path_edit.setMinimumWidth(220)
        self.source_path_edit.editingFinished.connect(
            lambda: self.source_path_changed.emit(self.source_path_edit.text().strip())
        )
        self.row_layout.addWidget(self.source_path_edit, 2)

        self.stream_url_label = QLabel(self.group)
        self.row_layout.addWidget(self.stream_url_label)

        self.stream_url_edit = QLineEdit(self.group)
        self.stream_url_edit.setMinimumWidth(240)
        self.stream_url_edit.setPlaceholderText("rtsp://, http://, udp:// ...")
        self.stream_url_edit.editingFinished.connect(
            lambda: self.stream_url_changed.emit(self.stream_url_edit.text().strip())
        )
        self.row_layout.addWidget(self.stream_url_edit, 2)

        self.auto_start_stream_chk = QCheckBox(self.group)
        self.auto_start_stream_chk.toggled.connect(self.auto_start_stream_changed.emit)
        self.row_layout.addWidget(self.auto_start_stream_chk)

        self.row_layout.addStretch(1)

        self.browse_btn = QPushButton(self.group)
        self.browse_btn.clicked.connect(self._on_browse_clicked)
        self.row_layout.addWidget(self.browse_btn)

        self.open_btn = QPushButton(self.group)
        self.open_btn.clicked.connect(self._on_open_clicked)
        self.row_layout.addWidget(self.open_btn)

        self.start_stream_btn = QPushButton(self.group)
        self.start_stream_btn.clicked.connect(self.start_stream_requested.emit)
        self.row_layout.addWidget(self.start_stream_btn)

        self.stop_stream_btn = QPushButton(self.group)
        self.stop_stream_btn.clicked.connect(self.stop_stream_requested.emit)
        self.row_layout.addWidget(self.stop_stream_btn)

        self.clear_btn = QPushButton(self.group)
        self.clear_btn.clicked.connect(self.clear_source_requested.emit)
        self.row_layout.addWidget(self.clear_btn)

        layout.addWidget(self.group)

        for widget in (
            self.source_type_combo,
            self.preview_btn,
            self.camera_index_spin,
            self.backend_combo,
            self.source_path_edit,
            self.stream_url_edit,
            self.browse_btn,
            self.open_btn,
            self.start_stream_btn,
            self.stop_stream_btn,
            self.clear_btn,
        ):
            widget.setMaximumHeight(28)

    def set_compact_mode(self, enabled: bool = True) -> None:
        self._compact_mode = bool(enabled)
        if self.group is not None:
            self.group.setMaximumHeight(68 if self._compact_mode else 76)
        if self.row_layout is not None:
            self.row_layout.setContentsMargins(
                6 if self._compact_mode else 8,
                5 if self._compact_mode else 8,
                6 if self._compact_mode else 8,
                5 if self._compact_mode else 8,
            )
            self.row_layout.setSpacing(4 if self._compact_mode else 6)
        max_height = 24 if self._compact_mode else 28
        for widget in (
            self.source_type_combo,
            self.preview_btn,
            self.camera_index_spin,
            self.backend_combo,
            self.source_path_edit,
            self.stream_url_edit,
            self.browse_btn,
            self.open_btn,
            self.start_stream_btn,
            self.stop_stream_btn,
            self.clear_btn,
        ):
            if widget is not None:
                widget.setMaximumHeight(max_height)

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

    def _on_browse_clicked(self) -> None:
        current_source_type = self.current_source_type()
        if current_source_type == "video_file":
            path, _ = QFileDialog.getOpenFileName(
                self,
                self.tr("Открыть видео"),
                self._last_browse_directory,
                self.tr(
                    "Видео (*.mkv *.avi *.mp4 *.mov *.m4v *.webm *.mpeg *.mpg);;Все файлы (*)"
                ),
            )
            if path:
                self._last_browse_directory = path
                self.set_source_path(path)
                self.source_path_changed.emit(path)
                self.open_source_requested.emit(current_source_type, path)
        elif current_source_type == "image_sequence":
            path = QFileDialog.getExistingDirectory(
                self,
                self.tr("Открыть папку кадров"),
                self._last_browse_directory,
            )
            if path:
                self._last_browse_directory = path
                self.set_source_path(path)
                self.source_path_changed.emit(path)
                self.open_source_requested.emit(current_source_type, path)

    def _on_open_clicked(self) -> None:
        source_type = self.current_source_type()
        path = self.current_source_path()
        if source_type not in {"video_file", "image_sequence"}:
            return
        if path:
            self.open_source_requested.emit(source_type, path)

    def current_source_type(self) -> str:
        if self.source_type_combo is None:
            return "screen"
        return str(self.source_type_combo.currentData() or "screen")

    def current_source_path(self) -> str:
        return self.source_path_edit.text().strip() if self.source_path_edit else ""

    def set_source_type(self, source_type: str) -> None:
        if self.source_type_combo is None:
            return
        for index in range(self.source_type_combo.count()):
            if self.source_type_combo.itemData(index) == source_type:
                self.source_type_combo.blockSignals(True)
                self.source_type_combo.setCurrentIndex(index)
                self.source_type_combo.blockSignals(False)
                break
        self._sync_visibility()

    def set_source_path(self, source_path: str) -> None:
        if self.source_path_edit is None:
            return
        self.source_path_edit.blockSignals(True)
        self.source_path_edit.setText(source_path or "")
        self.source_path_edit.blockSignals(False)

    def set_stream_url(self, stream_url: str) -> None:
        if self.stream_url_edit is None:
            return
        self.stream_url_edit.blockSignals(True)
        self.stream_url_edit.setText(stream_url or "")
        self.stream_url_edit.blockSignals(False)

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

    def set_stream_state(self, active: bool) -> None:
        self._stream_active = bool(active)
        if self.start_stream_btn:
            self.start_stream_btn.setEnabled(not self._stream_active)
        if self.stop_stream_btn:
            self.stop_stream_btn.setEnabled(self._stream_active)

    def set_source_status(self, text: str) -> None:
        self._source_status = text or ""
        self._update_tooltips()

    def _sync_visibility(self) -> None:
        source_type = self.current_source_type()
        is_camera = source_type == "camera"
        is_stream = source_type == "stream"
        is_static = source_type in {"video_file", "image_sequence"}

        if self.camera_index_spin:
            self.camera_index_spin.setVisible(is_camera)
        if self.camera_index_label:
            self.camera_index_label.setVisible(is_camera)
        if self.backend_combo:
            self.backend_combo.setVisible(is_camera or is_stream)
        if self.backend_label:
            self.backend_label.setVisible(is_camera or is_stream)
        if self.source_path_edit:
            self.source_path_edit.setVisible(is_static)
        if self.source_path_label:
            self.source_path_label.setVisible(is_static)
        if self.stream_url_edit:
            self.stream_url_edit.setVisible(is_stream)
        if self.stream_url_label:
            self.stream_url_label.setVisible(is_stream)
        if self.auto_start_stream_chk:
            self.auto_start_stream_chk.setVisible(is_camera or is_stream)
        if self.browse_btn:
            self.browse_btn.setVisible(is_static)
        if self.open_btn:
            self.open_btn.setVisible(is_static)
        if self.start_stream_btn:
            self.start_stream_btn.setVisible(is_camera or is_stream)
        if self.stop_stream_btn:
            self.stop_stream_btn.setVisible(is_camera or is_stream)

        self.set_stream_state(self._stream_active)
        self._update_hint()

    def _update_hint(self) -> None:
        source_type = self.current_source_type()
        hints = {
            "screen": self.tr("Экран использует встроенный захват приложения."),
            "camera": self.tr("Камера и поток работают через OpenCV VideoCapture."),
            "video_file": self.tr("Откройте видеофайл и используйте transport bar для навигации."),
            "image_sequence": self.tr("Поддерживаются PNG, JPG, JPEG и BMP кадры из папки."),
            "stream": self.tr("Поддерживаются RTSP, HTTP и другие URL, доступные OpenCV."),
        }
        self._hint_text = hints.get(source_type, "")
        self._update_tooltips()

    def _update_tooltips(self) -> None:
        tooltip = "\n".join(part for part in (self._source_status, self._hint_text) if part)
        for widget in (self.group, self.source_type_combo, self.preview_btn):
            if widget is not None:
                widget.setToolTip(tooltip)

    def retranslate_ui(self) -> None:
        if self.group:
            self.group.setTitle(self.tr("Источник"))
        if self.source_type_label:
            self.source_type_label.setText(self.tr("Источник:"))
        if self.camera_index_label:
            self.camera_index_label.setText(self.tr("Камера:"))
        if self.backend_label:
            self.backend_label.setText(self.tr("Backend:"))
        if self.source_path_label:
            self.source_path_label.setText(self.tr("Путь:"))
        if self.stream_url_label:
            self.stream_url_label.setText(self.tr("URL:"))

        current_source_type = self.current_source_type()
        if self.source_type_combo:
            self.source_type_combo.blockSignals(True)
            self.source_type_combo.clear()
            for source_type, label in self.SOURCE_TYPES:
                self.source_type_combo.addItem(self.tr(label), source_type)
            for index in range(self.source_type_combo.count()):
                if self.source_type_combo.itemData(index) == current_source_type:
                    self.source_type_combo.setCurrentIndex(index)
                    break
            self.source_type_combo.blockSignals(False)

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

        if self.auto_start_stream_chk:
            self.auto_start_stream_chk.setText(self.tr("Автостарт"))
        if self.preview_btn:
            self.preview_btn.setText(self.tr("Превью"))
        if self.browse_btn:
            self.browse_btn.setText(self.tr("Обзор"))
        if self.open_btn:
            self.open_btn.setText(self.tr("Открыть"))
        if self.start_stream_btn:
            self.start_stream_btn.setText(self.tr("Старт"))
        if self.stop_stream_btn:
            self.stop_stream_btn.setText(self.tr("Стоп"))
        if self.clear_btn:
            self.clear_btn.setText(self.tr("Сброс"))

        self._update_hint()
