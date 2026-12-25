"""Observe the visible Canvas response after a dispatched pointer gesture."""

from __future__ import annotations

from time import perf_counter

from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtWidgets import QWidget
from shiboken6 import isValid


class CanvasPaintObserver(QObject):
    """Complete after both real Canvas surfaces finish their latest Paint."""

    def __init__(self, view: QWidget, *, timeout_seconds: float = 2.0):
        super().__init__()
        overlay = getattr(view, "_interaction_overlay", None)
        if not isinstance(view, QWidget) or not isinstance(overlay, QWidget):
            raise RuntimeError("Canvas Paint observer requires the real view and overlay")
        if overlay.parentWidget() is not view or not view.isVisible() or not overlay.isVisible():
            raise RuntimeError("Canvas view and interaction overlay must both be visible")
        self._targets = {view: "canvas", overlay: "interaction_overlay"}
        self._timeout_seconds = timeout_seconds
        self._painted: set[str] = set()
        self._revision = 0
        self._started: float | None = None
        self._deadline: float | None = None
        self._dispatched = False
        self._closed = False
        self._elapsed_ms: float | None = None
        self._failure = ""
        for widget in self._targets:
            widget.installEventFilter(self)

    def arm(self) -> float:
        if self._started is not None or self._closed:
            raise RuntimeError("Canvas Paint observer can only be armed once")
        self._started = perf_counter()
        return self._started

    def dispatch_finished(self) -> None:
        if self._started is None or self._closed:
            raise RuntimeError("Canvas Paint observer has no active gesture")
        self._dispatched = True
        # Click publishes a new render snapshot with QWidget.update(). A view
        # Paint observed during move cannot represent that selected snapshot.
        # The overlay can already have painted the pointer response during move.
        self._painted.discard("canvas")
        self._deadline = perf_counter() + self._timeout_seconds
        self._schedule_confirmation()

    def eventFilter(self, watched, event):
        if self._started is not None and not self._closed and event.type() == QEvent.Type.Paint:
            label = self._targets.get(watched)
            if label is not None:
                self._painted.add(label)
                self._revision += 1
                self._schedule_confirmation()
        return False

    def _schedule_confirmation(self) -> None:
        revision = self._revision
        QTimer.singleShot(0, lambda: self._confirm(revision))

    def _confirm(self, revision: int) -> None:
        if self._closed or self._elapsed_ms is not None or self._failure:
            return
        if not self._dispatched or revision != self._revision:
            return
        if self._painted != set(self._targets.values()):
            return
        if any(not isValid(widget) or not widget.isVisible() for widget in self._targets):
            self._failure = "Canvas surface disappeared before Paint completion"
            return
        if self._deadline is not None and perf_counter() > self._deadline:
            self._failure = "Canvas Paint confirmation exceeded its deadline"
            return
        self._elapsed_ms = (perf_counter() - self._started) * 1000

    @property
    def done(self) -> bool:
        if self._elapsed_ms is not None or self._failure:
            return True
        if self._deadline is not None and perf_counter() > self._deadline:
            missing = sorted(set(self._targets.values()) - self._painted)
            self._failure = (
                "Canvas Paint missing for " + ", ".join(missing)
                if missing else "Canvas Paint confirmation was not delivered"
            )
            return True
        return False

    @property
    def elapsed_ms(self) -> float | None:
        return self._elapsed_ms

    @property
    def failure(self) -> str:
        return self._failure

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        for widget in self._targets:
            if isValid(widget):
                widget.removeEventFilter(self)


__all__ = ["CanvasPaintObserver"]
