from PySide6.QtCore import Qt
from types import SimpleNamespace
from PySide6.QtCore import QCoreApplication, QEvent, QObject, Signal
from PySide6.QtGui import QKeySequence
import pytest
from gui.hotkeys_editor import HotkeysEditor, ShortcutRow


@pytest.fixture
def settings_page(qtbot, monkeypatch, tmp_path):
    from gui.hotkeys_settings_tab import HotkeysSettingsTab
    from tests.test_shortcut_service import SettingsAdapter, DEFINITIONS
    from ui_common.shortcut_service import ShortcutService

    class Translation(QObject):
        language_changed = Signal(str)

    translation = Translation()
    monkeypatch.setattr("gui.base_tab.get_translation_manager", lambda *_: translation)
    manager = SettingsAdapter(tmp_path / "keys.json")
    service = ShortcutService(manager, DEFINITIONS)
    service.apply(service.bindings())
    rows = lambda: [
        ShortcutRow(d.action_id, "Инструменты", d.action_id, "Холст", d.default)
        for d in DEFINITIONS
    ]
    page = HotkeysSettingsTab(manager, service, rows)
    qtbot.addWidget(page)
    page.editor.tree.setCurrentItem(page.editor.tree.topLevelItem(0).child(0))
    return page, service


def test_settings_page_blocks_conflicts_and_applies_only_explicitly(
    settings_page, qtbot
):
    page, service = settings_page
    page.editor.key_edit.setKeySequence(QKeySequence("Shift+Q"))
    assert not page.editor.apply_button.isEnabled()
    with pytest.raises(ValueError):
        page.get_config()
    assert service.sequence("purpose") == "Alt+1"
    page.editor.key_edit.setKeySequence(QKeySequence("Alt+9"))
    assert service.sequence("purpose") == "Alt+1"
    qtbot.mouseClick(page.editor.apply_button, Qt.MouseButton.LeftButton)
    assert service.sequence("purpose") == "Alt+9"
    page.editor.key_edit.setKeySequence(QKeySequence("Alt+8"))
    qtbot.mouseClick(page.editor.discard_button, Qt.MouseButton.LeftButton)
    assert page.editor.bindings()["purpose"] == "Alt+9"


def test_external_binding_change_preserves_draft_until_discard(settings_page, qtbot):
    page, service = settings_page
    page.editor.key_edit.setKeySequence(QKeySequence("Alt+9"))
    elsewhere = service.bindings()
    elsewhere["purpose"] = "Alt+8"
    assert service.apply(elsewhere)[0]
    assert page.editor.bindings()["purpose"] == "Alt+9"
    assert not page.editor.apply_button.isEnabled()
    qtbot.mouseClick(page.editor.discard_button, Qt.MouseButton.LeftButton)
    assert page.editor.bindings()["purpose"] == "Alt+8"


def test_recording_blocks_os_callback_and_releases_on_focus_change(
    settings_page, qtbot, monkeypatch
):
    from ui_common.shortcut_recording import is_shortcut_recording
    from screen_selector.tray.hotkeys import KeyboardHotkeyManager
    from screen_selector.tray import hotkeys

    callbacks = []
    monkeypatch.setattr(hotkeys, "keyboard", SimpleNamespace(
        add_hotkey=lambda _key, callback, **_kw: callbacks.append(callback),
        remove_hotkey=lambda _key: None,
    ))
    monkeypatch.setattr(hotkeys, "supports_global_hotkeys", lambda: True)
    monkeypatch.setattr(
        KeyboardHotkeyManager, "is_hotkey_registered_elsewhere", lambda *_: False
    )
    page, _ = settings_page
    manager = KeyboardHotkeyManager(page, platform="windows")
    fired = []
    manager.hotkey_triggered.connect(fired.append)
    assert manager.register_hotkey("Ctrl+Alt+S", lambda: None)
    page.show()
    page.activateWindow()
    page.editor.search.setFocus()
    qtbot.waitUntil(page.editor.search.hasFocus)
    assert not is_shortcut_recording()
    callbacks[0]()  # Queue before recorder focus, deliver with the captured epoch.
    page.editor.key_edit.setFocus()
    assert page.editor.key_edit.hasFocus()
    assert is_shortcut_recording()
    QCoreApplication.sendPostedEvents(manager, QEvent.Type.MetaCall.value)
    assert not fired
    callbacks[0]()  # backend thread-side guard
    QCoreApplication.sendPostedEvents(manager, QEvent.Type.MetaCall.value)
    assert not fired
    page.editor.search.setFocus()
    qtbot.waitUntil(lambda: not is_shortcut_recording())
    callbacks[0]()
    qtbot.waitUntil(lambda: fired == ["Ctrl+Alt+S"])
    page.editor.key_edit.setFocus()
    qtbot.waitUntil(is_shortcut_recording)
    page.hide()
    qtbot.waitUntil(lambda: not is_shortcut_recording())


def test_edit_is_draft_and_filter_finds_action_across_groups(qtbot):
    editor = HotkeysEditor()
    qtbot.addWidget(editor)
    rows = [
        ShortcutRow("element", "Создание", "Элемент", "Холст", "Alt+1"),
        ShortcutRow(
            "previous", "Навигация", "Предыдущий инструмент", "Холст", "Shift+Q"
        ),
    ]
    editor.set_rows(rows)
    editor.set_bindings({"element": "Alt+1", "previous": "Shift+Q"})
    applied = []
    editor.apply_requested.connect(lambda: applied.append(editor.bindings()))
    editor.show()
    editor.tree.setCurrentItem(editor.tree.topLevelItem(0).child(0))
    editor.key_edit.setFocus()
    qtbot.keyClick(editor.key_edit, Qt.Key.Key_9, Qt.KeyboardModifier.AltModifier)
    qtbot.waitUntil(lambda: editor.bindings()["element"] == "Alt+9")
    assert not applied
    qtbot.mouseClick(editor.apply_button, Qt.MouseButton.LeftButton)
    assert applied[0]["element"] == "Alt+9"
    editor.search.setText("предыдущий")
    assert editor.tree.topLevelItem(0).isHidden()
    assert not editor.tree.topLevelItem(1).isHidden()


def test_clear_reset_and_retranslation_keep_selection_and_draft(qtbot):
    editor = HotkeysEditor()
    qtbot.addWidget(editor)
    editor.set_rows([ShortcutRow("purpose", "Создание", "Элемент", "Холст", "Alt+1")])
    editor.set_bindings({"purpose": "Alt+9"})
    editor.tree.setCurrentItem(editor.tree.topLevelItem(0).child(0))
    qtbot.mouseClick(editor.clear_button, Qt.MouseButton.LeftButton)
    assert editor.bindings() == {"purpose": ""}
    editor.set_rows([ShortcutRow("purpose", "Create", "Element", "Canvas", "Alt+1")])
    assert editor.selected_id() == "purpose"
    assert editor.bindings() == {"purpose": ""}
    qtbot.mouseClick(editor.reset_button, Qt.MouseButton.LeftButton)
    assert editor.bindings() == {"purpose": "Alt+1"}


def test_global_filter_uses_finite_presets_and_keeps_clear_draft(qtbot):
    from gui.shortcut_catalog import shortcut_rows
    from screen_selector.tray.hotkey_protocol import HOTKEY_MAPPING

    editor = HotkeysEditor()
    qtbot.addWidget(editor)
    editor.set_rows(shortcut_rows())
    editor.select_global_scope()
    assert editor.selected_id() == "tray.screenshot"
    assert editor.key_edit.isHidden()
    assert not editor.preset_edit.isHidden()
    assert editor.preset_edit.count() == len(HOTKEY_MAPPING) + 1
    assert all(item.isHidden() == (editor._rows[key].scope != "global")
               for key, item in editor._items.items())
    editor.preset_edit.setCurrentIndex(editor.preset_edit.findData("Alt+F10"))
    assert editor.bindings()["tray.screenshot"] == "Alt+F10"
    qtbot.mouseClick(editor.clear_button, Qt.MouseButton.LeftButton)
    assert editor.bindings()["tray.screenshot"] == ""
    assert editor.preset_edit.currentData() == ""
    editor.set_rows(shortcut_rows())
    assert editor.selected_id() == "tray.screenshot"
    assert editor.bindings()["tray.screenshot"] == ""
    editor.set_global_enabled(False)
    assert not editor.global_enabled.isChecked()
