import os

os.environ.setdefault("PYTHONUTF8", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, QTimer, Qt
from PySide6.QtGui import QMouseEvent, QWheelEvent
from PySide6.QtWidgets import QApplication, QScrollArea, QToolButton, QWidget

from screen_selector.selector.application.creation_tools import CreationIntent
from screen_selector.selector.application.selector_mode import SelectorMode
from screen_selector.selector.application.selector_mode_settings import (
    SELECTOR_APP_MODE_KEY,
)
from screen_selector.selector.ui.tools.panel import ToolsPanel

_APP = QApplication.instance() or QApplication([])


class _SettingsManager:
    def __init__(self, values=None):
        self.values = dict(
            values or {SELECTOR_APP_MODE_KEY: SelectorMode.GENERAL.value}
        )

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        return (
            expected_type(value)
            if expected_type is not None and value is not None
            else value
        )


def _wheel(delta, *, pixel=False):
    return QWheelEvent(
        QPointF(8, 8),
        QPointF(8, 8),
        QPoint(0, delta) if pixel else QPoint(),
        QPoint() if pixel else QPoint(0, delta),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.ScrollUpdate,
        False,
    )


def _open_palette(qtbot, *, guard=None, app_mode=SelectorMode.GENERAL):
    panel = ToolsPanel(
        settings_manager=_SettingsManager({SELECTOR_APP_MODE_KEY: app_mode.value}),
        tool_activation_guard=guard,
    )
    qtbot.addWidget(panel)
    panel.show()
    qtbot.waitExposed(panel)
    palette = panel.create_canvas_tool_palette()
    qtbot.addWidget(palette)
    palette.popup(QPoint(20, 20))
    qtbot.waitUntil(palette.isVisible)
    return panel, palette


def _use_intent_menu(qtbot, palette, interact, *, key=None):
    """Deliver input inside QToolButton's native menu event loop."""
    if not palette.isVisible():
        palette.popup(QPoint(20, 20))
        qtbot.waitUntil(palette.isVisible)
    errors = []
    visited = []

    def use_menu():
        try:
            assert palette.intent_menu.isVisible()
            visited.append(True)
            interact(palette.intent_menu)
        except Exception as error:
            errors.append(error)
        finally:
            palette.intent_menu.close()

    timer = QTimer(palette)
    timer.setSingleShot(True)
    timer.timeout.connect(use_menu)
    timer.start(0)
    if key is None:
        qtbot.mouseClick(palette.intent_button, Qt.MouseButton.LeftButton)
    else:
        qtbot.keyClick(palette.intent_button, key)
    timer.stop()
    assert visited, "The native intent menu did not open"
    if errors:
        raise errors[0]


def test_palette_picker_uses_compact_controls_and_native_menu(qtbot):
    panel, palette = _open_palette(qtbot)

    assert panel.creation_intent_combo.height() == panel.BTN_HEIGHT
    assert palette.intent_button.height() == panel.BTN_HEIGHT
    assert palette.intent_button.menu() is palette.intent_menu
    assert not palette.intent_button.isCheckable()
    assert palette.intent_button.popupMode() == QToolButton.ToolButtonPopupMode.InstantPopup
    assert palette.intent_button.toolTip()
    assert panel.width() == panel.BTN_WIDTH_L + panel.PANEL_WIDTH_EXTRA

    edit_modes = ("universal", "select", "move", "resize", "relation", "navigate")
    shape_modes = ("create", "create_ellipse", "create_polygon", "create_lasso")
    assert tuple(modes for _host, modes in palette._mode_rows) == (
        edit_modes, shape_modes
    )
    # The palette shows the whole set at once, whatever the panel has folded.
    assert not panel.tool_preferences.expanded
    assert all(palette.buttons[mode].isVisible() for mode in (*edit_modes, *shape_modes))
    assert all(host.isVisible() for host, _modes in palette._mode_rows)
    for row_host, modes in palette._mode_rows:
        row = row_host.layout()
        assert row.spacing() == 4
        assert tuple(row.itemAt(index).widget() for index in range(len(modes))) == (
            tuple(palette.buttons[mode] for mode in modes)
        )
        assert all(palette.buttons[mode].width() == palette.BUTTON_SIZE for mode in modes)
        visible_buttons = [
            palette.buttons[mode] for mode in modes if palette.buttons[mode].isVisible()
        ]
        assert len(visible_buttons) == len(modes)
        assert len({button.y() for button in visible_buttons}) == 1
        for left, right in zip(visible_buttons, visible_buttons[1:]):
            assert left.geometry().right() < right.geometry().left()
            assert right.x() - (left.x() + left.width()) == row.spacing()


def test_palette_repeated_mouse_choices_activate_each_intent_once(qtbot):
    panel, palette = _open_palette(qtbot)
    requests = []
    panel.mode_changed.connect(requests.append)

    for intent in (*CreationIntent, *CreationIntent):
        assert panel.activate_mode("select")
        requests.clear()
        action = panel.creation_intent_actions[intent]

        def choose(menu):
            qtbot.mouseClick(
                menu, Qt.MouseButton.LeftButton,
                pos=menu.actionGeometry(action).center(),
            )
            assert not menu.isVisible()

        _use_intent_menu(qtbot, palette, choose)
        assert panel.current_creation_spec().intent is intent
        assert requests == [panel.current_creation_spec().mode.value]
        assert action.isChecked()
        assert palette.intent_button.property("activeIntent") is True
        assert not palette.intent_menu.isVisible()


def test_palette_native_menu_cancel_and_keyboard_selection(qtbot):
    panel, palette = _open_palette(qtbot)
    for editing in (False, True):
        assert panel.activate_mode("select" if editing else "create")
        assert palette.intent_button.property("activeIntent") is not editing
        palette.intent_button.setFocus()
        _use_intent_menu(
            qtbot, palette,
            lambda menu: qtbot.keyClick(menu, Qt.Key.Key_Escape),
            key=Qt.Key.Key_Space,
        )
        assert not palette.intent_menu.isVisible()
        assert panel.current_creation_spec().intent is CreationIntent.ELEMENT
        assert palette.intent_button.property("activeIntent") is not editing

    action = panel.creation_intent_actions[CreationIntent.FEATURE_PIXEL]

    def choose_pixel(menu):
        actions = menu.actions()
        menu.setActiveAction(actions[actions.index(action) - 1])
        qtbot.keyClick(menu, Qt.Key.Key_Down)
        assert menu.activeAction() is action
        qtbot.keyClick(menu, Qt.Key.Key_Return)
        assert not menu.isVisible()

    _use_intent_menu(qtbot, palette, choose_pixel)
    assert panel.current_tool_preset().mode == "pick_pixel"
    assert palette.intent_button.property("activeIntent") is True
    # Keyboard routing remains available after the native child menu closes.
    qtbot.keyClick(palette, Qt.Key.Key_2, Qt.KeyboardModifier.AltModifier)
    assert panel.current_creation_spec().intent is CreationIntent.SELECTION_AREA


def test_palette_child_menu_escape_keeps_keyboard_route_available(qtbot):
    _panel, palette = _open_palette(qtbot)
    _use_intent_menu(
        qtbot, palette,
        lambda menu: qtbot.keyClick(menu, Qt.Key.Key_Escape),
    )
    assert not palette.intent_menu.isVisible()
    assert QApplication.activePopupWidget() is not palette.intent_menu
    # Native Qt may dismiss both nested menus. Reopen through the same
    # supported popup action before checking the next keyboard interaction.
    if not palette.isVisible():
        palette.popup(QPoint(20, 20))
        qtbot.waitUntil(palette.isVisible)
    focus = QApplication.focusWidget()
    assert QApplication.activePopupWidget() is palette
    assert focus is palette or (focus is not None and palette.isAncestorOf(focus))

    qtbot.keyClick(focus, Qt.Key.Key_Escape)
    assert not palette.isVisible()
    assert QApplication.activePopupWidget() is not palette


def test_palette_native_menu_outside_press_releases_popup(qtbot):
    panel, palette = _open_palette(qtbot)
    outside = QPoint(900, 700)

    def click_outside(menu):
        event = QMouseEvent(
            QEvent.Type.MouseButtonPress,
            QPointF(menu.mapFromGlobal(outside)), QPointF(outside),
            Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(menu, event)
        assert not menu.isVisible()

    _use_intent_menu(qtbot, palette, click_outside)
    assert QApplication.activePopupWidget() is not palette.intent_menu
    assert not palette.isVisible()
    assert QApplication.activePopupWidget() is not palette
    # Both popups were dismissed by one press; the palette can still reopen.
    palette.popup(QPoint(20, 20))
    qtbot.waitUntil(palette.isVisible)
    _use_intent_menu(qtbot, palette, lambda menu: qtbot.keyClick(menu, Qt.Key.Key_Escape))


def test_palette_wheel_accumulates_and_routes_from_intent_submenu(qtbot):
    panel, palette = _open_palette(qtbot)
    emitted = []
    panel.mode_changed.connect(emitted.append)

    partial = _wheel(-60)
    QApplication.sendEvent(palette.buttons["select"], partial)
    assert partial.isAccepted()
    assert panel.current_creation_spec().intent is CreationIntent.ELEMENT

    palette.intent_menu.popup(QPoint(40, 40))
    qtbot.waitUntil(palette.intent_menu.isVisible)
    complete = _wheel(-60)
    QApplication.sendEvent(palette.intent_menu, complete)
    assert complete.isAccepted()
    assert panel.current_creation_spec().intent is CreationIntent.SELECTION_AREA
    assert emitted[-1] == "create_selection_area"

    palette.intent_menu.close()
    palette.popup(QPoint(20, 20))
    qtbot.waitUntil(palette.isVisible)
    QApplication.sendEvent(palette.intent_button, _wheel(120))
    assert panel.current_creation_spec().intent is CreationIntent.ELEMENT

    QApplication.sendEvent(palette.intent_button, _wheel(-40, pixel=True))
    assert panel.current_creation_spec().intent is CreationIntent.SELECTION_AREA


def test_palette_wheel_skips_disabled_intents_and_respects_guard(qtbot):
    selectable_panel, selectable_palette = _open_palette(qtbot)
    selectable_panel.creation_intent_actions[CreationIntent.SELECTION_AREA].setEnabled(
        False
    )
    QApplication.sendEvent(selectable_palette, _wheel(-120))
    assert (
        selectable_panel.current_creation_spec().intent is CreationIntent.DATASET_AREA
    )

    panel, palette = _open_palette(qtbot, app_mode=SelectorMode.INDUSTRIAL)
    QApplication.sendEvent(palette, _wheel(-120))
    assert panel.current_creation_spec().intent is CreationIntent.SELECTION_AREA
    assert not panel.creation_intent_actions[CreationIntent.FEATURE_PIXEL].isEnabled()

    locked_panel, locked_palette = _open_palette(qtbot, guard=lambda: False)
    QApplication.sendEvent(locked_palette.buttons["create"], _wheel(-120))
    assert locked_panel.current_creation_spec().intent is CreationIntent.ELEMENT



def test_palette_wheel_changes_universal_creation_intent_without_switching_tool(qtbot):
    panel, palette = _open_palette(qtbot)
    assert panel.activate_mode("universal")
    QApplication.sendEvent(palette, _wheel(-120))
    assert panel.current_creation_spec().intent is CreationIntent.SELECTION_AREA
    assert panel.current_tool_preset().mode == "universal"


def test_wheel_remainder_does_not_cross_devices_or_popup_sessions(qtbot):
    panel, palette = _open_palette(qtbot)
    QApplication.sendEvent(palette, _wheel(-60))
    QApplication.sendEvent(palette, _wheel(-20, pixel=True))
    assert panel.current_creation_spec().intent is CreationIntent.ELEMENT
    QApplication.sendEvent(palette, _wheel(-20, pixel=True))
    assert panel.current_creation_spec().intent is CreationIntent.SELECTION_AREA
    QApplication.sendEvent(palette, _wheel(-60))
    palette.close()
    palette.popup(QPoint(20, 20))
    QApplication.sendEvent(palette, _wheel(-60))
    assert panel.current_creation_spec().intent is CreationIntent.SELECTION_AREA


def test_toolbar_dropdown_repeated_clicks_and_same_item_reactivate_creation(qtbot):
    panel = ToolsPanel(settings_manager=_SettingsManager())
    scroll = QScrollArea()
    qtbot.addWidget(scroll)
    scroll.setWidget(panel)
    scroll.setWidgetResizable(True)
    scroll.resize(240, 700)
    scroll.show()
    qtbot.waitExposed(scroll)
    combo = panel.creation_intent_combo
    scroll.ensureWidgetVisible(combo)
    requests = []
    panel.mode_changed.connect(requests.append)

    for intent in (*CreationIntent, *CreationIntent):
        assert panel.activate_mode("select")
        requests.clear()
        qtbot.mouseMove(combo, combo.rect().center())
        qtbot.mouseClick(combo, Qt.MouseButton.LeftButton)
        view = combo.view()
        qtbot.waitUntil(view.isVisible)
        row = combo.findData(intent.value)
        index = view.model().index(row, 0)
        assert index.flags() & Qt.ItemFlag.ItemIsEnabled
        view.scrollTo(index)
        qtbot.mouseMove(view.viewport(), view.visualRect(index).center())
        qtbot.mouseClick(
            view.viewport(), Qt.MouseButton.LeftButton,
            pos=view.visualRect(index).center(),
        )
        qtbot.waitUntil(lambda: not view.isVisible(), timeout=1000)
        assert combo.currentData() == intent.value
        assert panel.current_creation_spec().intent is intent
        assert requests == [panel.current_creation_spec().mode.value]


def test_palette_wheel_is_consumed_before_a_parent_canvas_can_zoom(qtbot):
    class _CanvasWheelSpy(QWidget):
        def __init__(self):
            super().__init__()
            self.wheel_events = 0

        def wheelEvent(self, event):
            self.wheel_events += 1
            event.accept()

    canvas = _CanvasWheelSpy()
    qtbot.addWidget(canvas)
    panel = ToolsPanel(settings_manager=_SettingsManager())
    qtbot.addWidget(panel)
    palette = panel.create_canvas_tool_palette(parent=canvas)
    palette.popup(QPoint(20, 20))
    qtbot.waitUntil(palette.isVisible)

    event = _wheel(-120)
    QApplication.sendEvent(palette.buttons["resize"], event)

    assert event.isAccepted()
    assert canvas.wheel_events == 0
