from __future__ import annotations

from typing import Any

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QWidget

from screen_selector.capture.ui.capture_timeline_record_bar import (
    CaptureTimelineRecordBar,
)

from ..integration.host_context import TimelineHostContext


class LegacyTimelineAdapter(QObject):
    def __init__(self, host: QWidget, context: TimelineHostContext):
        super().__init__(host)
        self._context = context
        translation_manager = getattr(host, "translation_manager", None)
        if translation_manager is None:
            translation_manager = getattr(
                getattr(host, "mw", None),
                "translation_manager",
                None,
            )
        is_roi_panel = context.host_id == "cv-panel-capture-bar"
        self._widget = CaptureTimelineRecordBar(
            translation_manager,
            host,
            layout_mode="inline" if is_roi_panel else "stacked",
            controls_variant="step_only" if is_roi_panel else "full",
        )
        self._connections: list[tuple[object, object]] = []
        self.sync_from_backend()

    def widget(self) -> QWidget:
        return self._widget

    def _connect(self, signal: object, slot: object) -> None:
        if hasattr(signal, "connect"):
            signal.connect(slot)
            self._connections.append((signal, slot))

    def _call(self, method_name: str, *args: Any) -> None:
        method = getattr(self._context.playback_backend, method_name, None)
        if callable(method):
            method(*args)

    def bind(self) -> None:
        self._widget.first_frame_clicked.connect(lambda: self._call("first_frame"))
        self._widget.prev_frame_clicked.connect(lambda: self._call("prev_frame"))
        self._widget.play_clicked.connect(self._on_play_clicked)
        self._widget.next_frame_clicked.connect(lambda: self._call("next_frame"))
        self._widget.last_frame_clicked.connect(lambda: self._call("last_frame"))
        self._widget.timeline_changed.connect(
            lambda frame_index: self._call("go_to_frame", int(frame_index))
        )
        self._widget.playback_speed_changed.connect(
            lambda speed: self._call("set_playback_speed", float(speed))
        )
        self._widget.loop_toggled.connect(
            lambda enabled: self._call("set_loop_playback", bool(enabled))
        )

        self._connect(
            getattr(self._context.playback_backend, "frame_changed", None),
            self._widget.update_timeline_position,
        )
        self._connect(
            getattr(self._context.playback_backend, "playback_started", None),
            self._on_playback_started,
        )
        self._connect(
            getattr(self._context.playback_backend, "playback_stopped", None),
            self._on_playback_stopped,
        )
        self._connect(
            getattr(self._context.frame_source, "frame_count_changed", None),
            self._on_frame_count_changed,
        )
        self._connect(
            getattr(self._context.frame_source, "current_frame_changed", None),
            self._widget.update_timeline_position,
        )
        self.sync_from_backend()

    def unbind(self) -> None:
        for signal, slot in reversed(self._connections):
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        self._connections.clear()

    def sync_from_backend(self) -> None:
        frame_count = 0
        current_frame = 0
        frame_counter = getattr(self._context.frame_source, "get_frame_count", None)
        if callable(frame_counter):
            frame_count = max(0, int(frame_counter()))
        current_frame_getter = getattr(
            self._context.frame_source,
            "get_current_frame_number",
            None,
        )
        if callable(current_frame_getter):
            current_frame = max(0, int(current_frame_getter()))
        elif self._context.playback_backend is not None:
            current_frame = max(
                0,
                int(
                    getattr(self._context.playback_backend, "current_frame_index", 0)
                    or 0
                ),
            )

        self._widget.set_source_type(self._context.source_type)
        self._widget.update_timeline(current_frame, frame_count)

        info_getter = getattr(self._context.playback_backend, "get_frame_info", None)
        if callable(info_getter):
            info = info_getter()
            if isinstance(info, dict):
                self._widget.set_playback_state(
                    str(info.get("playback_state") or "stopped")
                )
                self._widget.set_playback_speed(
                    float(info.get("playback_speed") or 1.0)
                )
                self._widget.set_loop_enabled(bool(info.get("loop_playback")))
                return

        self._widget.set_playback_state(
            str(getattr(self._context.playback_backend, "playback_state", "stopped"))
        )
        self._widget.set_playback_speed(
            float(getattr(self._context.playback_backend, "playback_speed", 1.0) or 1.0)
        )
        self._widget.set_loop_enabled(
            bool(getattr(self._context.playback_backend, "loop_playback", False))
        )

    def cleanup(self) -> None:
        self.unbind()
        self._widget.setParent(None)
        self._widget.deleteLater()

    def _on_play_clicked(self) -> None:
        toggle_method = getattr(self._context.playback_backend, "toggle_playback", None)
        if callable(toggle_method):
            toggle_method()
            return
        self._call("start_playback")

    def _on_playback_started(self) -> None:
        self._widget.set_playback_state("playing")

    def _on_playback_stopped(self) -> None:
        self._widget.set_playback_state("stopped")

    def _on_frame_count_changed(self, frame_count: int) -> None:
        current_frame = max(
            0,
            int(getattr(self._context.playback_backend, "current_frame_index", 0) or 0),
        )
        self._widget.update_timeline(current_frame, max(0, int(frame_count)))
