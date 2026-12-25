"""Prevent Screph OS callbacks while a shortcut recorder owns keyboard focus."""

from threading import Event, Lock
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

_recording = Event()
_state_lock = Lock()
_focus_epoch = 0


def is_shortcut_recording():
    # Safe to read from keyboard's worker thread; no QWidget access there.
    return _recording.is_set()


def shortcut_recording_snapshot():
    """A queue entry cannot survive recorder focus entering and leaving."""
    with _state_lock:
        return _recording.is_set(), _focus_epoch


def _set_recording(recording):
    global _focus_epoch
    with _state_lock:
        if _recording.is_set() == recording:
            return None
        _focus_epoch += 1
        if recording:
            _recording.set()
        else:
            _recording.clear()
        return _focus_epoch


class _RecordingFocus(QObject):
    changed = Signal(bool, int)

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        app.focusChanged.connect(self.refresh)
        app.aboutToQuit.connect(self.clear)

    def refresh(self, *_):
        widget = self.app.focusWidget()
        while widget is not None:
            if widget.property("screphShortcutRecorder"):
                self.set_recording(True)
                return
            widget = widget.parentWidget()
        self.set_recording(False)

    def set_recording(self, recording):
        epoch = _set_recording(recording)
        if epoch is not None:
            self.changed.emit(recording, epoch)

    def clear(self):
        self.set_recording(False)


def shortcut_recording_observer():
    app = QApplication.instance()
    if app is None:
        raise RuntimeError("Shortcut recorder protection requires QApplication")
    if not hasattr(app, "_shortcut_recording_focus"):
        app._shortcut_recording_focus = _RecordingFocus(app)
    return app._shortcut_recording_focus


def protect_shortcut_recorder(widget):
    widget.setProperty("screphShortcutRecorder", True)
    shortcut_recording_observer().refresh()
