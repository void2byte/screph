"""Coalesce remembered ROI focus without delaying document mutation saves."""

from time import monotonic
from PySide6.QtCore import QObject, QTimer


class FocusAutosaveSchedule(QObject):
    QUIET_MS = 750
    MAX_WAIT_MS = 3000
    # A remembered ROI is not a document edit. When one autosave costs seconds,
    # persisting it this eagerly repeats that cost after every pause in
    # navigation, so the windows grow with the last measured save.
    COST_QUIET_FACTOR = 4
    WAIT_QUIET_FACTOR = 4
    MAX_QUIET_MS = 60_000
    MAX_DEFERRAL_MS = 300_000

    def __init__(self, callback, parent=None):
        super().__init__(parent)
        self._callback = callback
        self._first_request = None
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._flush)

    @property
    def pending(self) -> bool:
        return self._first_request is not None

    def windows(self, save_seconds=0.0):
        """Quiet period and maximum deferral for a save of the given cost."""
        cost_ms = max(0.0, float(save_seconds or 0.0)) * 1000
        quiet = int(min(self.MAX_QUIET_MS,
                        max(self.QUIET_MS, cost_ms * self.COST_QUIET_FACTOR)))
        longest = int(min(self.MAX_DEFERRAL_MS,
                          max(self.MAX_WAIT_MS, quiet * self.WAIT_QUIET_FACTOR)))
        return quiet, longest

    def request(self, save_seconds=0.0):
        quiet, longest = self.windows(save_seconds)
        now = monotonic()
        if self._first_request is None:
            self._first_request = now
        remaining = max(0, longest-int((now-self._first_request)*1000))
        self.timer.start(min(quiet, remaining))

    def cancel(self):
        self.timer.stop()
        self._first_request = None

    def _flush(self):
        self.cancel()
        self._callback()
