"""Drivers of tools, shapes, creation intents, the quick palette and the tool options.

Tool options live in the menu of the gear button above the tools
(«Настройки взаимодействия», the same menu as in View): its own items are
clicked, items of «Параметры Canvas» and its «Тип новой связи» are reached with
the arrow keys (``header.choose``). Every option is switched back through the
same menu; a failed driver restores it directly.
"""

from PySide6.QtCore import QPoint, QPointF, Qt, QTimer
from PySide6.QtWidgets import QAbstractButton, QApplication, QMenu

from ..harness import ActionFailed, ActionSkipped, require
from ._menu_support import aim, drag, then
from .header import choose as choose_in_menu, click as click_widget
from .registry import driver

MODE_KEYS = {"select": Qt.Key.Key_S, "move": Qt.Key.Key_M, "resize": Qt.Key.Key_R, "relation": Qt.Key.Key_H}
SHAPE_MODES = {"rect": "create", "ellipse": "create_ellipse", "polygon": "create_polygon",
               "lasso": "create_lasso", "magnetic": "create_magnetic_lasso"}
SHAPE_KEYS = {"ellipse": Qt.Key.Key_E, "polygon": Qt.Key.Key_P, "lasso": Qt.Key.Key_L}


def _mode_driver(mode):
    def drive(h):
        other = "move" if mode == "select" else "select"
        h.scene.tool(other)
        yield h.ex.settle(0.05)
        h.scene.tool(mode)  # the panel button
        yield h.ex.settle(0.05)
        require(h.canvas.mode.value == mode, f"Кнопка панели не включила {mode}: {h.canvas.mode.value}")
        if mode in MODE_KEYS:
            h.scene.tool(other)
            yield h.ex.settle(0.05)
            h.scene.key(MODE_KEYS[mode])
            yield h.ex.settle(0.05)
            require(h.canvas.mode.value == mode, f"Клавиша не включила {mode}: {h.canvas.mode.value}")
    return drive


for _mode in ("select", "universal", "move", "resize", "relation", "navigate"):
    driver(f"tools.mode.{_mode}")(_mode_driver(_mode))


def _magnetic_from_lasso_menu(h):
    """The magnetic lasso has no button of its own: it is an item of the lasso button's menu."""
    h.scene.tool("create_lasso")
    button = h.selector.findChild(QAbstractButton, "ToolsPanelShapeButton_path")
    action = h.selector.tools_panel.shape_actions["magnetic_path"]
    attempts = [40]

    def choose():
        menu = QApplication.activePopupWidget()
        if isinstance(menu, QMenu) and menu.isVisible() and action in menu.actions():
            h.input.click(menu, menu.actionGeometry(action).center())
        elif attempts[0] > 0:
            attempts[0] -= 1
            QTimer.singleShot(25, choose)

    QTimer.singleShot(25, choose)
    # The menu arrow is the 8 px strip along the bottom of the button (menus._place_tool_menu_below_icon);
    # the menu runs its own loop until an item is chosen.
    h.input.click(button, QPoint(button.width() // 2, button.height() - 4))


def _shape_driver(shape):
    def drive(h):
        mode = SHAPE_MODES[shape]
        if shape == "magnetic":
            _magnetic_from_lasso_menu(h)
            yield h.ex.settle(0.1)
            require(h.canvas.mode.value == mode, f"Меню лассо не включило магнитное лассо: {h.canvas.mode.value}")
            return
        h.scene.tool(mode)
        yield h.ex.settle(0.05)
        require(h.canvas.mode.value == mode, f"Кнопка формы не включила {mode}: {h.canvas.mode.value}")
        if shape in SHAPE_KEYS:
            h.scene.tool("select")
            yield h.ex.settle(0.05)
            h.scene.key(SHAPE_KEYS[shape])
            yield h.ex.settle(0.05)
            require(h.canvas.mode.value == mode, f"Клавиша формы не включила {mode}: {h.canvas.mode.value}")
    return drive


for _shape in SHAPE_MODES:
    driver(f"tools.shape.{_shape}")(_shape_driver(_shape))


def _intent_driver(intent_value):
    def drive(h):
        from screen_selector.selector.application.creation_tools import CREATION_INTENT_CATALOG

        panel = h.selector.tools_panel
        position = [item.intent.value for item in CREATION_INTENT_CATALOG].index(intent_value) + 1
        if position > 9:
            raise ActionFailed(f"Назначению {intent_value} не хватило сочетания Alt+цифра")
        h.scene.key(getattr(Qt.Key, f"Key_{position}"), Qt.KeyboardModifier.AltModifier)
        yield h.ex.settle(0.1)
        checked = [intent.value for intent, action in panel.creation_intent_actions.items() if action.isChecked()]
        require(checked == [intent_value], f"Alt+{position}: выбрано {checked}, ожидалось {intent_value}")
    return drive


for _intent in ("element", "selection_area", "dataset_area", "roi_dataset_area", "feature_pixel",
                "feature_region", "feature_pattern", "feature_region_grid", "feature_target"):
    driver(f"tools.intent.{_intent}")(_intent_driver(_intent))


def _palette():
    for widget in QApplication.topLevelWidgets():
        if widget.objectName() == "canvasToolPalette" and widget.isVisible():
            return widget
    for widget in QApplication.allWidgets():
        if type(widget).__name__ == "CanvasToolPalette" and widget.isVisible():
            return widget
    return None


@driver("tools.palette.open")
def palette_open(h):
    h.scene.tool("select")
    h.scene.key(Qt.Key.Key_Q)
    yield h.ex.wait(lambda: _palette() is not None, "Палитра открылась по Q", 3)
    palette = _palette()
    button = next((b for b in palette.findChildren(QAbstractButton) if b.isVisible() and b.isEnabled()
                   and b.objectName().startswith("CanvasToolPreset_")), None)
    if button is not None:
        before = h.canvas.mode.value
        button.click()
        yield h.ex.settle(0.1)
        require(_palette() is None or h.canvas.mode.value != before or button.isChecked(),
                "Выбор в палитре ничего не изменил")
    else:
        # The palette owns the keyboard while it is open.
        h.input.key(palette, Qt.Key.Key_Escape)
        yield h.ex.wait(lambda: _palette() is None, "Палитра закрылась по Esc", 3)


@driver("tools.palette.previous")
def palette_previous(h):
    h.scene.tool("select")
    yield h.ex.settle(0.05)
    h.scene.tool("move")
    yield h.ex.settle(0.05)
    h.scene.key(Qt.Key.Key_Q, Qt.KeyboardModifier.ShiftModifier)
    yield h.ex.settle(0.1)
    require(h.canvas.mode.value == "select", f"Shift+Q не вернул прежний инструмент: {h.canvas.mode.value}")


# --- quick palette: pin the current tool ------------------------------------------------------

def _open_palette(h):
    h.scene.key(Qt.Key.Key_Q)
    yield h.ex.wait(lambda: _palette() is not None, "Палитра открылась по Q", 3)
    yield h.ex.settle(0.05)  # the menu lays out its actions after it is shown
    return _palette()


def _toggle_pin_in_palette(h):
    """Q, then the palette item «Закрепить / Открепить текущий инструмент»."""
    palette = yield from _open_palette(h)
    action = palette.pin_action
    require(action.isEnabled(), f"Пункт «{action.text()}» недоступен")
    h.input.click(palette, palette.actionGeometry(action).center())
    yield h.ex.wait(lambda: _palette() is None, "Палитра закрылась после выбора пункта", 3)


def _pinned_slot(h, preset):
    """The pinned tool is chosen in the palette by its digit."""
    panel = h.selector.tools_panel
    slot = list(panel.tool_preferences.pinned).index(preset) + 1
    require(slot <= 6, f"Закреплённый инструмент на месте {slot}, а клавиши только 1–6")
    h.scene.tool("move" if preset.mode != "move" else "select")
    yield h.ex.settle(0.05)
    palette = yield from _open_palette(h)
    h.input.key(palette, getattr(Qt.Key, f"Key_{slot}"))
    yield h.ex.wait(lambda: h.canvas.mode.value == preset.mode and _palette() is None,
                    f"Клавиша {slot} в палитре выбрала закреплённый инструмент", 3)


@driver("tools.palette.pin")
def palette_pin(h):
    panel = h.selector.tools_panel
    h.scene.tool("select")
    yield h.ex.settle(0.05)
    preset = panel.current_tool_preset()
    require(preset is not None, "У текущего инструмента нет предустановки")
    before = tuple(panel.tool_preferences.pinned)

    def body():
        yield from _toggle_pin_in_palette(h)
        pinned = tuple(panel.tool_preferences.pinned)
        require((preset in pinned) != (preset in before), f"Пункт палитры не изменил закрепление: {pinned}")
        if preset in pinned:
            yield from _pinned_slot(h, preset)
            h.scene.tool(preset.mode)
            yield h.ex.settle(0.05)
        yield from _toggle_pin_in_palette(h)
        require(tuple(panel.tool_preferences.pinned) == before,
                f"Повторный выбор не вернул закрепление: {panel.tool_preferences.pinned}")
        if preset in before:
            yield from _pinned_slot(h, preset)

    def cleanup():
        if tuple(panel.tool_preferences.pinned) != before:
            panel.tool_preferences.pinned = list(before)
            panel._save_tool_preferences()
        yield h.ex.settle(0.01)

    yield from then(body(), cleanup)


# --- the gear menu: interaction settings and Canvas parameters --------------------------------

def _submenu(name):
    return lambda action: action.menu() is not None and action.menu().objectName() == name


CANVAS_PARAMETERS = _submenu("ToolsPanelUniversalMenu")
RELATION_TYPES = _submenu("UniversalRelationTypeMenu")


def _interaction_menu(h, *steps):
    """Open the gear menu above the tools and choose ``steps`` in it."""
    gear = h.selector.findChild(QAbstractButton, "canvasInteractionSettings")
    require(gear is not None, "Нет кнопки «Настройки взаимодействия» над инструментами")
    return choose_in_menu(h, lambda: click_widget(h, gear), *steps)


def region_draft(h):
    """The shape being drawn on the Canvas, if any."""
    for owner in (h.canvas.element_controller, h.canvas.feature_controller):
        draft = getattr(owner, "region_draft", None)
        if draft is not None:
            return draft
    return None


def keep_creation_spec(h):
    """The creation intent and shape now; the returned call brings them back."""
    panel = h.selector.tools_panel
    spec = panel.current_creation_spec()

    def restore():
        if panel.current_creation_spec() != spec:
            panel.select_creation_intent(spec.intent)
            panel.select_creation_shape(spec.shape)

    return restore


def rect_element_spec(h):
    """Element intent (Alt+1) and the rectangle tool; returns the call that restores the creation spec."""
    from ._menu_support import set_intent

    restore = keep_creation_spec(h)
    set_intent(h, "element")
    h.scene.tool("create")
    return restore


def _click_create_effect(h):
    """With the option on, a click of the universal tool on an empty place starts a shape; Esc cancels it."""
    point = h.subjects.get("empty_point")
    if point is None:
        return
    restore = rect_element_spec(h)
    try:
        h.scene.tool("universal")
        yield h.ex.settle(0.05)
        h.scene.click(*point)
        yield h.ex.settle(0.15)
        require(region_draft(h) is not None and h.canvas.interaction_policy.sticky,
                "Щелчок универсальным инструментом не начал фигуру")
        h.scene.key(Qt.Key.Key_Escape)
        yield h.ex.settle(0.1)
        require(region_draft(h) is None and not h.canvas.interaction_policy.sticky, "Esc не отменил начатую фигуру")
    finally:
        h.scene.reset_transient_interaction()
        restore()


@driver("tools.option.click_create")
def option_click_create(h):
    from screen_selector.selector.ui.tools.panel_components.interaction_settings import CLICK_CREATE_ACTION

    panel = h.selector.tools_panel
    before = panel.click_create

    def body():
        for expected in (not before, before):
            h.scene.tool("universal")
            yield h.ex.settle(0.05)
            _interaction_menu(h, CLICK_CREATE_ACTION)
            yield h.ex.settle(0.1)
            require(panel.click_create == expected and h.canvas.click_create == expected,
                    f"«Создание кликом»: панель {panel.click_create}, Canvas {h.canvas.click_create}, ожидалось {expected}")
            require(h.canvas.mode.value == "universal", f"Параметр сменил инструмент: {h.canvas.mode.value}")
            if expected:
                yield from _click_create_effect(h)

    def cleanup():
        h.scene.reset_transient_interaction()
        if panel.click_create != before:
            panel.set_click_create(before)
        yield h.ex.settle(0.01)

    yield from then(body(), cleanup)


@driver("tools.option.cursor_hints")
def option_cursor_hints(h):
    from screen_selector.selector.ui.canvas.cursor_hints import (
        apply_cursor_hints_to_open_windows, read_cursor_hints_enabled,
    )
    from screen_selector.selector.ui.tools.panel_components.interaction_settings import CURSOR_HINTS_ACTION

    settings = h.selector.settings_manager
    before = read_cursor_hints_enabled(settings)

    def body():
        for expected in (not before, before):
            _interaction_menu(h, CURSOR_HINTS_ACTION)
            yield h.ex.settle(0.1)
            require(read_cursor_hints_enabled(settings) == expected,
                    f"Настройка «Подсказки у курсора» = {read_cursor_hints_enabled(settings)}, ожидалось {expected}")
            require(h.view.cursor_hints_enabled == expected,
                    f"Canvas показывает подсказки = {h.view.cursor_hints_enabled}, ожидалось {expected}")
            if not expected:
                require(not h.view.cursor_action_hint.isVisible(), "Подсказка у курсора осталась на экране")

    def cleanup():
        if read_cursor_hints_enabled(settings) != before or h.view.cursor_hints_enabled != before:
            settings.update_settings({"selector": {"canvas": {"cursor_hints_enabled": before}}})
            apply_cursor_hints_to_open_windows(before)
        yield h.ex.settle(0.01)

    yield from then(body(), cleanup)


@driver("tools.option.create_over")
def option_create_over(h):
    policy = h.canvas.interaction_policy

    def body():
        h.scene.tool("universal")
        yield h.ex.settle(0.05)
        require(not policy.create_over, "«Создать поверх» уже взведено")
        _interaction_menu(h, CANVAS_PARAMETERS, "UniversalCreateOver")
        yield h.ex.settle(0.1)
        require(policy.create_over, "Пункт не взвёл «Следующий жест: создать поверх»")
        require(h.canvas.mode.value == "universal", f"Пункт сменил инструмент: {h.canvas.mode.value}")
        h.scene.key(Qt.Key.Key_Escape)
        yield h.ex.settle(0.1)
        require(not policy.create_over, "Esc не отменил ожидание «создать поверх»")

    def cleanup():
        if policy.create_over:
            h.canvas.set_universal_create_over(False)
        yield h.ex.settle(0.01)

    yield from then(body(), cleanup)


def _undo_to(h, index, state, what):
    h.rewind(index)
    yield h.ex.settle(0.15)
    require(h.state() == state, f"Отмена проверки «{what}» не вернула проект")


def _snap_effect(h):
    """A frame dragged to 3 screen pixels from a border of another frame lands on that border."""
    from screen_selector.selector.ui.canvas.interaction.frames.constraints import snap_axes

    subject = h.subject("element")
    scale = h.view.scale_factor
    x1, _y1, x2, _y2 = h.scene.bounds(subject)
    start = aim(h, subject)
    start_widget = h.scene.point(*start)
    xs, _ys = snap_axes(h.canvas, [("element", subject.id)])
    axes = sorted(set(xs))

    def on_axis(values, within):
        return any(abs(value - axis) <= within for value in values for axis in axes)

    chosen = None
    for axis in sorted(axes, key=lambda value: abs(value - x1)):
        end = (start[0] + axis + 3 / scale - x1, start[1])
        try:
            end_widget = h.scene.point(*end)
        except AssertionError:
            continue
        moved = round(h.view.map_widget_to_canvas(QPointF(end_widget)).x()
                      - h.view.map_widget_to_canvas(QPointF(start_widget)).x())
        if abs(end_widget.x() - start_widget.x()) < 12:  # a drag, not a click
            continue
        if not on_axis((x1 + moved, x2 + moved, (x1 + x2) / 2 + moved), 1.0):
            chosen = (end, moved)
            break
    if chosen is None:
        raise ActionSkipped("Нет границы другой рамки, к которой можно подтащить рамку на виду")
    end, moved = chosen
    index, state = h.stack_index(), h.state()
    h.scene.tool("select")
    with h.scene.accept_geometry_change():
        drag(h, start, end, steps=8)
        yield h.ex.settle(0.3)
    nx1, _ny1, nx2, _ny2 = h.scene.bounds(subject)
    require(nx1 != x1, "Рамка не сдвинулась")
    require(nx1 != x1 + moved and on_axis((nx1, nx2, (nx1 + nx2) / 2), 0.51),
            f"Рамка не прилипла к границе: левый край {x1} → {nx1}, без привязки было бы {x1 + moved}")
    yield from _undo_to(h, index, state, "привязки")


def _proportions_effect(h):
    """The corner handle of the resize tool keeps the frame's proportions."""
    subject = h.subject("element")
    h.select(subject)
    x1, y1, x2, y2 = h.scene.bounds(subject)
    width, height = x2 - x1, y2 - y1
    index, state = h.stack_index(), h.state()
    h.scene.tool("resize")
    with h.scene.accept_geometry_change():
        drag(h, (x2, y2), (x2 + max(30.0, width * 0.3), y2 + 2))
        yield h.ex.settle(0.3)
    nx1, ny1, nx2, ny2 = h.scene.bounds(subject)
    new_width, new_height = nx2 - nx1, ny2 - ny1
    require(new_width > width, f"Угол не растянул рамку: {(x1, y1, x2, y2)} → {(nx1, ny1, nx2, ny2)}")
    ratio, new_ratio = width / height, new_width / new_height
    require(abs(new_ratio - ratio) <= 0.04 * ratio + 2 / new_height,
            f"Пропорции не сохранились: {width}×{height} → {new_width}×{new_height}")
    yield from _undo_to(h, index, state, "пропорций")
    h.scene.tool("select")


def _frame_option(name, effect):
    def drive(h):
        before = getattr(h.canvas.frame_action_state, name)

        def body():
            for expected in (not before, before):
                h.scene.tool("select")
                yield h.ex.settle(0.05)
                _interaction_menu(h, CANVAS_PARAMETERS, "UniversalOption_" + name)
                yield h.ex.settle(0.1)
                value = getattr(h.canvas.frame_action_state, name)
                require(value == expected, f"Параметр {name} = {value}, ожидалось {expected}")
                if value:
                    yield from effect(h)

        def cleanup():
            h.scene.reset_transient_interaction()
            setattr(h.canvas.frame_action_state, name, before)
            yield h.ex.settle(0.01)

        yield from then(body(), cleanup)
    return drive


driver("tools.option.snap")(_frame_option("snap", _snap_effect))
driver("tools.option.keep_proportions")(_frame_option("keep_proportions", _proportions_effect))


@driver("tools.option.relation_type")
def option_relation_type(h):
    from screen_selector.selector.domain.relation_types import RELATION_TYPE_SPECS

    panel = h.selector.tools_panel
    before = panel.relation_type()
    other = next((spec.edge_type for spec in RELATION_TYPE_SPECS
                  if spec.manual_tool and spec.edge_type != before), None)
    if other is None:
        raise ActionSkipped("Других типов связи для инструмента нет")
    mode = h.canvas.mode.value

    def body():
        for edge_type in (other, before):
            _interaction_menu(h, CANVAS_PARAMETERS, RELATION_TYPES, "UniversalRelationType_" + edge_type.value)
            yield h.ex.settle(0.1)
            require(panel.relation_type() == edge_type,
                    f"Тип новой связи {panel.relation_type().value}, ожидался {edge_type.value}")
            require(panel.relation_type_actions[edge_type].isChecked(),
                    f"Меню инструмента «Связь» не отметило {edge_type.value}")
            require(h.canvas.mode.value == mode, f"Выбор типа связи переключил инструмент: {h.canvas.mode.value}")

    def cleanup():
        if panel.relation_type() != before:
            panel.set_relation_type(before)
        yield h.ex.settle(0.01)

    yield from then(body(), cleanup)
