"""Qt projection of a shared window session; no native I/O or lifetime ownership."""
from __future__ import annotations

import os

from PySide6.QtCore import QObject, QTimer, Signal

from screph_capture.window_capture_polling import request_window_open, window_result_current
from screph_capture.window_contracts import WindowInfo


class WindowTargetCatalogue(QObject):
    changed = Signal()
    selection_changed = Signal(object)

    def __init__(self, parent=None, *, session=None):
        super().__init__(parent)
        self.session = None
        self.windows = ()
        self.windows_epoch = None
        self.error = ""
        self.loading = False
        self._open_ticket = self._list_ticket = self._select_ticket = self._resolve_ticket = None
        self._accepted = None
        self._accepted_epoch = None
        self.pending_window = None
        self._pending_revision = None
        self._refresh_requested = False
        self._state_key = None
        self._timer = QTimer(self)
        self._timer.setInterval(25)
        self._timer.timeout.connect(self._poll)
        self.set_session(session)

    def set_session(self, session):
        if session is self.session:
            return
        self.session = session
        self._open_ticket = self._list_ticket = self._select_ticket = self._resolve_ticket = None
        self.windows = ()
        self.windows_epoch = self._accepted_epoch = self._pending_revision = None
        self._accepted = self._state_key = None
        self.pending_window = None
        self.loading = self._refresh_requested = False
        self.error = ""
        if session is None:
            self._timer.stop()
        else:
            self._timer.start()
        self.changed.emit()

    @property
    def selected_window(self):
        if self.session is None:
            return None
        reference = self.session.snapshot()["selected_reference"]
        if reference is None:
            return None
        for window in self.windows:
            if window.reference == reference:
                return window
        if self._accepted is not None and self._accepted.reference == reference:
            return self._accepted
        return None

    def refresh(self):
        if self.session is None:
            self.error = "window_session_owner_unavailable"
            self.changed.emit()
            return
        self.error = ""
        self.loading = self._refresh_requested = True
        self._open_ticket = request_window_open(self.session, retry=True)
        self._poll()

    def observation_epoch(self, window):
        if window is None:
            return self.session.snapshot()["epoch"] if self.session else None
        if any(row.reference == window.reference for row in self.windows):
            return self.windows_epoch
        if self._accepted is not None and self._accepted.reference == window.reference:
            return self._accepted_epoch
        return None

    def choose(self, window):
        if self.session is None:
            return
        if window is not None and not isinstance(window, WindowInfo):
            return  # A durable hint is never a selection authority.
        self.error = ""
        self.pending_window = window
        self._select_ticket = self.session.select(window.reference if window else None)
        self._pending_revision = self._select_ticket.epoch, self._select_ticket.selection_revision
        self._poll()

    def _poll(self):
        session = self.session
        if session is None:
            return
        state = session.snapshot()
        changed = False
        key = state["epoch"], state["selection_revision"], state["selected_reference"], state["state"]
        if key != self._state_key:
            self._state_key = key
            if state["state"] != "active":
                self.windows = ()
                self._accepted = None
                self.windows_epoch = self._accepted_epoch = None
            if (state["state"] != "active"
                    or self._pending_revision != (state["epoch"], state["selection_revision"])):
                self.pending_window = None
            changed = True
        if self._open_ticket is not None:
            result = self._open_ticket.poll()
            if result is not None:
                self._open_ticket = None
                if not result.ok:
                    self.error = result.error_code
                    self.loading = self._refresh_requested = False
                changed = True
        if self._refresh_requested and self._open_ticket is None and self._list_ticket is None:
            if state["state"] == "active":
                self._refresh_requested = False
                self._list_ticket = session.enumerate_windows(exclude_process_id=os.getpid())
            elif state["state"] not in {"new", "opening"}:
                self.error = state["error_code"] or "window_reopen_required"
                self.loading = self._refresh_requested = False
                changed = True
        if self._list_ticket is not None:
            result = self._list_ticket.poll()
            if result is not None:
                self._list_ticket = None
                self.loading = False
                if result.ok and window_result_current(session, result):
                    self.windows = result.value
                    self.windows_epoch = result.epoch
                else:
                    self.error = result.error_code or "window_epoch_changed"
                changed = True
        if self._select_ticket is not None:
            result = self._select_ticket.poll()
            if result is not None:
                self._select_ticket = None
                self.pending_window = None
                self._pending_revision = None
                if result.ok and window_result_current(session, result, selection=True):
                    self._accepted = result.value
                    self._accepted_epoch = result.epoch
                    self.selection_changed.emit(result.value)
                else:
                    self.error = result.error_code or "window_selection_changed"
                changed = True
        reference = session.snapshot()["selected_reference"]
        if reference is not None and self.selected_window is None and self._resolve_ticket is None:
            self._resolve_ticket = session.resolve(reference)
        if self._resolve_ticket is not None:
            result = self._resolve_ticket.poll()
            if result is not None:
                self._resolve_ticket = None
                if result.ok and window_result_current(session, result):
                    if result.value.reference == session.snapshot()["selected_reference"]:
                        self._accepted = result.value
                        self._accepted_epoch = result.epoch
                else:
                    self.error = result.error_code or "window_epoch_changed"
                changed = True
        if changed:
            self.changed.emit()
