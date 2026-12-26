"""Real Canvas key delivery, live settings and both creation pickers."""

import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QLineEdit, QPlainTextEdit, QSpinBox

from screen_selector.selector.application.creation_tools import CreationIntent
from screen_selector.selector.ui.tools.panel import ToolsPanel
from screen_selector.selector.ui.tools.panel_components.intent_picker import (
    SHORTCUT_ROLE,
)
from screen_selector.selector.ui.tools.panel_components.shortcuts import (
    command_display,
    command_sequence,
    matching_command,
)
from test_canvas_context_menu import scene
from test_shortcut_service import SettingsAdapter


@pytest.fixture
def keys_scene(scene, qtbot, tmp_path):
    canvas, view, *_ = scene
    manager = SettingsAdapter(tmp_path / "keys.json")
    panel = ToolsPanel(
        settings_manager=manager, tool_activation_guard=canvas.can_switch_tool
    )
    qtbot.addWidget(panel)
    canvas.main_window_logic.tools_panel = panel
    panel.mode_changed.connect(canvas.set_mode)
    canvas.mode_changed.connect(panel.set_current_mode_display)
    panel.set_current_mode_display(canvas.mode.value)
    view.activateWindow()
    view.setFocus()
    qtbot.waitUntil(view.hasFocus)
    return canvas, view, panel, manager


@pytest.mark.parametrize("number,intent", tuple(enumerate(CreationIntent, 1)))
def test_each_intent_reaches_real_canvas(keys_scene, qtbot, number, intent):
    canvas, view, panel, _ = keys_scene
    qtbot.keyClick(
        view, getattr(Qt.Key, f"Key_{number}"), Qt.KeyboardModifier.AltModifier
    )
    assert panel.current_creation_spec().intent == intent
    assert canvas.mode.value == panel.current_creation_spec().mode.value
    assert (
        panel.current_creation_spec().shape
        in panel.current_creation_spec().descriptor.allowed_shapes
    )


def test_live_rebind_clear_reset_and_popup_labels(keys_scene, qtbot):
    canvas, view, panel, _ = keys_scene
    service = panel.shortcut_service
    intent = CreationIntent.SELECTION_AREA
    key = "canvas.intent.selection_area"
    changes = []
    panel.mode_changed.connect(changes.append)
    draft = service.bindings()
    draft[key] = "B"
    assert service.apply(draft)[0]
    intent_index = panel.creation_intent_combo.findData(intent.value)
    assert intent_index >= 0
    assert panel.creation_intent_combo.itemData(intent_index, SHORTCUT_ROLE) == "B"
    assert panel.creation_intent_actions[intent].text().endswith("\tB")
    assert panel.creation_intent_actions[intent].shortcut().isEmpty()
    qtbot.keyClick(view, Qt.Key.Key_2, Qt.KeyboardModifier.AltModifier)
    assert not changes
    qtbot.keyClick(view, Qt.Key.Key_B)
    assert len(changes) == 1
    assert canvas.mode.value == "create_selection_area"
    palette = panel.create_canvas_tool_palette(parent=view)
    qtbot.addWidget(palette)
    palette.popup(view.mapToGlobal(view.rect().center()))
    qtbot.keyClick(palette, Qt.Key.Key_6, Qt.KeyboardModifier.AltModifier)
    assert panel.current_creation_spec().intent == CreationIntent.FEATURE_REGION
    # Shared QAction text updates while the popup already exists.
    draft[key] = ""
    assert service.apply(draft)[0]
    assert "\t" not in panel.creation_intent_actions[intent].text()
    qtbot.keyClick(palette, Qt.Key.Key_B)
    assert panel.current_creation_spec().intent == CreationIntent.FEATURE_REGION
    assert service.apply(service.defaults)[0]
    assert panel.creation_intent_combo.itemData(intent_index, SHORTCUT_ROLE) == "Alt+2"
    qtbot.keyClick(palette.intent_button, Qt.Key.Key_2, Qt.KeyboardModifier.AltModifier)
    assert panel.current_creation_spec().intent == intent
    palette.close()

    draft = service.bindings()
    draft["canvas.palette.open"] = "Ctrl+Alt+F12"
    draft["canvas.tool.previous"] = "Ctrl+Shift+F12"
    assert service.apply(draft)[0]
    help_text = panel.modes_group.accessibleDescription()
    assert "Ctrl+Alt+F12" in help_text
    assert "Ctrl+Shift+F12" in help_text


def test_dropdown_handles_custom_key_and_keeps_enum_data(keys_scene, qtbot):
    _canvas, _view, panel, _ = keys_scene
    panel.show()
    panel.activateWindow()
    combo = panel.creation_intent_combo
    combo.showPopup()
    qtbot.keyClick(combo.view(), Qt.Key.Key_4, Qt.KeyboardModifier.AltModifier)
    assert panel.current_creation_spec().intent == CreationIntent.ROI_DATASET_AREA
    assert combo.currentData() == "roi_dataset_area"
    combo.hidePopup()


@pytest.mark.parametrize("widget_type", (QLineEdit, QPlainTextEdit, QSpinBox))
def test_text_focus_does_not_switch_tools(keys_scene, qtbot, widget_type):
    canvas, view, panel, _ = keys_scene
    editor = widget_type(view)
    editor.show()
    editor.setFocus()
    qtbot.waitUntil(editor.hasFocus)
    before = panel.current_tool_preset()
    qtbot.keyClick(editor, Qt.Key.Key_2, Qt.KeyboardModifier.AltModifier)
    qtbot.keyClick(editor, Qt.Key.Key_C)
    assert panel.current_tool_preset() == before


def test_intent_and_shape_shortcuts_cannot_discard_polygon(keys_scene, qtbot):
    canvas, view, panel, _ = keys_scene
    panel.activate_mode("create_polygon")
    for point in (QPointF(150, 150), QPointF(220, 150)):
        qtbot.mouseClick(
            view,
            Qt.MouseButton.LeftButton,
            pos=view.map_canvas_to_widget(point).toPoint(),
        )
    draft = canvas.element_controller.region_draft
    assert draft is not None
    before = panel.tool_preferences.to_payload()
    qtbot.keyClick(view, Qt.Key.Key_2, Qt.KeyboardModifier.AltModifier)
    qtbot.keyClick(view, Qt.Key.Key_C)
    assert canvas.element_controller.region_draft is draft
    assert panel.tool_preferences.to_payload() == before
    canvas.cancel_region_draft()


def test_cleared_shape_has_no_hidden_qaction_alias(keys_scene, qtbot):
    canvas, view, panel, _ = keys_scene
    draft = panel.shortcut_service.bindings()
    draft["canvas.shape.rect"] = "B"
    assert panel.shortcut_service.apply(draft)[0]
    qtbot.keyClick(view, Qt.Key.Key_C)
    assert canvas.mode.value == "select"
    qtbot.keyClick(view, Qt.Key.Key_B)
    assert canvas.mode.value == "create"
    assert all(action.shortcut().isEmpty() for action in panel.mode_actions.values())
    assert all(action.shortcut().isEmpty() for action in panel.shape_actions.values())


def test_tool_shortcuts_share_dispatch_and_presentation(keys_scene, qtbot):
    canvas, view, panel, _manager = keys_scene
    keys = {"move": "M", "resize": "R", "relation": "H", "select": "S"}
    for mode, key in keys.items():
        assert command_sequence(panel, f"canvas.tool.{mode}") == key
        assert command_display(panel, f"canvas.tool.{mode}") == key
        assert f"({key})" in panel.mode_actions[mode].text()
    # The default tool and the hand have no key of their own, and no command
    # exists outside the shared catalog.
    assert command_sequence(panel, "canvas.tool.universal") is None
    assert command_sequence(panel, "canvas.tool.navigate") is None
    assert command_sequence(panel, "canvas.tool.creation") is None

    for mode, key in keys.items():
        qtbot.keyClick(view, getattr(Qt.Key, f"Key_{key}"))
        assert panel.current_tool_preset().mode == mode
        assert canvas.mode.value == mode
    assert matching_command(panel, _key_event(Qt.Key.Key_E)) == "canvas.shape.ellipse"


def test_tool_shortcuts_work_under_the_russian_layout(keys_scene, qtbot, monkeypatch):
    """S arrives as Ы with the S virtual key; the tool still switches, as a QShortcut would."""
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QApplication

    from ui_common import keyboard_keys

    monkeypatch.setattr(keyboard_keys, "_platform", lambda: "windows")
    canvas, view, panel, _manager = keys_scene
    russian = {"move": (0x42C, 0x4D), "resize": (0x41A, 0x52), "relation": (0x420, 0x48), "select": (0x42B, 0x53)}
    for mode, (key, virtual_key) in russian.items():
        for kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            QApplication.sendEvent(view, QKeyEvent(kind, key, Qt.KeyboardModifier.NoModifier, 0, virtual_key, 0,
                                                   chr(key).lower()))
        assert canvas.mode.value == mode
    palette = QKeyEvent(QEvent.Type.KeyPress, 0x419, Qt.KeyboardModifier.NoModifier, 0, 0x51, 0, "й")
    assert panel.shortcut_service.matches("canvas.palette.open", palette)


def test_dictation_key_belongs_to_the_focused_canvas(keys_scene, qtbot, monkeypatch):
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QApplication

    from ui_common import keyboard_keys

    monkeypatch.setattr(keyboard_keys, "_platform", lambda: "windows")
    canvas, view, panel, _manager = keys_scene
    requests = []
    panel.agent_voice_task_requested.connect(lambda: requests.append(True))

    def press(key, virtual_key, text, *, modifiers=Qt.KeyboardModifier.NoModifier, repeat=False):
        QApplication.sendEvent(QApplication.focusWidget(), QKeyEvent(
            QEvent.Type.KeyPress, key, modifiers, 0, virtual_key, 0, text, repeat))
        return len(requests)

    assert press(Qt.Key.Key_A, 0x41, "a") == 1
    assert press(0x424, 0x41, "ф") == 2  # The same physical key under the Russian layout.
    assert press(Qt.Key.Key_A, 0x41, "a", repeat=True) == 2
    assert press(Qt.Key.Key_A, 0x41, "", modifiers=Qt.KeyboardModifier.ControlModifier) == 2
    assert press(Qt.Key.Key_A, 0x41, "A", modifiers=Qt.KeyboardModifier.ShiftModifier) == 2
    assert press(Qt.Key.Key_V, 0x56, "v") == 2
    panel.agent_voice_task_btn.setEnabled(False)
    assert press(Qt.Key.Key_A, 0x41, "a") == 2
    panel.agent_voice_task_btn.setEnabled(True)

    rename = QLineEdit(view)
    rename.show()
    rename.setFocus()
    qtbot.waitUntil(rename.hasFocus)
    assert press(Qt.Key.Key_A, 0x41, "a") == 2
    assert rename.text() == "a"

    service = panel.shortcut_service
    assert service.apply({**service.bindings(), "canvas.agent.voice_task": "B"})[0]
    view.setFocus()
    qtbot.waitUntil(view.hasFocus)
    assert press(Qt.Key.Key_A, 0x41, "a") == 2 and press(Qt.Key.Key_B, 0x42, "b") == 3
    assert panel.agent_voice_task_btn.text() == "Диктовать агенту (B)"


def _key_event(key, modifiers=Qt.KeyboardModifier.NoModifier):
    from PySide6.QtGui import QKeyEvent

    return QKeyEvent(
        QKeyEvent.Type.KeyPress,
        key,
        modifiers,
    )


def test_tool_shortcut_user_override_replaces_the_default(keys_scene):
    _canvas, _view, panel, _manager = keys_scene
    draft = panel.shortcut_service.bindings()
    draft["canvas.tool.resize"] = "Ctrl+K"
    assert panel.shortcut_service.apply(draft)[0]
    assert command_sequence(panel, "canvas.tool.resize") == "Ctrl+K"
    assert command_sequence(panel, "canvas.tool.move") == "M"
    assert matching_command(panel, _key_event(Qt.Key.Key_R)) is None
    assert matching_command(
        panel, _key_event(Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier)
    ) == "canvas.tool.resize"


def test_conflicts_include_gestures_and_window_commands(keys_scene):
    _, _, panel, _ = keys_scene
    service = panel.shortcut_service
    for sequence in ("Ctrl+S", "Ctrl+G", "Shift+Delete", "Ctrl+Alt+S", "1"):
        draft = service.bindings()
        draft["canvas.intent.element"] = sequence
        assert not service.apply(draft)[0], sequence


def test_profile_rejects_feature_but_universal_allows_intent_shortcut(keys_scene, qtbot, monkeypatch):
    canvas, view, panel, _ = keys_scene
    monkeypatch.setattr(
        panel, "_descriptor_allowed_by_app_mode", lambda d: d.purpose != "feature"
    )
    before = panel.current_tool_preset()
    qtbot.keyClick(view, Qt.Key.Key_5, Qt.KeyboardModifier.AltModifier)
    assert panel.current_tool_preset() == before
    panel.activate_mode("universal")
    qtbot.keyClick(view, Qt.Key.Key_2, Qt.KeyboardModifier.AltModifier)
    assert panel.current_creation_spec().intent is CreationIntent.SELECTION_AREA
    assert canvas.mode.value == "universal"


@pytest.mark.parametrize(
    "locale,group,placeholder",
    (
        ("ru_RU", "Canvas · Назначение объекта", "Нажмите сочетание"),
        ("en_US", "Canvas · Object purpose", "Press a shortcut"),
        ("zh_CN", "画布 · 对象用途", "按下快捷键"),
    ),
)
def test_compiled_translations_preserve_draft_and_live_picker_keys(
    keys_scene, qtbot, qapp, locale, group, placeholder
):
    from pathlib import Path
    from PySide6.QtCore import QTranslator
    from gui.hotkeys_editor import HotkeysEditor
    from gui.shortcut_catalog import shortcut_rows

    _, _, panel, _ = keys_scene
    editor = HotkeysEditor()
    qtbot.addWidget(editor)
    editor.set_rows(shortcut_rows())
    editor.tree.setCurrentItem(editor._items["canvas.intent.element"])
    editor.key_edit.setKeySequence(QKeySequence("B"))
    translator = QTranslator()
    assert translator.load(
        str(Path(__file__).resolve().parents[1] / "i18n" / f"{locale}_auto.qm")
    )
    qapp.installTranslator(translator)
    try:
        editor.retranslate_ui()
        editor.set_rows(shortcut_rows())
        panel.retranslate_ui()
        assert editor.tree.topLevelItem(0).text(0) == group
        assert editor.key_edit.findChild(QLineEdit).placeholderText() == placeholder
        assert editor.bindings()["canvas.intent.element"] == "B"
        element_index = panel.creation_intent_combo.findData(
            CreationIntent.ELEMENT.value
        )
        assert element_index >= 0
        assert (
            panel.creation_intent_combo.itemData(element_index, SHORTCUT_ROLE)
            == "Alt+1"
        )
        assert (
            panel.creation_intent_actions[CreationIntent.ELEMENT]
            .text()
            .endswith("\tAlt+1")
        )
    finally:
        qapp.removeTranslator(translator)


def test_window_menu_rebinds_existing_action_without_old_f11_fallback(qtbot, tmp_path):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from PySide6.QtWidgets import QMainWindow, QDockWidget
    from screen_selector.selector.ui.shell.menu_builder import MenuBuilder
    from screen_selector.selector.ui.shell.main_window_events import handle_key_press
    from screen_selector.selector.ui.tools.shortcut_catalog import get_shortcut_service

    class Window(QMainWindow):
        def keyPressEvent(self, event):
            if not handle_key_press(self, event):
                super().keyPressEvent(event)

    window = Window()
    qtbot.addWidget(window)
    window.settings_manager = SettingsAdapter(tmp_path / "keys.json")
    window.tools_panel = ToolsPanel(settings_manager=window.settings_manager)
    qtbot.addWidget(window.tools_panel)
    window.is_true_fullscreen = False
    for name in ("tools_dock", "info_dock", "capture_dock"):
        dock = QDockWidget(window)
        setattr(window, name, dock)
        window.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, dock)
    window.action_handler = SimpleNamespace(
        **{
            name: Mock()
            for name in (
                "toggle_magnifier_action",
                "quick_save",
                "open_save_settings",
                "open_project_manager",
                "initiate_new_project",
                "refresh_recent_projects_menu",
            )
        }
    )
    window.toggle_full_screen_mode = Mock()
    window.fit_zoom = Mock()
    window.set_pixel_grid_enabled = Mock()
    window._on_tooltips_toggled = Mock()
    MenuBuilder().build(window)
    # File, Edit, View, and the project commands open the File menu in the
    # order of a project's life; the result and extensions follow after separators.
    # menuAction(), not QAction.menu(): in PySide 6.6 the latter invalidates
    # the wrapper of the menu once the wrapper of the action is released.
    assert window.menuBar().actions() == [menu.menuAction() for menu in (
        window._selector_file_menu, window._selector_edit_menu, window._selector_view_menu)]
    file_actions = window._selector_file_menu.actions()
    groups, group = [], []
    for action in file_actions:
        if action.isSeparator():
            groups.append(group)
            group = []
        else:
            group.append(action)
    assert groups[:4] == [
        [window._selector_new_project_action, window._selector_load_project_action,
         window._selector_recent_projects_menu.menuAction(), window._selector_open_project_file_action],
        [window._selector_save_project_action, window._selector_save_settings_action],
        [window._selector_project_folder_action, window._selector_open_result_action],
        [window._selector_plugins_action],
    ]
    # Next to the global snip key Ctrl+Alt+S a slip must not open the save settings.
    assert window._selector_save_settings_action.shortcut().isEmpty()
    window._selector_new_project_action.trigger()
    assert window.action_handler.initiate_new_project.call_count == 1
    window.show()
    window.activateWindow()
    window.setFocus()
    qtbot.waitUntil(window.hasFocus)
    service = get_shortcut_service(window.settings_manager)
    qtbot.keyClick(window, Qt.Key.Key_F11)
    assert window.toggle_full_screen_mode.call_count == 1
    draft = service.bindings()
    draft["selector.fullscreen.toggle"] = "F12"
    assert service.apply(draft)[0]
    qtbot.keyClick(window, Qt.Key.Key_F11)
    assert window.toggle_full_screen_mode.call_count == 1
    qtbot.keyClick(window, Qt.Key.Key_F12)
    assert window.toggle_full_screen_mode.call_count == 2
    draft["selector.fullscreen.toggle"] = ""
    assert service.apply(draft)[0]
    qtbot.keyClick(window, Qt.Key.Key_F12)
    assert window.toggle_full_screen_mode.call_count == 2
