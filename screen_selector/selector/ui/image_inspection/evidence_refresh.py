"""Refresh expensive inspection reports once per event-loop turn, when visible."""

from PySide6.QtCore import QEvent, QObject, QTimer


class EvidenceRefreshScheduler(QObject):
    def __init__(self, widget, refresh):
        super().__init__(widget)
        self._widget = widget
        self._refresh = refresh
        self._dirty = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._flush)
        widget.installEventFilter(self)

    def request(self, *_args):
        self._dirty = True
        if self._widget.isVisible() and not self._timer.isActive():
            self._timer.start(0)

    def _flush(self):
        if self._dirty and self._widget.isVisible():
            self._dirty = False
            self._refresh()

    def eventFilter(self, watched, event):
        if watched is self._widget:
            if event.type() == QEvent.Show and self._dirty:
                self._timer.start(0)
            elif event.type() == QEvent.Hide:
                self._timer.stop()
        return super().eventFilter(watched, event)
