from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QTimer, Qt
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton, QWidget
from shiboken6 import isValid

from ui_common import notifications
from ui_common.non_blocking_dialogs import (
    show_non_blocking_message_box,
    show_non_blocking_action_message,
)

_APP = QApplication.instance() or QApplication([])


def test_message_box_is_modeless_and_owner_keeps_it_alive(qtbot):
    owner = SimpleNamespace()
    selected = []

    dialog = show_non_blocking_message_box(
        owner,
        icon=QMessageBox.Icon.Warning,
        title="Recoverable startup error",
        text="Loading continues.",
        buttons=QMessageBox.StandardButton.Close,
        on_button=selected.append,
    )

    assert dialog.windowModality() == Qt.WindowModality.NonModal
    assert dialog.isModal() is False
    assert dialog.isVisible() is True
    assert dialog in owner._non_blocking_dialogs

    dialog.button(QMessageBox.StandardButton.Close).click()
    _APP.processEvents()

    assert selected == [QMessageBox.StandardButton.Close]
    assert dialog not in owner._non_blocking_dialogs


@pytest.mark.parametrize("level", ("information", "warning", "critical"))
def test_notification_returns_immediately_and_host_remains_usable(qtbot, level):
    owner = QWidget()
    qtbot.addWidget(owner)
    button = QPushButton("Continue editing", owner)
    clicked = []
    button.clicked.connect(lambda: clicked.append(True))
    owner.show()
    queued = []
    QTimer.singleShot(0, lambda: queued.append(True))

    dialog = getattr(notifications, level)(owner, "Result", "Operation reported")
    assert not dialog.isModal()
    assert dialog.windowModality() == Qt.WindowModality.NonModal
    assert dialog.isVisible() and owner.isEnabled()
    assert QApplication.activeModalWidget() is None
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: bool(queued))
    assert clicked == [True]
    assert dialog in owner._non_blocking_dialogs
    dialog.close()


def test_identical_notifications_coalesce_only_within_their_owner(qtbot):
    first, second = QWidget(), QWidget()
    qtbot.addWidget(first)
    qtbot.addWidget(second)
    notify = notifications.warning
    original = notify(first, "Failure", "Try again")
    assert notify(first, "Failure", "Try again") is original
    other = notify(second, "Failure", "Try again")
    assert other is not original
    original.close()
    replacement = notify(first, "Failure", "Try again")
    assert replacement is not original
    replacement.close()
    other.close()


def test_simplified_information_expires_without_acknowledgement(qtbot, monkeypatch):
    monkeypatch.setattr(notifications, "is_simplified_mode", lambda: True)
    owner = QWidget()
    qtbot.addWidget(owner)
    dialog = notifications.information(owner, "Result", "Saved")
    timer = dialog._simplified_dismiss_timer
    assert timer.isActive()
    timer.timeout.emit()
    assert dialog not in owner._non_blocking_dialogs


def test_disabling_simplified_mode_keeps_pending_information(qtbot, monkeypatch):
    enabled = [True]
    monkeypatch.setattr(notifications, "is_simplified_mode", lambda: enabled[0])
    owner = QWidget()
    qtbot.addWidget(owner)
    dialog = notifications.information(owner, "Result", "Saved")
    enabled[0] = False
    dialog._simplified_dismiss_timer.timeout.emit()
    assert dialog.isVisible()
    dialog.close()


@pytest.mark.parametrize("level", ("warning", "critical"))
def test_simplified_mode_keeps_error_details_available(qtbot, monkeypatch, level):
    monkeypatch.setattr(notifications, "is_simplified_mode", lambda: True)
    owner = QWidget()
    qtbot.addWidget(owner)
    dialog = getattr(notifications, level)(owner, "Failure", "Operation stopped")
    assert not hasattr(dialog, "_simplified_dismiss_timer")
    assert dialog.isVisible() and not dialog.isModal()
    dialog.close()


def test_destroying_host_destroys_notification_without_a_late_callback(qtbot):
    owner = QWidget()
    dialog = notifications.critical(owner, "Failure", "Already stopped")
    owner.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not isValid(owner)
    assert not isValid(dialog)


def test_provider_help_does_not_block_owner(qtbot):
    from gui.api_key_helper import show_provider_key_help

    owner = QWidget()
    qtbot.addWidget(owner)
    show_provider_key_help("openai", owner)
    (dialog,) = owner._non_blocking_dialogs
    assert not dialog.isModal() and owner.isEnabled()
    dialog.close()


@pytest.mark.parametrize("kind", ("error", "warning"))
def test_detailed_vlm_messages_keep_details_without_blocking(qtbot, kind):
    from screen_selector.cv.auto_tune import llm_dialog

    owner = QWidget()
    qtbot.addWidget(owner)
    getattr(llm_dialog, f"show_llm_{kind}_dialog")(owner, "Provider details")
    (dialog,) = owner._non_blocking_dialogs
    assert not dialog.isModal()
    assert dialog.informativeText() == "Provider details"
    assert dialog.detailedText()
    dialog.close()


@pytest.mark.parametrize("choice", ("help", "settings", "close", "destroy_owner"))
def test_optional_actions_wait_for_their_button_and_never_run_on_destruction(
    qtbot, choice
):
    owner = QWidget()
    dialog = QMessageBox(owner)
    help_button = dialog.addButton("Help", QMessageBox.ButtonRole.HelpRole)
    settings_button = dialog.addButton("Settings", QMessageBox.ButtonRole.ActionRole)
    dialog.addButton(QMessageBox.StandardButton.Close)
    actions = []
    show_non_blocking_action_message(
        dialog,
        {
            help_button: lambda: actions.append("help"),
            settings_button: lambda: actions.append("settings"),
        },
    )
    assert actions == [] and not dialog.isModal()
    if choice == "destroy_owner":
        owner.deleteLater()
    else:
        if choice == "close":
            dialog.close()
        else:
            {"help": help_button, "settings": settings_button}[choice].click()
        assert actions == ([] if choice == "close" else [choice])
        assert not owner._non_blocking_dialogs
        owner.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not isValid(dialog)
    assert actions == ([] if choice in {"close", "destroy_owner"} else [choice])
