"""Statistics panel for the screen capture widget."""

from __future__ import annotations

import logging
from html import escape
from typing import Any, Dict, Optional

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtWidgets import (
    QGroupBox, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget,
)

from screen_selector.shared.translation import TranslationManager

from . import capture_ui_tokens as tokens

logger = logging.getLogger(__name__)

# Separate "Memory: 0 MB" from "FPS: 0": each counter is a "label: value" pair.
_STATS_SPACING = 14


def _plain_tooltip_html(text: str) -> str:
    safe_text = escape(str(text or ""), quote=False).replace("\n", "<br>")
    return f"<qt>{safe_text}</qt>"


class CaptureStatisticsPanel(QWidget):
    """Shows statistics, the save path and service messages."""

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
        self.action_stats_label: Optional[QLabel] = None
        self.stream_diagnostics_label: Optional[QLabel] = None
        self.recording_time_label: Optional[QLabel] = None
        self.info_label: Optional[QLabel] = None
        self._group_layout: Optional[QHBoxLayout] = None
        self._compact_mode = False
        self._setup_ui()
        self.retranslate_ui()

    def _setup_ui(self) -> None:
        # Two text rows: spare tab height belongs below the panels, not inside.
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.group = QGroupBox()
        self._group_layout = QVBoxLayout(self.group)
        self._group_layout.setContentsMargins(*tokens.MARGINS)
        self._group_layout.setSpacing(tokens.SPACING)

        # Counters share one row with readable gaps; the message or output
        # path gets the full width below instead of a narrow wrapped column.
        self._stats_layout = QHBoxLayout()
        self._group_layout.addLayout(self._stats_layout)
        self._stats_layout.setContentsMargins(0, 0, 0, 0)
        self._stats_layout.setSpacing(_STATS_SPACING)

        self.memory_label = QLabel()
        self._stats_layout.addWidget(self.memory_label)

        self.fps_label = QLabel()
        self._stats_layout.addWidget(self.fps_label)

        self.frames_count_label = QLabel()
        self._stats_layout.addWidget(self.frames_count_label)

        self.action_stats_label = QLabel()
        self._stats_layout.addWidget(self.action_stats_label)

        self.stream_diagnostics_label = QLabel()
        self.stream_diagnostics_label.setToolTip("")
        self._stats_layout.addWidget(self.stream_diagnostics_label)

        self.recording_time_label = QLabel()
        self._stats_layout.addWidget(self.recording_time_label)
        self._stats_layout.addStretch()

        self.info_label = QLabel()
        self.info_label.setTextInteractionFlags(Qt.TextBrowserInteraction)
        self.info_label.setOpenExternalLinks(False)
        self.info_label.setWordWrap(True)
        self.info_label.setTextFormat(Qt.TextFormat.PlainText)
        self.info_label.linkActivated.connect(lambda _: self.open_folder_clicked.emit())
        self._group_layout.addWidget(self.info_label)

        layout.addWidget(self.group)

    def set_compact_mode(self, enabled: bool = True) -> None:
        self._compact_mode = bool(enabled)
        c = self._compact_mode
        if self._group_layout is not None:
            self._group_layout.setContentsMargins(*tokens.margins(c))
            self._group_layout.setSpacing(tokens.spacing(c))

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

        if (
            ("action_count" in stats or "action_frame_count" in stats)
            and self.action_stats_label
        ):
            action_count = int(stats.get("action_count", 0) or 0)
            action_frame_count = int(stats.get("action_frame_count", 0) or 0)
            self.action_stats_label.setText(
                self.tr("Действий: {actions} · кадров с действиями: {frames}").format(
                    actions=action_count,
                    frames=action_frame_count,
                )
            )

        if "event_stream_visible" in stats and self.stream_diagnostics_label:
            visible = bool(stats.get("event_stream_visible", True))
            self.stream_diagnostics_label.setVisible(visible)
            if not visible:
                self.stream_diagnostics_label.setText("")
                self.stream_diagnostics_label.setToolTip("")
                self.stream_diagnostics_label.setStyleSheet("")

        if "event_stream" in stats and self.stream_diagnostics_label:
            self._update_stream_diagnostics(stats.get("event_stream") or {})

        if "recording_time" in stats and self.recording_time_label:
            self.recording_time_label.setText(
                self.tr("Время: {}").format(stats["recording_time"])
            )

    def _update_stream_diagnostics(self, diagnostics: Dict[str, Any]) -> None:
        if not self.stream_diagnostics_label:
            return
        provider = str(
            diagnostics.get("resolved_provider")
            or diagnostics.get("provider")
            or "—"
        )
        requested = str(diagnostics.get("requested_provider") or provider)
        health = str(diagnostics.get("health") or "idle")
        health_label = self._stream_health_label(health)
        self.stream_diagnostics_label.setText(
            self.tr("Ввод: {provider} · {health}").format(
                provider=provider,
                health=health_label,
            )
        )
        self.stream_diagnostics_label.setToolTip(
            _plain_tooltip_html(
                self._stream_diagnostics_tooltip(
                    diagnostics,
                    provider=provider,
                    requested=requested,
                    health=health_label,
                )
            )
        )
        self.stream_diagnostics_label.setStyleSheet(
            self._stream_health_stylesheet(health)
        )

    def _stream_diagnostics_tooltip(
        self,
        diagnostics: Dict[str, Any],
        *,
        provider: str,
        requested: str,
        health: str,
    ) -> str:
        consumer_lag = diagnostics.get("consumer_lag_ms") or {}
        return self.tr(
            "Провайдер: {provider}\n"
            "Запрошен: {requested}\n"
            "Состояние: {health}\n"
            "Событий: {events}\n"
            "Потеряно: {dropped}\n"
            "Очередь: {queue}/{peak}\n"
            "Наибольшая задержка обработки: {lag} мс"
        ).format(
            provider=provider,
            requested=requested,
            health=health,
            events=int(diagnostics.get("events_emitted", 0) or 0),
            dropped=int(diagnostics.get("events_dropped", 0) or 0),
            queue=int(diagnostics.get("queue_size", 0) or 0),
            peak=int(diagnostics.get("queue_peak_size", 0) or 0),
            lag=int((consumer_lag or {}).get("max", 0) or 0),
        )

    def _stream_health_label(self, health: str) -> str:
        if health == "ok":
            return self.tr("норма")
        if health == "warning":
            return self.tr("предупреждение")
        if health == "error":
            return self.tr("ошибка")
        return self.tr("ожидание")

    def _stream_health_stylesheet(self, health: str) -> str:
        if health == "error":
            return "QLabel { color: #f44336; font-weight: bold; }"
        if health == "warning":
            return "QLabel { color: #f59e0b; font-weight: bold; }"
        return ""

    def update_info_message(self, message: str) -> None:
        if self.info_label:
            self.info_label.setTextFormat(Qt.TextFormat.PlainText)
            self.info_label.setText(message)
            self.info_label.setToolTip("")

    def update_output_path(self, path: str) -> None:
        if not self.info_label:
            return
        url = QUrl.fromLocalFile(path).toString()
        safe_url = escape(url, quote=True)
        safe_path = escape(path, quote=False)
        self.info_label.setTextFormat(Qt.TextFormat.RichText)
        self.info_label.setText(
            self.tr('Путь: <a href="{url}">{path}</a>').format(
                url=safe_url,
                path=safe_path,
            )
        )
        self.info_label.setToolTip(_plain_tooltip_html(path))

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
        logger.info("Frame cache maximum updated: %s", buffer_settings)

    def retranslate_ui(self) -> None:
        if self.group:
            self.group.setTitle(self.tr("Информация"))
        if self.memory_label:
            self.memory_label.setText(self.tr("Память: 0 МБ"))
        if self.fps_label:
            self.fps_label.setText(self.tr("FPS: 0"))
        if self.frames_count_label:
            self.frames_count_label.setText(self.tr("Кадров: 0"))
        if self.action_stats_label:
            self.action_stats_label.setText(
                self.tr("Действий: {actions} · кадров с действиями: {frames}").format(
                    actions=0,
                    frames=0,
                )
            )
        if self.stream_diagnostics_label:
            self.stream_diagnostics_label.setText(self.tr("Ввод: —"))
            self.stream_diagnostics_label.setToolTip("")
            self.stream_diagnostics_label.setStyleSheet("")
        if self.recording_time_label:
            self.recording_time_label.setText(self.tr("Время: 00:00"))
        if self.info_label:
            self.info_label.setTextFormat(Qt.TextFormat.PlainText)
            self.info_label.setText(self.tr("Путь: —"))
            self.info_label.setToolTip("")
