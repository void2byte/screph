"""Filtering Code history keeps details and actions bound to the visible row."""
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLineEdit, QListWidget, QPushButton, QTabWidget, QTextEdit, QWidget

from ide_interaction.codegen.gui.dialogs import (
    show_runtime_diagnostics_dialog,
    show_runtime_history_dialog,
)


@pytest.mark.parametrize("diagnostics", [False, True])
def test_filter_updates_details_and_disables_actions_when_empty(qtbot, monkeypatch, diagnostics):
    import ui_common.non_blocking_dialogs as dialog_module

    opened = []
    monkeypatch.setattr(dialog_module, "show_non_blocking_dialog", lambda dialog, **_: opened.append(dialog))
    owner = QWidget()
    qtbot.addWidget(owner)
    entries = [
        {"ts": "first", "event": "completed", "script_path": "alpha.py", "log_path": "alpha.log",
         "bundle_name": "alpha", "bundle_dir": "alpha", "state": "completed"},
        {"ts": "second", "event": "failed", "script_path": "beta.py",
         "bundle_name": "beta", "bundle_dir": "beta", "state": "failed"},
    ]
    if diagnostics:
        show_runtime_diagnostics_dialog(
            owner, entries, lambda path: {"summary_text": path.name, "bundle_name": path.name},
            open_bundle=lambda _: None, send_to_builder=lambda _: None,
        )
    else:
        show_runtime_history_dialog(owner, entries, open_script=lambda _: None, open_log=lambda _: None)
    dialog = opened[0]
    prefix = "codegenRuntimeDiagnostics" if diagnostics else "codegenRuntimeHistory"
    search = dialog.findChild(QLineEdit, prefix + "Filter")
    details = dialog.findChild(QTextEdit, prefix + "Details")
    rows = dialog.findChild(QListWidget, prefix + "List")
    copy = dialog.findChild(QPushButton, prefix + "Copy")
    open_log = dialog.findChild(QPushButton, "codegenRuntimeHistoryOpenLog")
    buttons = dialog.findChildren(QPushButton)
    assert "alpha" in details.toPlainText()
    if not diagnostics:
        assert details.toPlainText().count("alpha.py") == 1
        assert open_log.isEnabled()

    search.setText("beta")
    assert rows.count() == 1
    assert "beta" in details.toPlainText()
    assert "alpha" not in details.toPlainText()
    if not diagnostics:
        assert not open_log.isEnabled()

    search.setText("no matching entry")
    assert rows.count() == 0
    assert not copy.isEnabled()
    assert all(not button.isEnabled() for button in buttons[:-1])
    assert buttons[-1].isEnabled()  # Closing remains available.
    assert "по выбранным фильтрам" in details.toPlainText()

    search.clear()
    assert rows.count() == 2
    assert "alpha" in details.toPlainText()
    assert copy.isEnabled()


@pytest.mark.parametrize("diagnostics", [False, True])
def test_history_responsive_tabs_preserve_filtered_selection(qtbot, monkeypatch, diagnostics):
    import ui_common.non_blocking_dialogs as dialog_module

    opened = []
    monkeypatch.setattr(dialog_module, "show_non_blocking_dialog", lambda dialog, **_: opened.append(dialog))
    owner = QWidget()
    qtbot.addWidget(owner)
    entries = [
        {"ts": "same", "event": "completed", "script_path": "alpha.py", "bundle_dir": "alpha", "bundle_name": "alpha"},
        {"ts": "same", "event": "completed", "script_path": "beta.py", "bundle_dir": "beta", "bundle_name": "beta"},
        {"ts": "same", "event": "completed", "script_path": "beta.py", "bundle_dir": "beta", "bundle_name": "beta"},
    ]
    opened_paths = []
    if diagnostics:
        show_runtime_diagnostics_dialog(
            owner, entries, lambda path: {"summary_text": path.name, "bundle_name": path.name},
            open_bundle=opened_paths.append,
        )
    else:
        show_runtime_history_dialog(owner, entries, open_script=opened_paths.append)
    dialog = opened[0]
    prefix = "codegenRuntimeDiagnostics" if diagnostics else "codegenRuntimeHistory"
    rows = dialog.findChild(QListWidget, prefix + "List")
    search = dialog.findChild(QLineEdit, prefix + "Filter")
    details = dialog.findChild(QTextEdit, prefix + "Details")
    tabs = dialog.findChild(QTabWidget, prefix + "DialogTabs")
    copy = dialog.findChild(QPushButton, prefix + "Copy")
    dialog.resize(1300, 680)
    dialog.show()
    qtbot.waitUntil(lambda: rows.isVisible() and details.isVisible() and not tabs.isVisible())
    rows.setCurrentRow(2)
    source_id = rows.currentItem().data(Qt.ItemDataRole.UserRole)
    search.setText("beta")
    assert rows.currentRow() == 1  # Equal records must retain their own source identity.
    assert rows.currentItem().data(Qt.ItemDataRole.UserRole) == source_id
    search.clear()
    assert rows.currentRow() == 2
    assert "beta" in details.toPlainText()
    copy.click()
    assert "beta" in QApplication.clipboard().text()
    action_text = "Открыть папку" if diagnostics else "Открыть скрипт"
    next(button for button in dialog.findChildren(QPushButton) if button.text() == action_text).click()
    assert opened_paths[-1].name == ("beta" if diagnostics else "beta.py")

    dialog.resize(700, 500)
    qtbot.waitUntil(tabs.isVisible)
    assert tabs.currentIndex() == 0
    assert rows.currentItem().data(Qt.ItemDataRole.UserRole) == source_id
    rows.setFocus()
    qtbot.keyClick(rows, Qt.Key.Key_Return)
    assert tabs.currentIndex() == 1
    assert details.isVisible() and not rows.isVisible()
    assert "beta" in details.toPlainText()
    qtbot.keyClick(details, Qt.Key.Key_Tab, Qt.KeyboardModifier.ControlModifier)
    assert tabs.currentIndex() == 0
    assert rows.isVisible()

    tabs.setCurrentIndex(1)
    dialog.resize(1300, 680)
    qtbot.waitUntil(lambda: not tabs.isVisible() and rows.isVisible() and details.isVisible())
    assert rows.currentItem().data(Qt.ItemDataRole.UserRole) == source_id
    dialog.resize(700, 500)
    qtbot.waitUntil(tabs.isVisible)
    assert tabs.currentIndex() == 1
    search.setText("alpha")
    assert rows.currentRow() == 0
    assert rows.currentItem().data(Qt.ItemDataRole.UserRole) != source_id
    assert "alpha" in details.toPlainText()
    search.setText("missing")
    assert rows.currentItem() is None
    assert "по выбранным фильтрам" in details.toPlainText()
    assert not copy.isEnabled()
