"""One CAS writer drains coalesced immutable drafts without a Qt event loop.

Closing or deleting the QObject disables callbacks, never joins filesystem I/O
without a deadline, and never starts a competing writer. The newest queued
snapshot (including a cleared draft) remains ordered after an active write.
After a timeout it may finish in the daemon; process exit can still lose that
unsaved revision. Only a True close result confirms the newest snapshot saved.
"""

import json
from threading import Event, Lock, Thread

from PySide6.QtCore import QObject, Qt, Signal, Slot

from feedback.draft import FeedbackDraft
from ui_common.context_picker.contracts import canonical_bytes


class _WriterState:
    """Pure Python queue state survives QObject destruction until drained."""

    def __init__(self, store):
        self.store = store
        self.lock = Lock()
        self.done = Event()
        self.done.set()
        self.closing = False
        self.running = False
        self.generation = 0
        self.saved_generation = 0
        self.latest = None
        self.pending = None

    def close_callbacks(self, *_):
        with self.lock:
            self.closing = True

    def start_locked(self, emit):
        if self.running or self.pending is None:
            return
        self.running = True
        self.done.clear()
        try:
            Thread(target=_write, args=(self, emit), name="feedback-draft-io", daemon=True).start()
        except (RuntimeError, OSError):
            self.running = False
            self.done.set()
            if not self.closing:
                emit(self.generation, False)


def _write(state, emit):
    while True:
        with state.lock:
            generation, payload = state.pending
            state.pending = None
        try:
            state.store.save(FeedbackDraft.from_dict(json.loads(payload)))
        except Exception:
            # Report failure without paths/content; retain latest for explicit retry.
            success = False
        else:
            success = True
        with state.lock:
            if success:
                state.saved_generation = generation
            if not state.closing:
                emit(generation, success)
            if state.pending is None:
                state.running = False
                state.done.set()
                return


class DraftPersistence(QObject):
    saved = Signal(bool)
    _delivered = Signal(int, bool)

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store = store
        self._state = _WriterState(store)
        self.destroyed.connect(self._state.close_callbacks)
        self._delivered.connect(self._finished, Qt.ConnectionType.QueuedConnection)

    @property
    def busy(self):
        with self._state.lock:
            return self._state.running

    def save(self, draft):
        payload = canonical_bytes(draft.to_dict())
        state = self._state
        with state.lock:
            if state.closing:
                raise RuntimeError("Feedback persistence is closing")
            state.generation += 1
            state.latest = state.pending = (state.generation, payload)
            state.start_locked(self._delivered.emit)

    @Slot(int, bool)
    def _finished(self, generation, success):
        state = self._state
        with state.lock:
            deliver = not state.closing and generation == state.generation
        if deliver:
            self.saved.emit(success)

    def close(self, *, timeout_ms: int = 1500) -> bool:
        """Bounded drain without GUI callbacks or synchronous filesystem work.

        Call save(current_draft) first when an outer debounce is pending. False
        means newest data is not confirmed durable; the same daemon keeps its
        ordered pending snapshot. Repeated close may retry a completed failed
        write, but cannot compete with an active writer. Destruction is safe
        even after False and suppresses all queued/late callbacks.
        """
        if type(timeout_ms) is not int or timeout_ms < 0:
            raise ValueError("Invalid feedback shutdown timeout")
        state = self._state
        with state.lock:
            state.closing = True
            if not state.running and state.saved_generation != state.generation:
                state.pending = state.latest
                state.start_locked(self._delivered.emit)
        if not state.done.wait(timeout_ms / 1000):
            return False
        with state.lock:
            return state.saved_generation == state.generation
