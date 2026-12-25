"""The Selector settings dialog must not accept a failed explicit save.

Real QDialog/button box, accept override and Qt signals; only tab providers,
SettingsManager and warning presentation are doubles. No native hooks, disk
failures, full Selector/Assistant runtime or tray popup presentation is tested.
"""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QSpinBox, QVBoxLayout, QWidget

from settings_modules import selector_settings_dialog as subject


class _SettingsTab(QWidget):
    def __init__(self):
        super().__init__()
        self.minimum = QSpinBox(self)
        self.minimum.setRange(1, 100)
        self.minimum.setValue(25)
        QVBoxLayout(self).addWidget(self.minimum)

    def get_settings(self):
        return {"selection": {"min_width": self.minimum.value()}}


@pytest.fixture
def surface(qtbot, monkeypatch):
    def create_tab(dialog):
        tab = _SettingsTab()
        dialog.tab_widget.addTab(tab, "test settings")
        dialog.settings_tabs.append(tab)

    monkeypatch.setattr(subject.SelectorSettingsDialog, "_create_selection_tab", create_tab)
    for name in (
        "_create_semantic_selection_tab", "_create_ai_agent_tab",
        "_create_ui_tab", "_create_files_tab",
    ):
        monkeypatch.setattr(subject.SelectorSettingsDialog, name, lambda self: None)
    settings = Mock()
    settings.apply_settings_patch.return_value = True
    settings.get_setting.side_effect = lambda key, default=None, **kwargs: default
    settings.is_dirty.return_value = False  # No unrelated Cancel prompt at teardown.
    warning = Mock()
    monkeypatch.setattr(subject.notifications, "warning", warning)
    dialog = subject.SelectorSettingsDialog(settings_manager=settings)
    qtbot.addWidget(dialog)
    accepted, changed = Mock(), Mock()
    dialog.accepted.connect(accepted)
    dialog.settings_changed.connect(changed)
    dialog.show()
    qtbot.waitUntil(dialog.isVisible)
    return SimpleNamespace(
        dialog=dialog, settings=settings, warning=warning,
        accepted=accepted, changed=changed,
        buttons=dialog.findChild(QDialogButtonBox),
        tab=dialog.settings_tabs[0],
    )


@pytest.mark.parametrize("button", ["Apply", "Ok"])
def test_failed_save_keeps_dialog_and_fields_for_explicit_retry(surface, qtbot, button):
    s = surface
    control = s.buttons.button(getattr(QDialogButtonBox.StandardButton, button))
    s.tab.minimum.setValue(31)
    payload = {"selection.min_width": 31}
    s.settings.apply_settings_patch.return_value = False

    for attempts in (1, 2):
        qtbot.mouseClick(control, Qt.MouseButton.LeftButton)
        assert s.settings.apply_settings_patch.call_count == attempts
        s.settings.apply_settings_patch.assert_called_with(payload, {"selection.min_width": 25})
        assert s.dialog.isVisible()
        assert s.dialog.result() != QDialog.DialogCode.Accepted
        s.accepted.assert_not_called()
        s.changed.assert_not_called()
        assert s.warning.call_count == attempts
        assert s.warning.call_args.args[0] is s.dialog
        assert s.warning.call_args.args[1] and s.warning.call_args.args[2]
        assert s.tab.minimum.value() == 31

    s.settings.apply_settings_patch.return_value = True
    qtbot.mouseClick(control, Qt.MouseButton.LeftButton)
    assert s.settings.apply_settings_patch.call_count == 3
    s.settings.apply_settings_patch.assert_called_with(payload, {"selection.min_width": 25})
    s.changed.assert_called_once_with({"selection": {"min_width": 31}})
    assert s.warning.call_count == 2
    assert s.tab.minimum.value() == 31
    if button == "Ok":
        s.accepted.assert_called_once_with()
        assert s.dialog.result() == QDialog.DialogCode.Accepted
        assert not s.dialog.isVisible()
    else:
        s.accepted.assert_not_called()
        assert s.dialog.isVisible()  # Successful Apply still does not close.


@pytest.mark.parametrize("saved", [False, True])
def test_apply_result_reflects_write_without_accepting(surface, monkeypatch, saved):
    s = surface
    s.settings.apply_settings_patch.return_value = saved
    s.tab.minimum.setValue(31)
    monkeypatch.setattr(s.dialog, "tr", lambda text: "translated: " + text)
    assert s.dialog.apply_settings() is saved
    s.settings.apply_settings_patch.assert_called_once_with({"selection.min_width": 31}, {"selection.min_width": 25})
    assert s.dialog.isVisible()
    s.accepted.assert_not_called()
    assert s.changed.call_count == int(saved)
    if saved:
        s.warning.assert_not_called()
    else:
        assert all(text.startswith("translated: ") for text in s.warning.call_args.args[1:])


def test_initial_successful_ok_preserves_the_accepted_contract(surface, qtbot):
    s = surface
    qtbot.mouseClick(
        s.buttons.button(QDialogButtonBox.StandardButton.Ok), Qt.MouseButton.LeftButton
    )
    s.settings.apply_settings_patch.assert_not_called()
    s.changed.assert_not_called()
    s.accepted.assert_called_once_with()
    assert s.dialog.result() == QDialog.DialogCode.Accepted
    assert not s.dialog.isVisible()
    s.warning.assert_not_called()
