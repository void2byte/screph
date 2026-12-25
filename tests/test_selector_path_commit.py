"""The shared Selector page never persists a path while it is being typed."""

from copy import deepcopy
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt

from gui.main_window import MainWindow, SelectorSettingsWidget
from settings_modules.settings_manager import SettingsManager


@pytest.fixture
def page(qtbot, tmp_path, monkeypatch):
    manager = SettingsManager(str(tmp_path / "settings.json"))
    widget = SelectorSettingsWidget(manager)
    qtbot.addWidget(widget)
    widget.tab_widget.setCurrentWidget(widget.ui_tab)
    widget.show()
    writes = []
    original = manager._persist

    def persist(payload):
        writes.append(deepcopy(payload))
        original(payload)

    monkeypatch.setattr(manager, "_persist", persist)
    return SimpleNamespace(widget=widget, manager=manager, writes=writes)


def type_path(qtbot, page, value):
    edit = page.widget.ui_tab.path_edit
    qtbot.mouseClick(edit, Qt.MouseButton.LeftButton)
    qtbot.keyClick(edit, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    qtbot.keyClicks(edit, value)


def test_invalid_typing_and_focus_finish_do_not_save(page, qtbot):
    original = page.manager.get_setting("ui.auto_save_path")
    type_path(qtbot, page, "relative-path")
    assert page.widget.ui_tab.path_error.text()
    assert page.writes == []
    page.widget.ui_tab.border_spin.setFocus()
    assert page.writes == []
    assert page.manager.get_setting("ui.auto_save_path") == original


def test_valid_path_saves_once_only_when_edit_finishes(page, qtbot, tmp_path):
    target = str(tmp_path / "autosaves")
    type_path(qtbot, page, target)
    assert page.writes == []
    page.widget.ui_tab.border_spin.setFocus()
    qtbot.waitUntil(lambda: len(page.writes) == 1)
    assert page.manager.get_setting("ui.auto_save_path") == target
    qtbot.mouseClick(page.widget.ui_tab.path_edit, Qt.MouseButton.LeftButton)
    page.widget.ui_tab.border_spin.setFocus()
    assert len(page.writes) == 1
    assert not (tmp_path / "autosaves").exists()


def test_other_control_does_not_include_an_unfinished_path(page, qtbot):
    original = page.manager.get_setting("ui.auto_save_path")
    type_path(qtbot, page, "invalid-path")
    page.widget.ui_tab.border_spin.setValue(7)
    assert len(page.writes) == 1
    assert page.writes[0]["ui"]["auto_save_path"] == original
    assert page.manager.get_setting("ui.selection_border_width") == 7
    assert page.widget.ui_tab.path_edit.text() == "invalid-path"


def test_get_config_and_overall_save_reject_invalid_input_before_other_pages(page, qtbot):
    type_path(qtbot, page, "invalid-path")
    with pytest.raises(ValueError):
        page.widget.get_config()
    requested, messages = [], []

    def get_page(attr, *, create):
        requested.append(attr)
        assert create is False
        assert attr == "selector_settings_widget"
        return page.widget

    host = SimpleNamespace(
        settings_manager=page.manager,
        _page_widget_for_attr=get_page,
        status_bar=SimpleNamespace(showMessage=messages.append),
        tr=lambda text: text,
    )
    assert MainWindow.save_config(host) is False
    assert requested == ["selector_settings_widget"]
    assert page.writes == []
    assert messages


def test_get_config_commits_a_valid_unfinished_path_once(page, qtbot, tmp_path):
    target = str(tmp_path / "autosaves")
    type_path(qtbot, page, target)
    assert page.widget.get_config()["ui"]["auto_save_path"] == target
    assert page.manager.get_setting("ui.auto_save_path") == target
    assert len(page.writes) == 1
