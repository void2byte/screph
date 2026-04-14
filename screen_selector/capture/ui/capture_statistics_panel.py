"""Панель статистики для виджета захвата экрана."""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtWidgets import QGroupBox, QHBoxLayout, QLabel, QWidget

from screen_selector.shared.translation import TranslationManager

logger = logging.getLogger(__name__)


class CaptureStatisticsPanel(QWidget):
    """Показывает статистику, путь сохранения и служебные сообщения."""

    open_folder_clicked = Signal()

    def __init__(
        self,
        translation_manager: Optional[TranslationManager] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.translation_manager = translation_manager
        self.group: Optional[QGroupBox] = None
        self.memory_label: Optional[QLabel] = None
        self.fps_label: Optional[QLabel] = None
        self.frames_count_label: Optional[QLabel] = None
        self.recording_time_label: Optional[QLabel] = None
        self.info_label: Optional[QLabel] = None
        self._group_layout: Optional[QHBoxLayout] = None
        self._compact_mode = False
        self._setup_ui()
        self.retranslate_ui()

    def tr(self, text: str) -> str:
        if self.translation_manager:
            return self.translation_manager.translate(text)
        return text

    def _setup_ui(self) -> None:
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.group = QGroupBox()
        self._group_layout = QHBoxLayout(self.group)
        self._group_layout.setContentsMargins(8, 6, 8, 6)
        self._group_layout.setSpacing(10)

        self.memory_label = QLabel()
        self._group_layout.addWidget(self.memory_label)

        self.fps_label = QLabel()
        self._group_layout.addWidget(self.fps_label)

        self.frames_count_label = QLabel()
        self._group_layout.addWidget(self.frames_count_label)

        self.recording_time_label = QLabel()
        self._group_layout.addWidget(self.recording_time_label)

        self.info_label = QLabel()
        self.info_label.setTextInteractionFlags(Qt.TextBrowserInteraction)
        self.info_label.setOpenExternalLinks(False)
        self.info_label.linkActivated.connect(lambda _: self.open_folder_clicked.emit())
        self._group_layout.addWidget(self.info_label)

        self._group_layout.addStretch()
        layout.addWidget(self.group)

    def set_compact_mode(self, enabled: bool = True) -> None:
        self._compact_mode = bool(enabled)
        if self._group_layout is not None:
            self._group_layout.setContentsMargins(
                6 if self._compact_mode else 8,
                4 if self._compact_mode else 6,
                6 if self._compact_mode else 8,
                4 if self._compact_mode else 6,
            )
            self._group_layout.setSpacing(6 if self._compact_mode else 10)

    def update_statistics(self, stats: Dict[str, Any]) -> None:
        if "memory_mb" in stats and self.memory_label:
            self.memory_label.setText(
                self.tr("Память: {:.1f} МБ").format(stats["memory_mb"])
            )

        if "fps" in stats and self.fps_label:
            self.fps_label.setText(self.tr("FPS: {:.1f}").format(stats["fps"]))

        if "frame_count" in stats and self.frames_count_label:
            self.frames_count_label.setText(
                self.tr("Кадров: {}").format(stats["frame_count"])
            )

        if "recording_time" in stats and self.recording_time_label:
            self.recording_time_label.setText(
                self.tr("Время: {}").format(stats["recording_time"])
            )

    def update_info_message(self, message: str) -> None:
        if self.info_label:
            self.info_label.setText(message)

    def update_output_path(self, path: str) -> None:
        if not self.info_label:
            return
        url = QUrl.fromLocalFile(path).toString()
        self.info_label.setText(
            self.tr('Путь: <a href="{url}">{path}</a>').format(url=url, path=path)
        )

    def update_memory_usage(self, memory_mb: float, is_warning: bool = False) -> None:
        if not self.memory_label:
            return

        self.memory_label.setText(self.tr("Память: {:.1f} МБ").format(memory_mb))
        if is_warning:
            self.memory_label.setStyleSheet(
                "QLabel { color: #f44336; font-weight: bold; }"
            )
        else:
            self.memory_label.setStyleSheet("")

    def update_frame_count_display(self, frame_count: int) -> None:
        if self.frames_count_label:
            self.frames_count_label.setText(self.tr("Кадров: {}").format(frame_count))

    def update_buffer_info(self, buffer_settings: Dict[str, Any]) -> None:
        logger.info("Настройки буфера обновлены: %s", buffer_settings)

    def retranslate_ui(self) -> None:
        if self.group:
            self.group.setTitle(self.tr("Информация"))
        if self.memory_label:
            self.memory_label.setText(self.tr("Память: 0 МБ"))
        if self.fps_label:
            self.fps_label.setText(self.tr("FPS: 0"))
        if self.frames_count_label:
            self.frames_count_label.setText(self.tr("Кадров: 0"))
        if self.recording_time_label:
            self.recording_time_label.setText(self.tr("Время: 00:00"))
        if self.info_label:
            self.info_label.setText(self.tr("Путь: —"))
