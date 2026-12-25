from __future__ import annotations

import json
from typing import Any, Mapping

from PySide6.QtCore import QObject, Signal, Slot

from .monaco_bridge import MonacoBridge, MonacoBridgeEvent


class MonacoQtBridge(QObject):
    """QtWebChannel-facing QObject that forwards browser events to MonacoBridge."""

    event_received = Signal(object)
    event_error = Signal(str)

    def __init__(self, *, monaco_bridge: MonacoBridge, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.monaco_bridge = monaco_bridge

    @Slot(str)
    def postEvent(self, raw_event: str) -> None:
        try:
            payload = _decode_event_payload(raw_event)
            event = self.monaco_bridge.handle_event(payload)
        except Exception as exc:
            self.event_error.emit(str(exc))
            return
        if event is not None:
            self.event_received.emit(event)


def _decode_event_payload(raw_event: Any) -> Mapping[str, Any]:
    if isinstance(raw_event, Mapping):
        return raw_event
    if isinstance(raw_event, str):
        decoded = json.loads(raw_event)
        if isinstance(decoded, Mapping):
            return decoded
    raise ValueError("Monaco Qt bridge event must be a JSON object.")
