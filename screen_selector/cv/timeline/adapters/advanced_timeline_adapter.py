from __future__ import annotations

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QWidget

from ..bridges.capture_bridge import CaptureBridge
from ..bridges.playback_bridge import PlaybackBridge
from ..bridges.settings_bridge import SettingsBridge
from ..integration.host_context import TimelineHostContext
from ..settings import TimelineModuleSettings
from ..widget import CVAdvancedTimelineWidget


class AdvancedTimelineAdapter(QObject):
    def __init__(
        self,
        host: QWidget,
        context: TimelineHostContext,
        settings: TimelineModuleSettings | None = None,
    ):
        super().__init__(host)
        self._context = context
        self._widget = CVAdvancedTimelineWidget(
            settings=settings
            or TimelineModuleSettings(
                implementation="advanced",
                advanced_enabled=True,
            ),
            track_metrics_source=context.parent_widget,
            parent=host,
        )
        self._playback_bridge = PlaybackBridge(context.playback_backend, self)
        self._capture_bridge = CaptureBridge(
            context.frame_source,
            context.source_type,
            self,
        )
        self._settings_bridge = SettingsBridge(context.settings_provider, self)
        self._connections: list[tuple[object, object]] = []

    def widget(self) -> QWidget:
        return self._widget

    def _connect(self, signal: object, slot: object) -> None:
        if hasattr(signal, "connect"):
            signal.connect(slot)
            self._connections.append((signal, slot))

    def bind(self) -> None:
        self._widget.binding_started.emit()

        self._connect(self._widget.play_requested, self._playback_bridge.request_play)
        self._connect(self._widget.pause_requested, self._playback_bridge.request_pause)
        self._connect(self._widget.stop_requested, self._playback_bridge.request_stop)
        self._connect(
            self._widget.first_frame_requested,
            self._playback_bridge.request_first_frame,
        )
        self._connect(
            self._widget.previous_frame_requested,
            self._playback_bridge.request_previous_frame,
        )
        self._connect(
            self._widget.next_frame_requested,
            self._playback_bridge.request_next_frame,
        )
        self._connect(
            self._widget.last_frame_requested,
            self._playback_bridge.request_last_frame,
        )
        self._connect(
            self._widget.go_to_frame_requested,
            self._playback_bridge.request_go_to_frame,
        )
        self._connect(
            self._widget.playback_speed_changed,
            self._playback_bridge.request_set_playback_speed,
        )
        self._connect(
            self._widget.loop_state_changed,
            self._playback_bridge.request_set_loop_enabled,
        )

        self._connect(
            self._playback_bridge.snapshot_ready,
            self._widget.apply_backend_snapshot,
        )
        self._connect(
            self._capture_bridge.snapshot_ready,
            self._widget.apply_backend_snapshot,
        )
        self._connect(
            self._settings_bridge.settings_changed,
            self._widget.apply_settings_snapshot,
        )
        self._connect(
            self._playback_bridge.error_occurred,
            self._widget.error_occurred.emit,
        )

        self._playback_bridge.bind()
        self._capture_bridge.bind()
        self._settings_bridge.sync_now()
        self.sync_from_backend()
        self._widget.binding_finished.emit()

    def unbind(self) -> None:
        self._playback_bridge.unbind()
        self._capture_bridge.unbind()
        for signal, slot in reversed(self._connections):
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        self._connections.clear()

    def sync_from_backend(self) -> None:
        self._settings_bridge.sync_now()
        self._capture_bridge.sync_now()
        self._playback_bridge.sync_now()
        self._widget.set_ready(True)

    def cleanup(self) -> None:
        self.unbind()
        self._widget.setParent(None)
        self._widget.deleteLater()
