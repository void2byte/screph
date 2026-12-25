"""Closing one window of a process asks whether to close its partner window."""

import pytest
from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from screen_selector.tray.paired_window_close import (
    BOTH,
    CANCEL,
    SETTING_KEY,
    SINGLE,
    PairedWindowClose,
)


class _Settings:
    def __init__(self, value="ask"):
        self.values = {SETTING_KEY: value}

    def get_setting(self, key, default=None, expected_type=None):
        return self.values.get(key, default)

    def set_setting(self, key, value):
        self.values[key] = value
        return True


class _Tray(QObject):
    def __init__(self, settings):
        super().__init__()
        self.settings_manager = settings
        self._cleanup_started = False
        self._shutdown_admitted = False
        self.selector_window = None
        self.management_window = None


class _Close:
    def __init__(self, spontaneous=True):
        self._spontaneous = spontaneous
        self.ignored = False

    def type(self):
        return QEvent.Type.Close

    def spontaneous(self):
        return self._spontaneous

    def ignore(self):
        self.ignored = True


@pytest.fixture
def pair(qtbot):
    def build(value="ask"):
        tray = _Tray(_Settings(value))
        tray.selector_window, tray.management_window = QWidget(), QWidget()
        for window in (tray.selector_window, tray.management_window):
            qtbot.addWidget(window)
            window.show()
        paired = PairedWindowClose(tray)
        return tray, paired

    return build


def test_remembered_single_closes_only_this_window(pair):
    tray, paired = pair(SINGLE)
    event = _Close()
    assert paired.eventFilter(tray.selector_window, event) is False
    assert not event.ignored
    assert tray.management_window.isVisible()


def test_closing_settings_with_both_closes_the_workspace_first(pair):
    tray, paired = pair(BOTH)
    assert paired.eventFilter(tray.management_window, _Close()) is False
    assert not tray.selector_window.isVisible()


def test_workspace_that_stays_open_keeps_settings_open_too(pair):
    tray, paired = pair(BOTH)

    class Staying(QWidget):
        def closeEvent(self, event):
            event.ignore()  # e.g. the user chose "Stay" after a failed autosave

    tray.selector_window = Staying()
    tray.selector_window.show()
    event = _Close()
    assert paired.eventFilter(tray.management_window, event) is True
    assert event.ignored
    tray.selector_window.deleteLater()


def test_closing_workspace_with_both_hides_settings_after_it_closed(pair, qtbot):
    tray, paired = pair(BOTH)
    assert paired.eventFilter(tray.selector_window, _Close()) is False
    tray.selector_window.hide()  # the workspace's own close completes
    qtbot.waitUntil(lambda: not tray.management_window.isVisible())


def test_no_question_for_programmatic_close_hidden_partner_or_exit(pair, monkeypatch):
    tray, paired = pair()
    monkeypatch.setattr(paired, "ask", lambda *_a, **_k: pytest.fail("must not ask"))
    assert paired.eventFilter(tray.selector_window, _Close(spontaneous=False)) is False
    tray.management_window.hide()
    assert paired.eventFilter(tray.selector_window, _Close()) is False
    tray.management_window.show()
    tray._shutdown_admitted = True
    assert paired.eventFilter(tray.selector_window, _Close()) is False


def test_cancel_keeps_both_windows(pair, monkeypatch):
    tray, paired = pair()
    monkeypatch.setattr(paired, "ask", lambda *_a, **_k: CANCEL)
    event = _Close()
    assert paired.eventFilter(tray.selector_window, event) is True
    assert event.ignored and tray.management_window.isVisible()


def test_dialog_remembers_the_choice(pair, qtbot):
    tray, paired = pair()

    def answer():
        box = QApplication.activeModalWidget()
        assert isinstance(box, QMessageBox) and box.objectName() == "pairedWindowCloseDialog"
        assert "PID" in box.informativeText()
        box.checkBox().setChecked(True)
        box.findChild(QObject, "pairedWindowCloseSingle").click()

    QTimer.singleShot(50, answer)
    assert paired.ask(tray.selector_window, closing_selector=True) == SINGLE
    assert tray.settings_manager.values[SETTING_KEY] == SINGLE
