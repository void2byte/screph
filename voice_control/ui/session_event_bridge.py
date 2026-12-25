"""Thread-safe Qt bridge for portable voice session events."""

from __future__ import annotations

from functools import partial
import weakref

from PySide6.QtCore import QObject, Qt, Signal


def _unbind_destroyed_bridge(bridge_ref, *_args) -> None:
    bridge = bridge_ref()
    if bridge is not None:
        bridge.unbind()


class VoiceSessionEventBridge(QObject):
    event_received = Signal(object)

    def __init__(self, receiver, callback) -> None:
        parent = receiver if isinstance(receiver, QObject) else None
        super().__init__(parent)
        self._subscription = None
        self.event_received.connect(callback, Qt.ConnectionType.QueuedConnection)
        if parent is not None:
            parent.destroyed.connect(
                partial(_unbind_destroyed_bridge, weakref.ref(self))
            )

    def bind(self, handle) -> None:
        self.unbind()
        self._subscription = handle.subscribe(self.event_received.emit)

    def unbind(self) -> None:
        subscription = self._subscription
        self._subscription = None
        if subscription is not None:
            subscription.cancel()


__all__ = ["VoiceSessionEventBridge"]
