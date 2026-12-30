"""Canvas-scoped quick tools without hit testing or interrupting a gesture."""

from PySide6.QtCore import QCoreApplication, QTimer
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QApplication

from .quick_commands import VIEW_COMMANDS, add_command_row


def can_switch_tool(controller, *, pointer_menu=False, report=True):
    session = controller.interaction_session
    lease = session.gesture_lease if session is not None else None
    busy = bool(lease and (not pointer_menu or lease.persistent))
    busy = busy or controller.input_binding.gesture_active
    busy = busy or controller.interaction_policy.pending is not None
    busy = busy or controller.interaction_policy.pan_point is not None
    # Menu opening can still hold a mouse button outside Canvas. The Canvas
    # lease and gesture state, rather than global button state, own this guard.
    busy = busy or any(
        getattr(controller, name, None) is not None
        for name in (
            "_selection_translation",
            "_selection_drag",
            "_universal_resize_target",
            "_object_marquee_session",
        )
    )
    busy = busy or any(
        getattr(child, "region_draft", None) is not None
        for child in (
            controller.element_controller,
            controller.feature_controller,
        )
    )
    busy = busy or bool(controller.edge_controller.relation_pending)
    if busy and report:
        owner = controller.main_window_logic
        message = QCoreApplication.translate(
            "CanvasQuickTools",
            "Завершите или отмените текущее действие перед выбором инструмента.",
        )
        show = getattr(owner, "update_status_bar", None)
        if callable(show):
            show(message)
    return not busy


def show_tool_palette(controller, global_pos=None, *, pointer_menu=False):
    if not can_switch_tool(controller, pointer_menu=pointer_menu):
        return False
    panel = getattr(controller.main_window_logic, "tools_panel", None)
    if panel is None:
        return False
    view = controller.view
    position = global_pos.toPoint() if hasattr(global_pos, "toPoint") else global_pos
    if position is None:
        position = QCursor.pos()
        if not view.rect().contains(view.mapFromGlobal(position)):
            position = view.mapToGlobal(view.rect().center())
    add_command_row(panel.show_canvas_tool_palette(position, parent=view), controller, VIEW_COMMANDS)
    return True


def handle_key(controller, event):
    view = controller.view
    scroll_area = getattr(controller.main_window_logic, "active_scroll_area", None)
    focus = QApplication.focusWidget()
    if not view.hasFocus() and not (
        scroll_area is not None
        and focus in (scroll_area, scroll_area.viewport())
    ):
        return False
    panel = getattr(controller.main_window_logic, "tools_panel", None)
    if panel is None:
        return False
    if panel.shortcut_service.matches("canvas.palette.open", event):
        event.accept()
        if not event.isAutoRepeat():
            show_tool_palette(controller)
        return True
    if panel.shortcut_service.matches("canvas.agent.voice_task", event) and panel.agent_voice_task_btn.isEnabled():
        event.accept()
        if not event.isAutoRepeat():
            panel.agent_voice_task_requested.emit()
        return True
    from screen_selector.selector.ui.tools.panel_components.shortcuts import handle_key as handle_panel_key
    return handle_panel_key(panel, event)


def add_quick_tool_action(menu, controller):
    if getattr(controller.main_window_logic, "tools_panel", None) is None:
        return
    add_command_row(menu, controller, before=next(iter(menu.actions()), None))
    action = menu.addAction(
        QCoreApplication.translate("CanvasQuickTools", "Быстрый выбор инструмента")
        + "\t" + controller.main_window_logic.tools_panel.shortcut_service.display("canvas.palette.open")
    )
    action.setObjectName("canvasQuickToolPalette")

    def open_after_menu():
        position = menu.pos()
        QTimer.singleShot(0, lambda: show_tool_palette(controller, position))

    action.triggered.connect(open_after_menu)
