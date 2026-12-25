"""Building the Selector window opens no window of its own on the way.

A widget shown while it has no parent, and a dock made floating while it is
visible, each become a real window for a moment: it flashes on the screen at
startup and takes the keyboard focus from whatever the user was doing. Qt sends
the show event before it opens the native window, so the event alone tells it.
"""

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QWidget

from tests.test_image_edit_agent import _window


class _ShownWindows(QObject):
    def __init__(self, parent):
        super().__init__(parent)
        self.shown = []

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Show and isinstance(watched, QWidget) and watched.isWindow():
            self.shown.append(f"{type(watched).__name__} {watched.objectName()!r}")
        return False


def test_building_the_selector_window_shows_no_window(qapp, qtbot, monkeypatch, tmp_path):
    probe = _ShownWindows(qapp)
    qapp.installEventFilter(probe)
    try:
        window = _window(qtbot, monkeypatch, tmp_path)
    finally:
        qapp.removeEventFilter(probe)

    assert not window.isVisible()
    assert probe.shown == []
    # The review dock still opens as a window of its own once it is asked for.
    assert window.action_cv_review_dock.isFloating()
    assert window.action_cv_review_dock.isHidden()
