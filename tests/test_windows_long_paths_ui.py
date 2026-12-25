import sys

import pytest
from PySide6.QtCore import QEvent, QProcess, Qt, QTranslator
from PySide6.QtWidgets import QPushButton

from gui import windows_long_paths as ui
from runtime.filesystem.windows import LongPathsStatus


def test_optional_client_setup_does_not_elevate_when_opening_settings(qtbot, monkeypatch):
    monkeypatch.setattr(ui, "read_long_paths_status", lambda: LongPathsStatus.DISABLED)
    monkeypatch.setattr(ui, "long_paths_enable_command", lambda: pytest.fail("Unrequested repair"))
    button = ui.WindowsLongPathsButton()
    qtbot.addWidget(button)
    button.show()
    assert button.isEnabled()
    assert button._dialog is None
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    dialog = button._dialog
    assert dialog.isVisible()
    assert dialog.findChild(QPushButton, "enableWindowsLongPaths").isEnabled()
    qtbot.mouseClick(dialog.findChild(QPushButton, "closeWindowsLongPathsSetup"), Qt.MouseButton.LeftButton)
    assert button._dialog is None


@pytest.mark.parametrize("readback_enabled,cancelled", [(True, False), (False, False), (False, True)])
def test_helper_is_async_readback_required_and_close_waits_for_uac(
    qtbot, monkeypatch, readback_enabled, cancelled,
):
    status = [LongPathsStatus.DISABLED]
    monkeypatch.setattr(ui, "read_long_paths_status", lambda: status[0])
    payload = '{"error":"uac_cancelled"}' if cancelled else '{"enabled":true}'
    monkeypatch.setattr(ui, "long_paths_enable_command", lambda: (
        sys.executable, ["-c", f"import sys; sys.stdin.read(1); print({payload!r}, flush=True)"],
    ))
    dialog = ui.WindowsLongPathsDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    enable = dialog.findChild(QPushButton, "enableWindowsLongPaths")
    close = dialog.findChild(QPushButton, "closeWindowsLongPathsSetup")
    qtbot.mouseClick(enable, Qt.MouseButton.LeftButton)
    try:
        qtbot.waitUntil(lambda: dialog._process.state() == QProcess.ProcessState.Running)
        assert not enable.isEnabled() and not close.isEnabled()
        qtbot.keyClick(dialog, Qt.Key.Key_Escape)
        dialog.close()
        assert dialog.isVisible(), "Pending helper must keep its GUI owner alive"
        if readback_enabled:
            status[0] = LongPathsStatus.ENABLED
        with qtbot.waitSignal(dialog._process.finished, timeout=10000):
            dialog._process.write(b"\n")
        assert close.isEnabled()
        assert enable.isEnabled() is not readback_enabled
        if readback_enabled:
            expected = dialog.tr(
                "Long paths are enabled. Close Screph and open it again so the "
                "new process uses this setting. Restart other running "
                "development tools too; Windows may require a restart."
            )
            assert dialog._status.text() == expected
        elif cancelled:
            assert dialog._status.text() == dialog.tr(
                "Administrator approval was cancelled. You can try again or "
                "close this dialog."
            )
        else:
            assert dialog._status.text() == dialog.tr(
                "Windows did not confirm that long paths are enabled. Try again "
                "or ask your administrator if this computer is managed."
            )
        qtbot.mouseClick(close, Qt.MouseButton.LeftButton)
        assert not dialog.isVisible()
    finally:
        if dialog._process.state() != QProcess.ProcessState.NotRunning:
            with qtbot.waitSignal(dialog._process.finished, timeout=10000):
                dialog._process.kill()


def test_missing_helper_can_be_closed_and_retried(qtbot, monkeypatch):
    monkeypatch.setattr(ui, "read_long_paths_status", lambda: LongPathsStatus.DISABLED)
    monkeypatch.setattr(ui, "long_paths_enable_command", lambda: (
        "screph-nonexistent-windows-prerequisite-helper", [],
    ))
    dialog = ui.WindowsLongPathsDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    with qtbot.waitSignal(dialog._process.errorOccurred):
        qtbot.mouseClick(dialog._enable, Qt.MouseButton.LeftButton)
    assert dialog._enable.isEnabled() and dialog._close.isEnabled()
    assert dialog._status.text() == dialog.tr(
        "The long-path setup helper could not be started. Repair the Screph "
        "installation or ask your administrator to enable long paths."
    )


def test_already_enabled_machine_never_requests_elevation(qtbot, monkeypatch):
    monkeypatch.setattr(ui, "read_long_paths_status", lambda: LongPathsStatus.ENABLED)
    monkeypatch.setattr(ui, "long_paths_enable_command", lambda: pytest.fail("Unnecessary elevation"))
    dialog = ui.WindowsLongPathsDialog()
    qtbot.addWidget(dialog)
    assert not dialog._enable.isEnabled()
    assert dialog._status.text() == dialog.tr(
        "Windows long paths are already enabled."
    )


@pytest.mark.parametrize("locale,button_text", [
    ("ru_RU", "Включить длинные пути"), ("zh_CN", "启用长路径"),
])
def test_language_switch_preserves_consent_state(qtbot, qapp, monkeypatch, locale, button_text):
    monkeypatch.setattr(ui, "read_long_paths_status", lambda: LongPathsStatus.DISABLED)
    dialog = ui.WindowsLongPathsDialog()
    qtbot.addWidget(dialog)
    translator = QTranslator()
    assert translator.load(f"i18n/{locale}_auto.qm")
    qapp.installTranslator(translator)
    try:
        qapp.sendEvent(dialog, QEvent(QEvent.Type.LanguageChange))
        assert dialog._enable.text() == button_text
        assert dialog._enable.isEnabled() and dialog._close.isEnabled()
        assert dialog._process.state() is QProcess.ProcessState.NotRunning
    finally:
        qapp.removeTranslator(translator)
