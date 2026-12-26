import os
from datetime import datetime
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt, QTranslator
from PySide6.QtGui import QEnterEvent, QHelpEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication, QLabel, QScrollArea, QToolButton, QToolTip

from screen_selector.selector.application.project_state import ProjectState
from screen_selector.selector.application.selector_mode import (
    SelectorCapability,
    SelectorMode,
)
from screen_selector.selector.application.selector_mode_settings import (
    SELECTOR_APP_MODE_KEY,
)
from screen_selector.selector.application.mode_status_hints import mode_status_message
from screen_selector.selector.application.mode_feature_profiles import (
    feature_profile_for_app_mode,
)
from screen_selector.selector.application.creation_tools import (
    CREATION_MODE_BY_SPEC,
    CreationIntent,
    creation_spec_for_mode,
)
from screen_selector.selector.domain.models import EdgeType
from screen_selector.selector.ui.tools.panel import ToolsPanel as _ToolsPanel
from screen_selector.selector.ui.tools.panel_components.catalog import (
    TOOL_MODE_CATALOG,
    find_tool_mode,
    matching_tool_modes,
    tool_modes_by_feature_kind,
    tool_modes_by_panel_group,
    tool_modes_by_purpose,
    tool_modes_by_shape,
)


_APP = QApplication.instance() or QApplication([])


class _SettingsManager:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value

    def set_setting(self, key, value):
        self.values[str(key)] = value


class ToolsPanel(_ToolsPanel):
    def __init__(self, *args, settings_manager=None, **kwargs):
        super().__init__(
            *args,
            settings_manager=settings_manager or _SettingsManager(
                {SELECTOR_APP_MODE_KEY: SelectorMode.GENERAL.value}
            ),
            **kwargs,
        )


def _activate_creation_intent(panel: ToolsPanel, intent: object) -> None:
    value = intent.value if isinstance(intent, CreationIntent) else str(intent)
    index = panel.creation_intent_combo.findData(value)
    assert index >= 0
    panel.creation_intent_combo.setCurrentIndex(index)
    panel.creation_intent_combo.activated.emit(index)


def test_clear_project_button_emits_confirmation_request(qtbot):
    panel = ToolsPanel()
    qtbot.addWidget(panel)
    with qtbot.waitSignal(panel.clear_project_requested, timeout=1000):
        qtbot.mouseClick(panel.clear_project_btn, Qt.MouseButton.LeftButton)
    assert panel.clear_project_btn.objectName() == "clearCurrentProjectButton"
    assert panel.clear_project_btn.accessibleName()


def test_tools_panel_uses_compact_shared_action_buttons():
    panel = ToolsPanel()
    outer_margins = panel.layout.contentsMargins()
    group_margins = panel.modes_layout.contentsMargins()
    available_button_width = (
        panel.width()
        - outer_margins.left()
        - outer_margins.right()
        - group_margins.left()
        - group_margins.right()
    )

    assert panel.width() == panel.BTN_WIDTH_L + panel.PANEL_WIDTH_EXTRA
    assert available_button_width >= panel.BTN_WIDTH_L
    assert panel.mode_buttons["select"].height() == panel.BTN_HEIGHT
    assert panel.mode_buttons["select"].width() == panel.BTN_WIDTH_S
    assert panel.mode_buttons["select"].defaultAction() is panel.mode_actions["select"]
    assert panel.mode_buttons["create"].defaultAction() is panel.shape_actions["rect"]
    assert "text-align:center" in panel.zoom_plus_btn.styleSheet()
    assert panel.save_profile_summary_btn.height() == panel.SAVE_PROFILE_SUMMARY_HEIGHT


def test_every_edit_tool_stays_beside_the_universal_one():
    panel = ToolsPanel()
    panel.set_mode("universal")
    width = panel.width()
    edit_tools = ("universal", "select", "move", "resize", "relation", "navigate")

    assert not panel.tool_preferences.expanded
    assert panel.edit_tool_order == edit_tools
    cells = []
    for mode in edit_tools:
        button = panel.mode_buttons[mode]
        assert not button.isHidden(), mode
        row, column, _rows, _columns = panel.edit_tools_grid.getItemPosition(
            panel.edit_tools_grid.indexOf(button)
        )
        cells.append((row, column))
    assert cells == sorted(set(cells))  # Reading order, one cell per tool.

    panel.advanced_toggle.click()
    assert panel.tool_preferences.expanded
    assert panel._current_mode_name == "universal"
    assert panel.width() == width
    assert all(not section.isHidden() for section in panel.advanced_sections)

    panel.advanced_toggle.click()
    assert not panel.tool_preferences.expanded
    assert panel._current_mode_name == "universal"
    assert panel.width() == width
    assert all(section.isHidden() for section in panel.advanced_sections)
    assert all(not panel.mode_buttons[mode].isHidden() for mode in edit_tools)


def test_universal_relation_type_option_keeps_current_tool():
    from screen_selector.selector.ui.tools.panel_components.tool_options import populate_menu

    panel = ToolsPanel()
    panel.set_mode("select")
    emitted = []
    panel.mode_changed.connect(emitted.append)
    menu = panel.universal_tool_menu(panel)
    populate_menu(panel, menu)
    relation_menu = next(
        action.menu() for action in menu.actions()
        if action.menu() is not None and action.menu().objectName() == "UniversalRelationTypeMenu"
    )
    association = next(
        action for action in relation_menu.actions()
        if action.data() == EdgeType.ASSOCIATION.value
    )
    association.trigger()

    assert panel.relation_type() == EdgeType.ASSOCIATION
    assert panel._current_mode_name == "select"
    assert emitted == []


def test_universal_clears_previous_edit_action_check():
    panel = ToolsPanel()
    panel.set_mode("select")
    assert panel.mode_actions["select"].isChecked()

    panel.activate_mode("universal")

    assert panel.mode_actions["universal"].isChecked()
    assert not panel.mode_actions["select"].isChecked()


def test_markup_group_owns_shortcut_help_without_duplicate_controls():
    panel = ToolsPanel()
    help_text = panel.modes_group.accessibleDescription()

    assert panel.findChild(QToolButton, "ToolsPanelCreationIntentHelp") is None
    assert panel.findChild(QLabel, "ToolsPanelQuickToolsHint") is None
    assert "{palette}" not in help_text
    assert "Q" in help_text
    assert "Shift+Q" in help_text
    assert "Shift+правая кнопка мыши" in help_text
    assert "1–6" in help_text
    assert "Горячие клавиши" in help_text
    assert "Открыть палитру" in panel.modes_group.toolTip()
    assert "Что будет создано" in panel.creation_intent_combo.toolTip()
    assert "полностью попавшие внутрь" in panel.mode_buttons["select"].toolTip()
    assert panel.creation_intent_combo.toolTip() != panel.modes_group.toolTip()


@pytest.mark.parametrize(
    ("locale", "expected"),
    (("en_US", "open the palette"), ("zh_CN", "打开工具面板")),
)
def test_markup_group_help_retranslates_with_catalog(locale, expected):
    panel = ToolsPanel()
    translator = QTranslator()
    catalog = Path(__file__).resolve().parents[1] / "i18n" / f"{locale}_auto.qm"
    assert translator.load(str(catalog))
    assert _APP.installTranslator(translator)
    try:
        panel.retranslate_ui()
        help_text = panel.modes_group.accessibleDescription()
        assert expected in help_text
        assert "{palette}" not in help_text
        assert "{previous}" not in help_text
    finally:
        _APP.removeTranslator(translator)
        panel.retranslate_ui()


def test_select_tool_has_single_containment_behavior_without_mode_menu():
    settings = _SettingsManager(
        {SELECTOR_APP_MODE_KEY: SelectorMode.GENERAL.value}
    )
    panel = ToolsPanel(settings_manager=settings)
    palette = panel.create_canvas_tool_palette()
    modes = []
    panel.mode_changed.connect(modes.append)

    select_button = panel.mode_buttons["select"]
    assert select_button.menu() is None
    assert palette.buttons["select"].menu() is None
    assert "полностью попавшие внутрь" in select_button.toolTip()

    select_button.click()

    assert modes[-1] == "select"


def test_relation_button_activates_tool_and_selects_type_from_its_menu():
    panel = ToolsPanel()
    palette = panel.create_canvas_tool_palette()
    button = panel.mode_buttons["relation"]
    modes = []
    relation_types = []
    panel.mode_changed.connect(modes.append)
    panel.relation_type_changed.connect(relation_types.append)

    assert button.popupMode() == QToolButton.ToolButtonPopupMode.MenuButtonPopup
    assert (
        palette.buttons["relation"].popupMode()
        == QToolButton.ToolButtonPopupMode.MenuButtonPopup
    )
    assert [action.text() for action in button.menu().actions()] == [
        "Ассоциация",
        "Иерархия",
    ]
    assert panel.relation_type().value == "hierarchy"

    button.click()

    assert modes[-1] == "relation"

    panel.relation_type_actions[EdgeType.ASSOCIATION].trigger()

    assert panel.relation_type().value == "association"
    assert relation_types == ["association"]
    assert modes[-1] == "relation"


def test_tools_panel_names_markup_tools_and_builds_synced_icon_palette():
    panel = ToolsPanel()
    panel.set_current_mode_display("create")
    palette = panel.create_canvas_tool_palette()

    assert panel.modes_heading.text() == "Инструменты"
    assert palette.intent_button.text() == "Создать: Элемент"
    assert palette.intent_button.accessibleName() == (
        "Создать: Элемент"
    )
    assert panel.canvas_tool_palette_modes() == (
        "universal",
        "select",
        "move",
        "resize",
        "relation",
        "navigate",
        "create",
        "create_ellipse",
        "create_polygon",
        "create_lasso",
    )
    assert set(palette.buttons) == set(panel.canvas_tool_palette_modes())
    assert palette.buttons["create"].isChecked()
    assert palette.buttons["select"].defaultAction() is panel.mode_actions["select"]
    assert palette.buttons["create"].defaultAction() is panel.shape_actions["rect"]
    assert list(palette.intent_menu.actions()) == [
        panel.creation_intent_actions[item]
        for item in CreationIntent
    ]
    for mode, button in palette.buttons.items():
        assert not button.icon().isNull(), mode
        assert panel.mode_text(mode) in button.toolTip()
        assert panel.mode_summary(mode) in button.toolTip()
        assert button.accessibleName() == button.defaultAction().text()
        assert button.testAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips)

    assert palette.testAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips)
    checked_style = palette.styleSheet().split("QToolButton:checked", 1)[1]
    assert "background: palette(alternate-base)" in checked_style
    assert "background: palette(highlight)" not in checked_style

    emitted = []
    panel.mode_changed.connect(emitted.append)
    palette.buttons["move"].click()

    assert emitted[-1] == "move"
    assert panel._current_mode_name == "move"


def test_palette_offers_the_full_tool_set_whatever_the_panel_shows():
    from screen_selector.selector.application.tool_preferences import ToolPreset

    panel = ToolsPanel()
    panel.set_mode("universal")
    universal = ToolPreset("universal", "association")
    move = ToolPreset("move")
    panel.tool_preferences.pinned = [universal, move]
    before = panel.tool_preferences.to_payload()

    palette = panel.create_canvas_tool_palette()

    assert not panel.tool_preferences.expanded
    assert panel.tool_preferences.to_payload() == before
    assert tuple(palette.buttons) == panel.canvas_tool_palette_modes()
    assert all(not button.isHidden() for button in palette.buttons.values())
    assert all(not host.isHidden() for host, _modes in palette._mode_rows)
    assert all(action.isVisible() for action, _preset, _slot in palette.preset_actions)
    # The palette has no switch that would hide a part of the set again.
    assert not hasattr(palette, "expanded_action")

    panel.set_current_mode_display("resize")
    assert panel.active_tool_label.text() == "Текущий инструмент\nКонтур / размер (R)"
    assert palette.buttons["resize"].isChecked()
    assert all(not button.isHidden() for button in palette.buttons.values())


def test_tools_panel_shape_icon_animates_after_translation_refresh(qtbot):
    panel = ToolsPanel()
    qtbot.addWidget(panel)
    panel.show()
    qtbot.waitExposed(panel)
    button = panel.mode_buttons["create_polygon"]
    base_key = button.icon().cacheKey()

    center = QPointF(button.rect().center())
    QApplication.sendEvent(button, QEnterEvent(center, center, center))

    qtbot.waitUntil(lambda: button.icon().cacheKey() != base_key, timeout=800)
    assert button.iconSize().width() == 16
    QApplication.sendEvent(button, QEvent(QEvent.Type.Leave))


def test_canvas_tool_palette_tracks_external_mode_and_creation_intent():
    panel = ToolsPanel()
    palette = panel.create_canvas_tool_palette()

    panel.set_current_mode_display("resize")

    assert palette.buttons["resize"].isChecked()
    assert not palette.buttons["select"].isChecked()

    panel.select_creation_intent(CreationIntent.FEATURE_PIXEL)

    for mode in ("create", "create_ellipse", "create_polygon", "create_lasso"):
        assert not palette.buttons[mode].isEnabled()
    assert palette.intent_button.text() == "Создать: Пиксель"


def test_fit_image_is_adjacent_to_zoom_and_distinct_from_reset(qtbot):
    panel = ToolsPanel()
    qtbot.addWidget(panel)
    requested = []
    panel.fit_zoom_requested.connect(lambda: requested.append("fit"))
    panel.reset_zoom_requested.connect(lambda: requested.append("actual_size"))
    assert panel.zoom_fit_btn.parent() is panel.view_group
    assert panel.zoom_fit_btn.objectName() == "selectorFitImageButton"
    assert panel.zoom_fit_btn.text() == ""
    assert panel.zoom_fit_btn.accessibleName() == "Вписать изображение"
    panel.zoom_fit_btn.click()
    panel.zoom_reset_btn.click()
    assert requested == ["fit", "actual_size"]


def test_canvas_tool_palette_has_no_ml_action_injection_api():
    panel = ToolsPanel()
    palette = panel.create_canvas_tool_palette()

    assert not hasattr(panel, "set_canvas_annotation_actions")
    assert not hasattr(panel, "canvas_annotation_actions")
    assert not hasattr(palette, "annotation_button")


def test_lasso_button_groups_regular_and_magnetic_variants_and_repeats_last():
    panel = ToolsPanel()
    palette = panel.create_canvas_tool_palette()
    button = panel.mode_buttons["create_lasso"]
    emitted = []
    panel.mode_changed.connect(emitted.append)

    assert button.popupMode() == QToolButton.ToolButtonPopupMode.MenuButtonPopup
    assert (
        palette.buttons["create_lasso"].popupMode()
        == QToolButton.ToolButtonPopupMode.MenuButtonPopup
    )
    assert [
        action.data()
        for action in button.menu().actions()
        if action.data() in {"path", "magnetic_path"}
    ] == ["path", "magnetic_path"]
    assert panel.magnetic_lasso_options() == (18, 20, 57)

    panel.shape_actions["magnetic_path"].trigger()

    assert emitted[-1] == "create_magnetic_lasso"
    assert button.defaultAction() is panel.shape_actions["magnetic_path"]
    assert palette.buttons["create_lasso"].defaultAction() is (
        panel.shape_actions["magnetic_path"]
    )

    _activate_creation_intent(panel, CreationIntent.FEATURE_REGION)
    button.click()

    assert emitted[-1] == "create_feature_magnetic_lasso"
    assert panel.current_creation_spec().shape == "magnetic_path"


def test_canvas_tool_palette_exposes_name_and_description_on_tooltip_event():
    panel = ToolsPanel()
    palette = panel.create_canvas_tool_palette()
    palette.show()
    _APP.processEvents()
    button = palette.buttons["resize"]
    local_pos = button.rect().center()
    event = QHelpEvent(
        QEvent.Type.ToolTip,
        local_pos,
        button.mapToGlobal(local_pos),
    )

    delivered = QApplication.sendEvent(button, event)
    _APP.processEvents()

    assert delivered
    assert panel.mode_text("resize") in button.toolTip()
    assert panel.mode_summary("resize") in button.toolTip()

    QToolTip.hideText()
    palette.close()


def test_tools_panel_keeps_load_project_next_to_new_project():
    panel = ToolsPanel()

    assert panel.project_file_actions_row.indexOf(panel.new_project_btn) == 0
    assert panel.project_file_actions_row.indexOf(panel.load_btn) == 1
    assert panel.load_btn.text() == ""
    assert panel.load_btn.accessibleName() == "Открыть проект"
    assert panel.load_btn.popupMode() == QToolButton.ToolButtonPopupMode.MenuButtonPopup
    assert "Ctrl+O" in panel.load_btn.toolTip()


@pytest.fixture
def owned_panel():
    """A panel destroyed with its test, so the session keeps no extra widget tree."""
    import shiboken6

    panel = ToolsPanel()
    yield panel
    if shiboken6.isValid(panel):
        shiboken6.delete(panel)


def test_project_bar_holds_file_commands_above_the_tools(owned_panel):
    panel = owned_panel

    assert panel.layout.indexOf(panel.project_bar) == 0
    for widget in (panel.new_project_btn, panel.load_btn, panel.save_btn,
                   panel.current_project_label):
        assert panel.project_bar.isAncestorOf(widget)
        assert not panel.project_group.isAncestorOf(widget)
    assert panel.project_bar_layout.indexOf(panel.current_project_label) == 1
    # The remaining project commands keep their group and order.
    assert panel.project_group.isAncestorOf(panel.open_result_btn)
    assert panel.project_group.isAncestorOf(panel.open_code_tool_btn)


def test_project_bar_can_stay_outside_the_scrolled_panel(owned_panel):
    panel = owned_panel
    panel.refresh_scroll_content_size()
    scrolled_with_bar = panel.minimumHeight()
    host = QScrollArea()
    emitted = []
    panel.save_requested.connect(lambda: emitted.append("save"))

    bar = panel.take_project_bar()

    assert bar is panel.project_bar
    assert panel.layout.indexOf(bar) == -1
    assert panel.minimumHeight() < scrolled_with_bar
    # A host owns the placement; the panel still owns the commands.
    bar.setParent(host)
    panel.save_btn.click()
    panel.set_project_state(ProjectState(name="demo", path="C:/work/demo.json"))
    assert emitted == ["save"]
    assert "demo" in panel.current_project_label.toolTip()
    bar.setParent(panel)  # back to its owner before both are destroyed
    host.deleteLater()


def test_save_button_marks_unsaved_changes_and_clears_the_mark(owned_panel):
    panel = owned_panel
    badge = panel.save_modified_badge

    assert badge.parentWidget() is panel.save_btn
    assert badge.isHidden()
    assert "несохранённые" not in panel.save_btn.toolTip()

    panel.set_project_state(ProjectState(name="p", path="p.json", modified=True))
    assert not badge.isHidden()
    assert "Есть несохранённые изменения." in panel.save_btn.toolTip()
    assert panel.save_btn.accessibleName() == "Сохранить"

    panel.retranslate_ui()  # a language change keeps the projected state
    assert not badge.isHidden()

    panel.set_project_state(ProjectState(name="p", path="p.json"))
    assert badge.isHidden()
    assert "несохранённые" not in panel.save_btn.toolTip()


def test_project_row_says_the_name_the_state_and_what_stands_behind_it(owned_panel):
    panel = owned_panel
    line = panel.project_state_line
    assert panel.project_bar.isAncestorOf(line)
    assert line.accessibleName() == "Открывается…"  # nothing is claimed before the start
    assert panel.current_project_label.text() == ""

    stored = datetime(2026, 12, 24, 14, 32)
    panel.set_project_state(ProjectState(
        name="Заказы <смены>", path="C:/work/Заказы.json", modified=True,
        stored_at=stored, today=stored.date()))
    label = panel.current_project_label
    assert label.accessibleName() == "Проект: Заказы <смены>"
    assert "Заказы &lt;смены&gt;" in label.toolTip()
    assert "C:/work/Заказы.json" in label.toolTip()
    assert line.accessibleName() == "Есть изменения"
    assert line.accessibleDescription().startswith("Изменения не записаны с 14:32.")
    assert line.dot.semantic() == "warning"
    # The application's tooltip filter asks only the widget under the cursor.
    assert line.toolTip() == line.dot.toolTip() == line.phrase.toolTip() != ""

    panel.set_project_state(ProjectState(name="p", path="p.json", failure="Диск заполнен"))
    assert line.accessibleName() == "Ошибка сохранения"
    assert "Диск заполнен" in line.toolTip()
    assert line.dot.semantic() == "danger"


def test_hovering_the_project_state_asks_for_a_fresh_one(owned_panel, qtbot):
    panel = owned_panel
    with qtbot.waitSignal(panel.project_state_hovered, timeout=1000):
        point = QPointF(3, 3)
        QApplication.sendEvent(panel.project_state_line, QEnterEvent(point, point, point))


def test_python_environment_note_is_shown_only_when_saving_prepares_it(owned_panel):
    panel = owned_panel
    note = panel.project_save_note
    view = {"line1": "a", "line2": "b", "action_line": "c"}
    assert note.isHidden()
    panel.set_save_profile_view(**view, prepares_environment=True)
    assert not note.isHidden()
    assert note.text() == "+ среда Python"
    opened = []
    panel.save_profile_settings_requested.connect(lambda: opened.append(True))
    note.click()
    assert opened == [True]
    panel.set_save_profile_view(**view)
    assert note.isHidden()


def test_long_translated_caption_gets_the_side_padding(owned_panel):
    from screen_selector.selector.ui.tools.panel_components.presentation import (
        fit_button_captions,
    )

    panel = owned_panel
    regular = panel._button_style(align_left=True)
    assert f"padding: 0 {panel.BUTTON_SIDE_PADDING}px;" in regular

    panel.open_result_btn.setText("W" * 40)
    panel.delete_btn.setText("OK")
    fit_button_captions(panel)
    assert "padding: 0 2px;" in panel.open_result_btn.styleSheet()
    assert panel.delete_btn.styleSheet() == regular  # a caption that fits is untouched
    assert panel.zoom_reset_btn.styleSheet() == panel._button_style(align_left=False)

    panel.open_result_btn.setText("OK")
    fit_button_captions(panel)
    assert panel.open_result_btn.styleSheet() == regular


def test_tools_panel_exposes_canonical_magnifier_settings_api():
    panel = ToolsPanel()

    assert panel.magnifier_settings() == ("detail", True, True, True)
    summary = panel._mag_summary_btn
    assert "Детали 15×15" in summary.text()
    # Three overlays do not fit the narrow column: the line ends with an
    # ellipsis instead of a word cut in half, the tooltip names all of them.
    assert "рамки" in summary.toolTip()
    options_line = summary.text().split("\n")[1]
    assert summary.fontMetrics().horizontalAdvance(options_line) <= panel.BTN_WIDTH_L - 8

    panel._mag_mode_combo.setCurrentIndex(2)
    panel._mag_grid_check.setChecked(False)

    panel._mag_frames_check.setChecked(False)

    assert panel.magnifier_settings() == ("values", False, True, False)
    assert "Значения 9×9" in summary.text()
    assert "рамки" not in summary.toolTip()
    assert "перекрестие" in summary.toolTip()


def test_tools_panel_keeps_mode_highlight_and_project_label_readable():
    panel = ToolsPanel()
    panel.set_current_mode_display("create")
    panel.set_project_state(ProjectState(
        name="very_long_project_name_for_selector_panel <draft&1>", path="p.json"))

    assert panel.creation_intent_combo.currentData() == "element"
    assert panel.creation_intent_combo.currentText() == "Элемент"
    assert panel.mode_buttons["create"].isChecked()
    assert panel.current_project_label.textFormat() == Qt.TextFormat.PlainText
    tooltip = panel.current_project_label.toolTip()
    assert tooltip.startswith("<qt>")
    assert "very_long_project_name_for_selector_panel &lt;draft&amp;1&gt;" in tooltip
    # The row is narrow: the name takes all of it and is cut in the middle.
    assert panel.current_project_label.text().startswith("v")
    assert "…" in panel.current_project_label.text()


def test_tools_panel_has_hidden_feature_geometry_modes():
    panel = ToolsPanel()

    assert panel.mode_descriptor("create_feature_ellipse") is not None
    assert panel.mode_descriptor("create_feature_polygon") is not None
    assert panel.mode_descriptor("create_feature_lasso") is not None
    assert "create_feature_ellipse" not in panel.mode_buttons
    assert "create_feature_polygon" not in panel.mode_buttons
    assert "create_feature_lasso" not in panel.mode_buttons
    assert "Создание признака-области" in panel.mode_tooltip(
        "create_feature_polygon"
    )


def test_tools_panel_exposes_semantic_mode_catalog():
    panel = ToolsPanel()
    modes = [descriptor.mode for descriptor in TOOL_MODE_CATALOG]
    feature_polygon = panel.mode_descriptor("create_feature_polygon")
    element_polygon = panel.mode_descriptor("create_polygon")
    selection_area = panel.mode_descriptor("create_selection_area")
    pixel = panel.mode_descriptor("pick_pixel")

    assert modes == [descriptor.mode for descriptor in panel.mode_catalog()]
    assert panel.direct_mode_button_names() == (
        "universal",
        "select",
        "move",
        "resize",
        "relation",
        "navigate",
        "create",
        "create_ellipse",
        "create_polygon",
        "create_lasso",
    )
    assert panel.mode_descriptor("navigate").purpose == "navigation"
    assert panel.mode_actions["navigate"].icon().name() == "hand"
    assert feature_polygon is not None
    assert feature_polygon.purpose == "feature"
    assert feature_polygon.shape == "polygon"
    assert feature_polygon.feature_kind == "region"
    assert element_polygon is not None
    assert element_polygon.purpose == "element"
    assert element_polygon.shape == "polygon"
    assert selection_area is not None
    assert selection_area.purpose == "selection_area"
    assert selection_area.shape == "rect"
    assert panel.mode_descriptor("create_selection_area_ellipse").shape == "ellipse"
    assert panel.mode_descriptor("create_selection_area_polygon").shape == "polygon"
    assert panel.mode_descriptor("create_selection_area_lasso").shape == "path"
    assert panel.mode_descriptor(
        "create_selection_area_magnetic_lasso"
    ).shape == "magnetic_path"
    assert pixel is not None
    assert pixel.shape == "point"
    assert pixel.feature_kind == "pixel"


def test_tools_panel_exposes_semantic_catalog_facets():
    panel = ToolsPanel()
    by_purpose = tool_modes_by_purpose()
    by_shape = tool_modes_by_shape()
    by_feature_kind = tool_modes_by_feature_kind()

    assert [item.mode for item in by_purpose["feature"]] == [
        "pick_pixel",
        "create_feature_region",
        "create_feature_ellipse",
        "capture_pattern",
        "create_region_grid",
        "create_feature_polygon",
        "create_feature_lasso",
        "create_feature_magnetic_lasso",
    ]
    assert [item.mode for item in by_purpose["selection_area"]] == [
        "create_selection_area",
        "create_selection_area_ellipse",
        "create_selection_area_polygon",
        "create_selection_area_lasso",
        "create_selection_area_magnetic_lasso",
    ]
    assert [item.mode for item in by_purpose["element_relation"]] == ["relation"]
    assert {item.mode for item in by_shape["polygon"]} == {
        "create_polygon",
        "create_selection_area_polygon",
        "create_dataset_area_polygon",
        "create_roi_dataset_area_polygon",
        "create_feature_polygon",
    }
    assert {item.mode for item in by_shape["ellipse"]} == {
        "create_ellipse",
        "create_selection_area_ellipse",
        "create_dataset_area_ellipse",
        "create_roi_dataset_area_ellipse",
        "create_feature_ellipse",
    }
    assert {item.mode for item in by_feature_kind["region"]} == {
        "create_feature_region",
        "create_feature_ellipse",
        "create_feature_polygon",
        "create_feature_lasso",
        "create_feature_magnetic_lasso",
    }
    assert find_tool_mode(
        purpose="feature",
        shape="rect",
        feature_kind="pattern",
    ).mode == "capture_pattern"
    assert panel.find_mode_by_semantics(
        purpose="element",
        shape="ellipse",
    ).mode == "create_ellipse"
    assert panel.find_mode_by_semantics(
        purpose="element_relation",
    ).mode == "relation"
    assert panel.mode_groups_by_purpose()["feature_target"][0].mode == (
        "set_feature_target"
    )
    assert [item.mode for item in tool_modes_by_panel_group()["features"]] == [
        "pick_pixel",
        "create_feature_region",
        "create_feature_ellipse",
        "capture_pattern",
        "set_feature_target",
        "create_region_grid",
        "create_feature_polygon",
        "create_feature_lasso",
        "create_feature_magnetic_lasso",
    ]
    assert [item.mode for item in matching_tool_modes(purpose="feature")] == [
        "pick_pixel",
        "create_feature_region",
        "create_feature_ellipse",
        "capture_pattern",
        "create_region_grid",
        "create_feature_polygon",
        "create_feature_lasso",
        "create_feature_magnetic_lasso",
    ]


def test_tools_panel_can_select_existing_modes_by_semantics():
    panel = ToolsPanel()
    emitted = []
    panel.mode_changed.connect(emitted.append)

    assert panel.set_mode_by_semantics(
        purpose="feature",
        shape="polygon",
        feature_kind="region",
    )
    assert emitted[-1] == "create_feature_polygon"
    assert panel.mode_buttons["create_polygon"].isChecked()

    assert panel.set_mode_by_semantics(
        purpose="feature",
        shape="path",
        feature_kind="region",
    )
    assert emitted[-1] == "create_feature_lasso"
    assert panel.set_mode_by_semantics(purpose="element_relation")
    assert emitted[-1] == "relation"
    assert panel.matching_modes_by_semantics(
        panel_group="features",
        purpose="feature",
        shape="rect",
    )[0].mode == "create_feature_region"
    assert panel.set_mode_by_semantics(
        purpose="feature",
        shape="ellipse",
        feature_kind="region",
    )
    assert emitted[-1] == "create_feature_ellipse"


def test_tools_panel_creation_intent_and_shape_route_to_exact_modes():
    panel = ToolsPanel()
    emitted = []
    panel.mode_changed.connect(emitted.append)

    _activate_creation_intent(panel, CreationIntent.FEATURE_REGION)
    assert emitted[-1] == "create_feature_region"

    panel.mode_buttons["create_polygon"].click()
    assert emitted[-1] == "create_feature_polygon"
    assert panel.current_creation_spec().intent is CreationIntent.FEATURE_REGION
    assert panel.current_creation_spec().shape == "polygon"

    _activate_creation_intent(panel, CreationIntent.ELEMENT)
    assert emitted[-1] == "create"

    panel.mode_buttons["create_ellipse"].click()
    assert emitted[-1] == "create_ellipse"

    _activate_creation_intent(panel, CreationIntent.FEATURE_PATTERN)
    assert emitted[-1] == "capture_pattern"
    assert panel.mode_buttons["create"].isEnabled()
    for mode in ("create_ellipse", "create_polygon", "create_lasso"):
        assert not panel.mode_buttons[mode].isEnabled()


def test_tools_panel_creation_intent_combo_is_complete_and_replaces_duplicates():
    panel = ToolsPanel()

    assert "create" in panel.mode_buttons
    assert "create_selection_area" not in panel.mode_buttons
    assert panel.creation_intent_combo.currentData() == "element"
    assert [
        panel.creation_intent_combo.itemData(i)
        for i in range(panel.creation_intent_combo.count())
        if panel.creation_intent_combo.itemData(i) is not None
    ] == [intent.value for intent in CreationIntent]
    assert [
        panel.creation_intent_combo.itemText(i)
        for i in range(panel.creation_intent_combo.count())
        if panel.creation_intent_combo.itemData(i) is not None
    ] == [
        "Элемент",
        "Область-контейнер",
        "Область → датасет",
            "Область → обработка → датасет",
        "Признак · Пиксель",
        "Признак · Область",
        "Признак · Шаблон",
        "Признак · Сетка",
        "Целевая точка",
    ]
    assert not hasattr(panel, "features_group")
    assert not hasattr(panel, "semantic_purpose_buttons")
    assert not hasattr(panel, "semantic_feature_kind_buttons")


def test_creation_intent_combo_reactivates_creation_after_selection_tool():
    panel = ToolsPanel()
    emitted = []
    panel.mode_changed.connect(emitted.append)

    panel.mode_buttons["select"].click()
    assert emitted[-1] == "select"
    assert panel.creation_intent_combo.currentData() == "element"

    panel.creation_intent_combo.activated.emit(
        panel.creation_intent_combo.currentIndex()
    )

    assert emitted[-1] == "create"
    assert panel._current_mode_name == "create"


def test_tools_panel_pixel_target_disables_shape_buttons():
    panel = ToolsPanel()
    emitted = []
    panel.mode_changed.connect(emitted.append)

    _activate_creation_intent(panel, CreationIntent.FEATURE_PIXEL)

    assert emitted[-1] == "pick_pixel"
    assert panel.creation_intent_combo.currentData() == "feature_pixel"
    for mode in ("create", "create_ellipse", "create_polygon", "create_lasso"):
        assert not panel.mode_buttons[mode].isEnabled()

    assert panel.activate_mode("create_polygon") is False
    assert emitted[-1] == "pick_pixel"

    _activate_creation_intent(panel, CreationIntent.SELECTION_AREA)

    assert emitted[-1] == "create_selection_area"
    for mode in ("create", "create_ellipse", "create_polygon", "create_lasso"):
        assert panel.mode_buttons[mode].isEnabled()


def test_tools_panel_all_creation_modes_round_trip_without_visual_contradiction():
    panel = ToolsPanel()

    for (intent, shape), mode in CREATION_MODE_BY_SPEC.items():
        panel.set_current_mode_display(mode.value)
        spec = panel.current_creation_spec()

        assert panel.mode_text(mode.value)
        assert spec.intent is intent
        assert spec.shape == shape
        assert spec == creation_spec_for_mode(mode)
        assert panel.creation_intent_combo.currentData() == intent.value
        if shape == "point":
            assert not any(action.isChecked() for action in panel.shape_actions.values())
        else:
            assert panel.shape_actions[shape].isChecked()


def test_tools_panel_creation_controls_stay_inside_fixed_panel_width():
    panel = ToolsPanel()
    panel.ensurePolished()
    panel_width = panel.BTN_WIDTH_L + panel.PANEL_WIDTH_EXTRA

    assert panel.width() == panel_width
    assert panel.minimumWidth() == panel_width
    assert panel.maximumWidth() == panel_width
    assert panel.sizeHint().width() == panel_width
    assert panel.minimumSizeHint().width() == panel_width
    assert panel.creation_intent_combo.width() == panel.BTN_WIDTH_L
    for mode, button in panel.mode_buttons.items():
        assert not button.isHidden(), mode
        assert button.width() == panel.BTN_WIDTH_S
        expected_height = (
            panel.BTN_HEIGHT + 8
            if mode in {"relation", "create_lasso"}
            else panel.BTN_HEIGHT
        )
        assert button.height() == expected_height


def test_tools_panel_blocks_feature_modes_outside_feature_profile():
    panel = ToolsPanel(
        settings_manager=_SettingsManager(
            {SELECTOR_APP_MODE_KEY: SelectorMode.INDUSTRIAL.value}
        )
    )
    emitted = []
    panel.mode_changed.connect(emitted.append)

    panel.refresh_mode_feature_profile()

    assert panel.mode_descriptor("create_feature_region") is not None
    for intent in CreationIntent:
        if intent.value.startswith("feature_"):
            assert not panel.creation_intent_actions[intent].isEnabled()
    assert panel.set_mode_by_semantics(
        purpose="feature",
        shape="rect",
        feature_kind="region",
    ) is False
    assert panel.activate_mode("pick_pixel") is False
    assert emitted == []


def test_tools_panel_feature_controls_follow_cross_mode_profile_matrix():
    expectations = {
        SelectorMode.GENERAL: True,
        SelectorMode.GUI_AUTOMATION: True,
        SelectorMode.INDUSTRIAL: False,
        SelectorMode.UAV: False,
    }
    for app_mode, expected_enabled in expectations.items():
        panel = ToolsPanel(
            settings_manager=_SettingsManager(
                {SELECTOR_APP_MODE_KEY: app_mode.value}
            )
        )
        try:
            panel.refresh_mode_feature_profile()
            for intent in CreationIntent:
                if intent.value.startswith("feature_"):
                    assert (
                        panel.creation_intent_actions[intent].isEnabled()
                        is expected_enabled
                    )
        finally:
            panel.close()
            panel.deleteLater()


def test_profile_transition_replaces_blocked_canvas_mode_and_creation_spec():
    settings = _SettingsManager({SELECTOR_APP_MODE_KEY: SelectorMode.GENERAL.value})
    panel = ToolsPanel(settings_manager=settings)
    emitted = []
    panel.mode_changed.connect(emitted.append)
    panel.set_current_mode_display("create_feature_polygon")

    settings.values[SELECTOR_APP_MODE_KEY] = SelectorMode.INDUSTRIAL.value
    panel.refresh_mode_feature_profile()

    assert emitted[-1] == "select"
    assert panel._current_mode_name == "select"
    assert panel.current_creation_spec().intent is CreationIntent.ELEMENT
    assert panel.creation_intent_combo.currentData() == "element"


def test_ground_robotics_profile_remains_explicitly_deferred_for_features():
    profile = feature_profile_for_app_mode(SelectorMode.GROUND_ROBOTICS)

    assert profile.allows(SelectorCapability.FEATURE_AUTHOR) is False
    assert profile.allowed_feature_kinds == ()
    assert profile.allows(SelectorCapability.FEATURE_VIEW) is False
    assert "implemented later" in profile.note


def test_tools_panel_scroll_area_scrolls_instead_of_compressing_controls():
    panel = ToolsPanel()
    panel.refresh_scroll_content_size()
    scroll_area = QScrollArea()
    scroll_area.setWidget(panel)
    scroll_area.setWidgetResizable(True)
    scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    scroll_area.resize(panel.sizeHint().width() + 24, 260)
    scroll_area.show()
    _APP.processEvents()

    assert panel.minimumHeight() >= panel.sizeHint().height()
    assert scroll_area.verticalScrollBar().maximum() > 0
    assert panel.creation_intent_combo.height() == panel.BTN_HEIGHT
    for mode in ("select", "resize", "relation"):
        expected_height = (
            panel.BTN_HEIGHT + 8
            if mode == "relation"
            else panel.BTN_HEIGHT
        )
        assert panel.mode_buttons[mode].height() == expected_height
    assert panel.delete_btn.height() == panel.BTN_HEIGHT
    assert panel.save_btn.height() == panel.BTN_HEIGHT

    scroll_area.close()
    scroll_area.deleteLater()
    _APP.processEvents()


def test_tools_panel_open_code_tool_button_emits_and_reflects_editor_state():
    panel = ToolsPanel()
    emitted = []
    panel.open_code_tool_requested.connect(lambda: emitted.append(True))

    panel.open_code_tool_btn.click()

    assert emitted == [True]

    panel.set_code_tool_view(editor_name="Screph Code", enabled=True)
    assert panel.open_code_tool_btn.isEnabled()
    assert "Screph Code" in panel.open_code_tool_btn.toolTip()

    panel.set_code_tool_view(editor_name="none", enabled=False)
    assert not panel.open_code_tool_btn.isEnabled()
    assert "Редактор кода не выбран" in panel.open_code_tool_btn.toolTip()


def test_save_split_menu_emits_only_the_explicit_save_intent(qtbot):
    from PySide6.QtCore import QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QStyle, QStyleOptionToolButton, QToolButton
    panel = ToolsPanel()
    qtbot.addWidget(panel)
    panel.show()
    emitted = []
    panel.save_requested.connect(lambda: emitted.append("profile_save"))
    panel.save_only_requested.connect(lambda: emitted.append("save_only"))
    panel.open_code_tool_requested.connect(lambda: emitted.append("code"))
    assert panel.save_btn.popupMode() == QToolButton.ToolButtonPopupMode.MenuButtonPopup
    qtbot.mouseClick(panel.save_btn, Qt.MouseButton.LeftButton)
    option = QStyleOptionToolButton()
    panel.save_btn.initStyleOption(option)
    arrow = panel.save_btn.style().subControlRect(QStyle.ComplexControl.CC_ToolButton,
        option, QStyle.SubControl.SC_ToolButtonMenu, panel.save_btn).center()
    def choose_save_only():
        assert panel.save_menu.isVisible()
        QTest.mouseClick(panel.save_menu, Qt.MouseButton.LeftButton,
                        pos=panel.save_menu.actionGeometry(panel.save_only_action).center())
    QTimer.singleShot(0, choose_save_only)
    qtbot.mouseClick(panel.save_btn, Qt.MouseButton.LeftButton, pos=arrow)
    assert emitted == ["profile_save", "save_only"]
    assert panel.save_only_action.text() == "Только сохранить"
    assert panel.open_code_tool_btn.text() == "Передать в Code"


def test_tools_panel_assistant_voice_task_button_emits():
    panel = ToolsPanel()
    emitted = []
    panel.agent_voice_task_requested.connect(lambda: emitted.append(True))

    panel.agent_voice_task_btn.click()

    assert emitted == [True]
    assert panel.agent_voice_task_btn.height() == panel.BTN_HEIGHT
    assert "Надиктовать сообщение агенту Screph" in panel.agent_voice_task_btn.toolTip()


def test_tools_panel_names_the_canvas_key_of_dictation_and_takes_no_window_key():
    panel = ToolsPanel()

    window_keys = {shortcut.key().toString(QKeySequence.PortableText) for shortcut in panel.findChildren(QShortcut)}
    assert not window_keys & {"A", "V"}
    assert panel.agent_voice_task_btn.text() == "Диктовать агенту (A)"
    assert "Клавиша на холсте: A." in panel.agent_voice_task_btn.toolTip()
    # A click that took the focus from the recording window would end the recording before the button does.
    assert not panel.agent_voice_task_btn.focusPolicy() & Qt.FocusPolicy.ClickFocus


def test_tools_panel_semantic_review_buttons_emit_only_when_pending():
    panel = ToolsPanel()
    confirmed = []
    rejected = []
    panel.semantic_review_confirm_requested.connect(lambda: confirmed.append(True))
    panel.semantic_review_reject_requested.connect(lambda: rejected.append(True))

    assert panel.semantic_review_pending() is False
    assert not panel.semantic_review_confirm_btn.isEnabled()
    assert not panel.semantic_review_reject_btn.isEnabled()

    panel.semantic_review_confirm_btn.click()
    panel.semantic_review_reject_btn.click()
    assert confirmed == []
    assert rejected == []

    panel.set_semantic_review_pending(
        True,
        {
            "review_id": "semantic_review_000001",
            "intent": {"action": "set_element_type", "target_kind": "element"},
            "validation": {"preview": {
                "target_kind": "element", "target_id": "12",
                "slots": {"target_state": "container", "type_id": "BUTTON"},
            }},
            "decision_explanation": {
                "rationale": "A container surrounds the controls.",
                "alternatives": [{"action": "set_element_type", "target_state": "selection_area"}],
            },
        },
    )

    assert panel.semantic_review_pending() is True
    assert panel.semantic_review_confirm_btn.isEnabled()
    assert panel.semantic_review_reject_btn.isEnabled()
    assert "set_element_type" in panel.semantic_review_confirm_btn.toolTip()
    assert "container" in panel.semantic_review_confirm_btn.toolTip()
    assert "BUTTON" in panel.semantic_review_confirm_btn.toolTip()
    assert "A container surrounds" in panel.semantic_review_confirm_btn.toolTip()
    assert "selection_area" in panel.semantic_review_confirm_btn.toolTip()

    panel.semantic_review_confirm_btn.click()
    panel.semantic_review_reject_btn.click()

    assert confirmed == [True]
    assert rejected == [True]

    panel.set_semantic_review_pending(False)

    assert panel.semantic_review_pending() is False
    assert not panel.semantic_review_confirm_btn.isEnabled()
    assert not panel.semantic_review_reject_btn.isEnabled()


def test_tools_panel_learning_tooltips_include_details_without_disable_footer():
    panel = ToolsPanel()

    tooltip = panel.mode_tooltip("pick_pixel")

    assert "Подробнее" in tooltip
    assert "координаты" in tooltip
    assert "result JSON" in tooltip
    assert "Подсказки можно отключить" not in tooltip


def test_tools_panel_semantic_tools_smoke_updates_status_hints():
    panel = ToolsPanel()
    emitted_modes = []
    statuses = []
    panel.mode_changed.connect(
        lambda mode: (
            emitted_modes.append(mode),
            statuses.append(mode_status_message(mode)),
        )
    )

    panel.creation_intent_actions[CreationIntent.FEATURE_REGION].trigger()
    panel.mode_buttons["create_polygon"].click()
    panel.mode_buttons["create_lasso"].click()
    panel.creation_intent_actions[CreationIntent.FEATURE_PIXEL].trigger()
    panel.creation_intent_actions[CreationIntent.FEATURE_TARGET].trigger()

    assert emitted_modes == [
        "create_feature_region",
        "create_feature_polygon",
        "create_feature_lasso",
        "pick_pixel",
        "set_feature_target",
    ]
    assert statuses == [
        "Признак-область: протяните область на изображении.",
        "Признак-полигон: кликайте вершины области.",
        "Признак-лассо: нарисуйте свободный контур.",
        "Пиксель: кликните по изображению.",
        "Цель: кликните целевую точку признака.",
    ]
    assert "set_feature_target" not in panel.mode_buttons
    assert panel.creation_intent_actions[CreationIntent.FEATURE_TARGET].isChecked()
    assert panel.creation_intent_combo.currentData() == "feature_target"


def test_f5_refresh_capture_is_separate_from_new_project(qtbot):
    panel = ToolsPanel()
    qtbot.addWidget(panel)
    captures, projects = [], []
    panel.update_background_requested.connect(lambda: captures.append(True))
    panel.new_project_requested.connect(lambda: projects.append(True))
    assert panel.capture_screenshot_shortcut.key() == QKeySequence("F5")
    panel.show()
    panel.activateWindow()
    panel.setFocus()
    qtbot.waitUntil(panel.hasFocus)
    qtbot.keyClick(panel, Qt.Key.Key_F5)
    assert captures == [True]
    assert not projects
    qtbot.mouseClick(panel.new_project_btn, Qt.MouseButton.LeftButton)
    assert projects == [True]
    assert captures == [True]


def test_new_project_remains_available_without_desktop_capture(qtbot, monkeypatch):
    from screen_selector.selector.ui.tools.panel_components import translation
    monkeypatch.setattr(translation, "supports_screen_capture", lambda: False)
    panel = ToolsPanel()
    qtbot.addWidget(panel)
    assert panel.new_project_btn.isEnabled()
    assert not panel.update_bg_button.isEnabled()
    assert not panel.capture_screenshot_shortcut.isEnabled()


def test_reviewed_icons_keep_shortcuts_and_toggle_state_after_retranslation(qtbot):
    from screen_selector.selector.ui.tools.panel_components.translation import (
        refresh_fullscreen_action,
    )

    panel = ToolsPanel()
    qtbot.addWidget(panel)
    panel.magnifier_btn.setChecked(True)
    panel.retranslate_ui()
    panel.retranslate_ui()
    assert panel.magnifier_btn.isChecked()
    for name in (
        "update_bg_button", "voice_annotate_btn", "magnifier_btn", "zoom_fit_btn",
        "fullscreen_btn", "new_project_btn", "save_btn", "load_btn",
        "settings_btn", "project_folder_btn",
    ):
        button = getattr(panel, name)
        assert button.text() == ""
        assert button.accessibleName()
        assert button.accessibleDescription() == button.toolTip()
        assert not button.icon().isNull()
        assert button.width() == panel.BTN_HEIGHT + (12 if name in {"save_btn", "load_btn"} else 0)
    assert panel.load_btn.toolTip().count("Ctrl+O") == 1
    panel.is_true_fullscreen = True
    refresh_fullscreen_action(panel)
    assert "Выйти" in panel.fullscreen_btn.accessibleName()
    panel.is_true_fullscreen = False
    refresh_fullscreen_action(panel)
    assert panel.fullscreen_btn.accessibleName() == "Полный экран"
