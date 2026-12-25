"""Document/Learning notifications prepare the Canvas receipt read model."""

from PySide6.QtCore import QObject, Signal

from screen_selector.selector.application.authoring.receipt_projection import (
    FrameReceiptProjection,
)
from screen_selector.selector.domain.selection_subject import SelectionSubject


class CanvasFrameStatus(QObject):
    changed = Signal()

    def __init__(self, canvas):
        super().__init__(canvas)
        self._canvas = canvas
        self._receipts = None
        self.receipts = FrameReceiptProjection()
        for signal in (
            canvas.elements_changed_signal,
            canvas.features_changed_signal,
            canvas.project_data_loaded,
        ):
            signal.connect(self.refresh)
        # The geometry commit rebuilds the projection right after this signal
        # (``publish_geometry``); only a changed receipt needs its own update.
        canvas.element_geometry_committed.connect(self._refresh_after_geometry)

    def bind_receipts(self, receipts):
        if receipts is self._receipts:
            return
        if self._receipts is not None:
            signal = getattr(self._receipts, "receipt_changed", None)
            if signal is not None:
                signal.disconnect(self.invalidate)
        self._receipts = receipts
        if receipts is not None:
            signal = getattr(receipts, "receipt_changed", None)
            if signal is not None:
                signal.connect(self.invalidate)
        self.invalidate()

    def invalidate(self, *_):
        # Learning reported a receipt change: always rebuild and notify.
        self.receipts.clear()
        self._refresh_receipts(self._receipts)
        self.changed.emit()

    def refresh(self, *_):
        # Optional integrations are resolved only at document notification time.
        adapter = getattr(
            self._canvas.main_window_logic, "canvas_dataset_receipts", None
        )
        if adapter is not self._receipts:
            self.bind_receipts(adapter)
            return
        changed = self._refresh_receipts(adapter)
        # A history replay rebuilds the projection before it notifies; an
        # unchanged receipt set needs no second rebuild then.
        if changed or not getattr(self._canvas, "_history_replaying", False):
            self.changed.emit()

    def _refresh_after_geometry(self, *_):
        adapter = getattr(
            self._canvas.main_window_logic, "canvas_dataset_receipts", None
        )
        if adapter is not self._receipts:
            self.bind_receipts(adapter)
            return
        if self._refresh_receipts(adapter):
            self.changed.emit()

    def _refresh_receipts(self, adapter) -> bool:
        """Re-read receipts; True when the shown receipt data changed."""
        if adapter is None:
            return False
        items = (
            (SelectionSubject.element(key), item)
            for key, item in self._canvas.elements_cache.items()
        )
        return self.receipts.refresh(items, adapter.projection)
