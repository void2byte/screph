"""Exact tools, stable popup targets and real Canvas input journeys."""

from types import SimpleNamespace
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt, QTranslator
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QLineEdit, QMainWindow, QPushButton, QScrollArea

from screen_selector.selector.application.creation_tools import CreationIntent
from screen_selector.selector.application.tool_preferences import ToolPreset
from screen_selector.selector.domain.features import FeatureKind
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.selection_area import mark_as_selection_area
from screen_selector.selector.ui.canvas.interaction.quick_tools import can_switch_tool
from screen_selector.selector.ui.tools.panel_components.palette import CanvasToolPalette
from screen_selector.selector.ui.canvas.workspace import CanvasPaneWidget
from screen_selector.selector.ui.shell.main_window_events import handle_key_press
from test_selector_tools_panel import ToolsPanel
from test_canvas_context_menu import scene


def test_intents_remember_their_own_valid_shape(qtbot):
    panel = ToolsPanel()
    qtbot.addWidget(panel)
    panel.activate_tool_preset(ToolPreset("create_polygon"))
    panel.select_creation_intent(CreationIntent.FEATURE_REGION)
    panel.select_creation_shape("ellipse")
    panel.select_creation_intent(CreationIntent.ELEMENT)
    assert panel.current_creation_spec().shape == "polygon"
    panel.select_creation_intent(CreationIntent.FEATURE_REGION)
    assert panel.current_creation_spec().shape == "ellipse"
    panel.select_creation_intent(CreationIntent.FEATURE_PIXEL)
    assert panel.current_creation_spec().shape == "point"
    panel.select_creation_intent(CreationIntent.FEATURE_PATTERN)
    assert panel.current_creation_spec().shape == "rect"


def test_previous_preserves_intent_relation_type_and_can_leave_universal(qtbot):
    panel = ToolsPanel()
    qtbot.addWidget(panel)
    element = ToolPreset("create_polygon")
    feature = ToolPreset("create_feature_polygon")
    for preset in (element, feature):
        assert panel.activate_tool_preset(preset)
    for expected in (element, feature, element):
        assert panel.activate_previous_tool()
        assert panel.current_tool_preset() == expected
    relation = ToolPreset("relation", "association")
    assert panel.activate_tool_preset(relation)
    panel.activate_tool_preset(ToolPreset("relation", "hierarchy"))
    assert panel.activate_previous_tool()
    assert panel.current_tool_preset() == relation
    assert panel.relation_type().value == "association"
    panel.activate_mode("universal")
    assert panel.current_tool_preset() == ToolPreset("universal", "association")
    assert panel.activate_previous_tool()
    assert panel.current_tool_preset() == relation
    assert panel.relation_type().value == "association"
    panel.activate_mode("universal")
    assert panel.current_tool_preset() == ToolPreset("universal", "association")
    panel.activate_tool_preset(ToolPreset("universal", "hierarchy"))
    assert panel.current_tool_preset() == ToolPreset("universal", "hierarchy")
    assert panel.activate_previous_tool()
    assert panel.current_tool_preset() == ToolPreset("universal", "association")
    panel.activate_mode("universal")
    assert panel.activate_tool_preset(feature)
    assert panel.current_tool_preset() == feature


def test_universal_can_switch_directly_to_mode_shape_and_intent(qtbot):
    panel = ToolsPanel()
    qtbot.addWidget(panel)
    assert panel.activate_mode("universal")
    assert panel.mode_actions["select"].isEnabled()
    assert panel.shape_actions["polygon"].isEnabled()
    assert panel.creation_intent_combo.isEnabled()
    panel.mode_actions["select"].trigger()
    assert panel.current_tool_preset() == ToolPreset("select")
    assert panel.activate_mode("universal")
    panel.shape_actions["polygon"].trigger()
    assert panel.current_tool_preset() == ToolPreset(
        "universal", panel.relation_type().value
    )
    assert panel.current_creation_spec().shape == "polygon"
    assert panel.activate_mode("universal")
    panel.creation_intent_actions[CreationIntent.SELECTION_AREA].trigger()
    assert panel.current_creation_spec().intent is CreationIntent.SELECTION_AREA
    assert panel.current_tool_preset() == ToolPreset(
        "universal", panel.relation_type().value
    )


def test_only_successful_distinct_activation_updates_preferences(qtbot):
    allowed = [True]
    panel = ToolsPanel(tool_activation_guard=lambda: allowed[0])
    qtbot.addWidget(panel)
    panel.activate_tool_preset(ToolPreset("create_polygon"))
    saved = panel.tool_preferences.to_payload()
    mode_requests = []
    panel.mode_changed.connect(mode_requests.append)
    panel.activate_tool_preset(ToolPreset("create_polygon"))
    assert mode_requests == ["create_polygon"]
    panel.set_current_mode_display("create_polygon")
    assert panel.tool_preferences.to_payload() == saved
    allowed[0] = False
    assert not panel.activate_tool_preset(ToolPreset("create_feature_polygon"))
    assert panel.tool_preferences.to_payload() == saved
    assert panel.current_tool_preset() == ToolPreset("create_polygon")


def test_preferences_survive_reopening_panel_and_unpin(qtbot, tmp_path):
    from screen_selector.local_state_service import SelectorLocalStateService

    path = str(tmp_path / "selector.json")
    state = SelectorLocalStateService(path)
    panel = ToolsPanel(local_state_service=state)
    qtbot.addWidget(panel)
    preset = ToolPreset("create_polygon")
    panel.activate_tool_preset(preset)
    panel.toggle_pinned_tool(preset)
    panel.select_creation_intent(CreationIntent.FEATURE_REGION)
    panel.select_creation_shape("ellipse")
    reopened = ToolsPanel(local_state_service=SelectorLocalStateService(path))
    qtbot.addWidget(reopened)
    assert reopened.tool_preferences.pinned == [preset]
    # An independent layout/display writer must survive the next preference save.
    SelectorLocalStateService(path).save_canvas_object_display_mode("current_image")
    reopened.select_creation_intent(CreationIntent.ELEMENT)
    assert reopened.current_tool_preset() == preset
    assert reopened.toggle_pinned_tool(preset)
    restored = ToolsPanel(local_state_service=SelectorLocalStateService(path))
    qtbot.addWidget(restored)
    assert restored.tool_preferences.pinned == []
    assert (
        SelectorLocalStateService(path).load_canvas_object_display_mode().value
        == "current_image"
    )


def test_popup_retranslates_without_changing_slots_or_clipping_controls(qtbot):
    panel = ToolsPanel()
    qtbot.addWidget(panel)
    presets = [
        ToolPreset(mode)
        for mode in (
            "create_polygon",
            "create_feature_polygon",
            "create_dataset_area_polygon",
            "create_roi_dataset_area_magnetic_lasso",
            "pick_pixel",
            "select",
        )
    ]
    for preset in presets:
        panel.activate_tool_preset(preset)
        panel.toggle_pinned_tool(preset)
    panel.activate_tool_preset(ToolPreset("create_ellipse"))
    palette = panel.create_canvas_tool_palette()
    qtbot.addWidget(palette)
    palette.popup(QPoint(10, 10))
    app = QApplication.instance()
    for locale, current, pinned in (
        ("en_US", "Current:", "Pinned"),
        ("zh_CN", "当前：", "已固定"),
    ):
        translator = QTranslator()
        assert translator.load(
            str(Path(__file__).resolve().parents[1] / "i18n" / f"{locale}_auto.qm")
        )
        app.installTranslator(translator)
        try:
            panel.retranslate_ui()
            app.processEvents()
            assert palette.current_action.text().startswith(current)
            assert palette.pinned_section.defaultWidget().text().startswith(pinned)
            assert palette.pinned_presets == tuple(presets)
            # QMenu.popup (the real route) sizes embedded controls to their
            # content; QWidget.show alone has a different 2/3-screen default.
            palette.hide()
            palette.popup(QPoint(10, 10))
            app.processEvents()
            assert palette.rect().contains(palette._body.geometry())
            for button in palette.buttons.values():
                assert palette._body.rect().contains(button.geometry())
        finally:
            app.removeTranslator(translator)
            panel.retranslate_ui()
            app.processEvents()
    palette.close()


def test_unavailable_preset_is_disabled_and_does_not_pollute_history(qtbot):
    from test_selector_tools_panel import (
        _SettingsManager,
        SELECTOR_APP_MODE_KEY,
        SelectorMode,
    )

    # Industrial excludes features; a persisted pin cannot bypass that profile.
    panel = ToolsPanel(
        settings_manager=_SettingsManager(
            {SELECTOR_APP_MODE_KEY: SelectorMode.INDUSTRIAL.value}
        )
    )
    qtbot.addWidget(panel)
    from screen_selector.selector.application.creation_tools import creation_spec

    preset = ToolPreset(creation_spec(CreationIntent.FEATURE_PIXEL).mode.value)
    panel.toggle_pinned_tool(preset)
    before = panel.tool_preferences.to_payload()
    assert not panel.activate_tool_preset(preset)
    assert panel.tool_preferences.to_payload() == before
    palette = panel.create_canvas_tool_palette()
    qtbot.addWidget(palette)
    assert not next(a for a, p, _ in palette.preset_actions if p == preset).isEnabled()


def test_palette_history_is_exact_and_order_is_frozen_while_open(qtbot):
    panel = ToolsPanel()
    qtbot.addWidget(panel)
    element = ToolPreset("create_polygon")
    feature = ToolPreset("create_feature_polygon")
    panel.activate_tool_preset(element)
    panel.toggle_pinned_tool(element)
    panel.activate_tool_preset(feature)
    palette = panel.create_canvas_tool_palette()
    qtbot.addWidget(palette)
    before = palette.recent_presets
    panel.activate_tool_preset(ToolPreset("create_dataset_area_polygon"))
    assert palette.recent_presets == before
    action = next(
        a for a, p, slot in palette.preset_actions if p == element and slot == 1
    )
    assert "Элемент → Полигон" in action.text()
    assert "Элемент" in action.toolTip()
    action.trigger()
    assert panel.current_tool_preset() == element


@pytest.fixture
def quick_scene(scene, qtbot):
    canvas, view, frame, feature, history = scene
    panel = ToolsPanel(tool_activation_guard=canvas.can_switch_tool)
    qtbot.addWidget(panel)
    canvas.main_window_logic.tools_panel = panel
    panel.mode_changed.connect(canvas.set_mode)
    canvas.mode_changed.connect(panel.set_current_mode_display)
    panel.creation_spec_changed.connect(canvas.set_universal_creation_spec)
    panel.set_current_mode_display(canvas.mode.value)
    canvas.set_universal_creation_spec(panel.current_creation_spec())
    view.activateWindow()
    view.setFocus()
    qtbot.waitUntil(view.hasFocus)
    return canvas, view, panel, frame, feature, history


def _palette(view):
    menus = getattr(view, "_active_context_menus", [])
    return next(menu for menu in menus if isinstance(menu, CanvasToolPalette))


@pytest.mark.parametrize("use_mouse", (False, True))
def test_palette_opens_over_object_without_selection_or_undo(
    quick_scene, qtbot, use_mouse
):
    canvas, view, panel, frame, feature, history = quick_scene
    before = (
        canvas.selection_subject,
        tuple(canvas.selection_set),
        history.stack.count(),
    )
    if use_mouse:
        point = view.map_canvas_to_widget(QPointF(30, 30)).toPoint()
        qtbot.mouseClick(
            view,
            Qt.MouseButton.RightButton,
            Qt.KeyboardModifier.ShiftModifier,
            pos=point,
        )
    else:
        qtbot.keyClick(view, Qt.Key.Key_Q)
    palette = _palette(view)
    assert palette.isVisible()
    assert QApplication.activePopupWidget() is palette
    assert palette.hasFocus()
    assert (
        canvas.selection_subject,
        tuple(canvas.selection_set),
        history.stack.count(),
    ) == before
    qtbot.keyClick(palette, Qt.Key.Key_Escape)
    qtbot.waitUntil(view.hasFocus)
    assert (
        canvas.selection_subject,
        tuple(canvas.selection_set),
        history.stack.count(),
    ) == before


def test_q_then_slot_and_shift_q_restore_exact_tools(quick_scene, qtbot):
    canvas, view, panel, *_ = quick_scene
    element = ToolPreset("create_polygon")
    feature = ToolPreset("create_feature_polygon")
    panel.activate_tool_preset(element)
    panel.toggle_pinned_tool(element)
    panel.activate_tool_preset(feature)
    qtbot.keyClick(view, Qt.Key.Key_Q)
    palette = _palette(view)
    qtbot.keyClick(palette, Qt.Key.Key_1)
    assert panel.current_tool_preset() == element
    assert canvas.mode.value == element.mode
    view.setFocus()
    qtbot.keyClick(view, Qt.Key.Key_Q, Qt.KeyboardModifier.ShiftModifier)
    assert panel.current_tool_preset() == feature
    assert canvas.mode.value == feature.mode


@pytest.mark.parametrize("edit_mode", ("select", "universal", "move", "resize", "relation"))
def test_pixel_gesture_and_edit_tools_are_exclusive(quick_scene, qtbot, edit_mode):
    canvas, view, panel, frame, _feature, history = quick_scene
    mark_as_selection_area(frame)
    image = QImage(300, 300, QImage.Format.Format_RGBA8888)
    image.fill(Qt.GlobalColor.white)
    canvas.set_image_source(CanvasImageSource.from_qimage(image, source_ref="test-pixel"))
    point = view.map_canvas_to_widget(QPointF(30, 30)).toPoint()
    initial_count = len(canvas.features_cache)
    initial_history = history.stack.count()

    assert panel.activate_mode("universal")
    assert panel.select_creation_intent(CreationIntent.FEATURE_PIXEL)
    assert canvas.mode.value == "pick_pixel"
    assert panel.creation_intent_actions[CreationIntent.FEATURE_PIXEL].isChecked()
    assert not panel.mode_actions["universal"].isChecked()
    qtbot.mouseClick(view, Qt.MouseButton.LeftButton, pos=point)
    assert len(canvas.features_cache) == initial_count + 1
    assert history.stack.count() == initial_history + 1
    assert sum(
        feature.kind is FeatureKind.PIXEL
        for feature in canvas.features_cache.values()
    ) == 1

    palette = panel.create_canvas_tool_palette()
    qtbot.addWidget(palette)
    palette.buttons[edit_mode].click()
    assert canvas.mode.value == edit_mode
    assert panel.mode_actions[edit_mode].isChecked()
    assert panel.creation_intent_actions[CreationIntent.FEATURE_PIXEL].isChecked() == (
        edit_mode == "universal"
    )
    qtbot.mouseClick(view, Qt.MouseButton.LeftButton, pos=point)
    assert len(canvas.features_cache) == initial_count + 1
    if edit_mode in {"select", "universal"}:
        frame_point = view.map_canvas_to_widget(QPointF(15, 25)).toPoint()
        qtbot.mouseClick(view, Qt.MouseButton.LeftButton, pos=frame_point)
        assert canvas.selection_subject.id == frame.id
        assert len(canvas.features_cache) == initial_count + 1

    assert panel.select_creation_intent(CreationIntent.FEATURE_PIXEL)
    assert canvas.mode.value == "pick_pixel"
    assert not panel.mode_actions[edit_mode].isChecked()
    assert panel.creation_intent_actions[CreationIntent.FEATURE_PIXEL].isChecked()
    qtbot.mouseClick(view, Qt.MouseButton.LeftButton, pos=point)
    assert len(canvas.features_cache) == initial_count + 2


def test_palette_mouse_activates_pixel_tool_from_universal(
    quick_scene, qtbot
):
    canvas, view, panel, *_ = quick_scene
    assert panel.select_creation_intent(CreationIntent.FEATURE_PIXEL)
    qtbot.keyClick(view, Qt.Key.Key_Q)
    palette = _palette(view)
    qtbot.mouseClick(
        palette.buttons["universal"],
        Qt.MouseButton.LeftButton,
        pos=QPoint(17, 12),
    )
    assert canvas.mode.value == "universal"
    assert panel.mode_actions["universal"].isChecked()
    assert panel.creation_intent_actions[CreationIntent.FEATURE_PIXEL].isChecked()

    view.setFocus()
    qtbot.keyClick(view, Qt.Key.Key_Q)
    palette = _palette(view)
    from test_selector_palette_input import _use_intent_menu

    action = panel.creation_intent_actions[CreationIntent.FEATURE_PIXEL]
    _use_intent_menu(
        qtbot, palette,
        lambda menu: qtbot.mouseClick(
            menu, Qt.MouseButton.LeftButton,
            pos=menu.actionGeometry(action).center(),
        ),
    )
    assert canvas.mode.value == "pick_pixel"
    assert not panel.mode_actions["universal"].isChecked()
    assert panel.creation_intent_actions[CreationIntent.FEATURE_PIXEL].isChecked()


def test_pixel_click_samples_the_containing_source_pixel_at_zoom(quick_scene, qtbot):
    canvas, view, panel, *_ = quick_scene
    image = QImage(8, 8, QImage.Format.Format_RGBA8888)
    image.fill(Qt.GlobalColor.white)
    image.setPixelColor(2, 3, QColor(17, 91, 203, 127))
    image.setPixelColor(7, 7, QColor(5, 120, 45))
    canvas.set_image_source(CanvasImageSource.from_qimage(image, source_ref="pixel-cells"))
    view.set_scale_factor(4.0)
    assert panel.activate_mode("select")
    assert panel.select_creation_intent(CreationIntent.FEATURE_PIXEL)

    for position, expected_point, expected_rgb in (
        (QPointF(2.75, 3.75), (2, 3), [17, 91, 203]),
        (QPointF(7.75, 7.75), (7, 7), [5, 120, 45]),
    ):
        qtbot.mouseClick(view, Qt.MouseButton.LeftButton, pos=view.map_canvas_to_widget(position).toPoint())
        feature = canvas.features_cache[canvas.selected_feature_id]
        assert feature.kind is FeatureKind.PIXEL
        assert feature.point.as_tuple() == expected_point
        assert feature.color["rgb"] == expected_rgb


def test_q_opens_palette_when_canvas_scroll_area_has_focus(quick_scene, qtbot):
    canvas, view, panel, *_ = quick_scene
    scroll = QScrollArea()
    scroll.setWidget(view)
    pane = CanvasPaneWidget(
        pane_id="primary",
        canvas_view=view,
        scroll_area=scroll,
    )

    class _Window(QMainWindow):
        def keyPressEvent(self, event):
            if not handle_key_press(self, event):
                super().keyPressEvent(event)

    window = _Window()
    window.canvas_controller = canvas
    window.tools_panel = panel
    window.settings_manager = panel.settings_manager
    window.active_scroll_area = scroll
    canvas.main_window_logic = window
    qtbot.addWidget(window)
    window.setCentralWidget(pane)
    window.show()
    qtbot.waitExposed(window)
    scroll.setFocus()
    qtbot.waitUntil(scroll.hasFocus)

    qtbot.keyClick(scroll, Qt.Key.Key_Q)

    palette = _palette(view)
    assert palette.isVisible()
    palette.close()

    previous = ToolPreset("create_polygon")
    current = ToolPreset("create_feature_polygon")
    panel.activate_tool_preset(previous)
    panel.activate_tool_preset(current)
    scroll.setFocus()
    qtbot.keyClick(scroll, Qt.Key.Key_Q, Qt.KeyboardModifier.ShiftModifier)
    assert panel.current_tool_preset() == previous


def test_q_is_ordinary_text_in_editor(quick_scene, qtbot):
    canvas, view, panel, *_ = quick_scene
    editor = QLineEdit(view)
    qtbot.addWidget(editor)
    editor.show()
    editor.setFocus()
    qtbot.keyClicks(editor, "qQ")
    assert editor.text() == "qQ"
    assert not getattr(view, "_active_context_menus", [])


def test_object_menu_opens_quick_picker_after_closing_itself(quick_scene, qtbot):
    canvas, view, panel, frame, *_ = quick_scene
    point = view.map_canvas_to_widget(QPointF(30, 30)).toPoint()
    qtbot.mouseClick(view, Qt.MouseButton.RightButton, pos=point)
    menu = view._active_context_menus[0]
    action = next(
        a for a in menu.actions() if a.objectName() == "canvasQuickToolPalette"
    )
    selection = canvas.selection_subject
    qtbot.mouseClick(
        menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center()
    )
    qtbot.waitUntil(
        lambda: any(
            isinstance(m, CanvasToolPalette) for m in view._active_context_menus
        )
    )
    assert _palette(view).isVisible()
    assert canvas.selection_subject == selection
    assert len(view._active_context_menus) == 1


def test_quick_palette_does_not_cancel_unfinished_polygon(quick_scene, qtbot):
    canvas, view, panel, *_ = quick_scene
    panel.activate_tool_preset(ToolPreset("create_polygon"))
    for point in (QPointF(150, 150), QPointF(220, 150)):
        qtbot.mouseClick(
            view,
            Qt.MouseButton.LeftButton,
            pos=view.map_canvas_to_widget(point).toPoint(),
        )
    draft = canvas.element_controller.region_draft
    assert draft is not None
    before = panel.tool_preferences.to_payload()
    qtbot.keyClick(view, Qt.Key.Key_Q)
    assert not getattr(view, "_active_context_menus", [])
    assert canvas.element_controller.region_draft is draft
    assert not panel.activate_previous_tool()
    assert panel.tool_preferences.to_payload() == before
    assert "Завершите" in canvas.main_window_logic.status_messages[-1]
    canvas.cancel_region_draft()


@pytest.mark.parametrize(
    "field",
    ("_selection_translation", "_universal_resize_target", "_object_marquee_session"),
)
def test_tool_switch_guard_covers_other_active_gestures(
    quick_scene, monkeypatch, field
):
    canvas, *_ = quick_scene
    with monkeypatch.context() as patch:
        patch.setattr(canvas, field, object())
        assert not can_switch_tool(canvas)


def test_tool_switch_guard_honors_document_tool_lease(quick_scene):
    canvas, *_ = quick_scene
    canvas.begin_document_gesture(None)
    assert not can_switch_tool(canvas)
    canvas.end_document_gesture()
    assert can_switch_tool(canvas)


def test_tool_switch_guard_allows_settings_while_mouse_is_pressed_outside_canvas(
    quick_scene, qtbot
):
    canvas, *_ = quick_scene
    button = QPushButton("Canvas settings")
    qtbot.addWidget(button)
    button.show()
    qtbot.mousePress(button, Qt.MouseButton.LeftButton)
    try:
        assert QApplication.mouseButtons() & Qt.MouseButton.LeftButton
        assert can_switch_tool(canvas)
        canvas.begin_document_gesture(None)
        try:
            assert not can_switch_tool(canvas)
        finally:
            canvas.end_document_gesture()
    finally:
        qtbot.mouseRelease(button, Qt.MouseButton.LeftButton)


def test_tool_switch_guard_honors_persistent_workspace_lease(quick_scene, monkeypatch):
    canvas, *_ = quick_scene
    with monkeypatch.context() as patch:
        patch.setattr(
            canvas,
            "interaction_session",
            SimpleNamespace(gesture_lease=SimpleNamespace(persistent=True)),
        )
        assert not can_switch_tool(canvas, pointer_menu=True)
