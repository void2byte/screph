"""Frame shortcuts are active only in the focused Canvas, never in text inputs."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QApplication

from screen_selector.shared.enums import InteractionMode
from screen_selector.selector.ui.authoring.frames.attention import (
    isolate,
    next_attention,
)
from screen_selector.selector.ui.authoring.frames.clipboard import (
    copy_frames,
    pointer_anchor,
)
from screen_selector.selector.ui.authoring.frames.clipboard_dialog import (
    paste_at,
    duplicate_frames,
)
from screen_selector.selector.ui.authoring.frames.context import selected_frames
from screen_selector.selector.ui.authoring.frames.contour import edit_vertex, edited_contour
from screen_selector.selector.ui.authoring.frames.geometry import nudge
from screen_selector.selector.ui.authoring.frames.geometry_dialog import edit_geometry
from ui_common.keyboard_keys import command_key


def handle_key(controller, event):
    focus = QApplication.focusWidget()
    if focus is not controller.view:
        return False
    if controller.mode not in {
        InteractionMode.SELECT,
        InteractionMode.UNIVERSAL,
        InteractionMode.MOVE,
        InteractionMode.RESIZE,
    }:
        return False
    if (
        controller._selection_translation is not None
        or controller._universal_resize_target is not None
        or controller.edge_controller.relation_pending
    ):
        return False
    subjects = selected_frames(controller)
    key, modifiers = command_key(event), event.modifiers()
    if key == Qt.Key.Key_Escape and controller.frame_action_state.vertex_edit_subject is not None:
        controller.frame_action_state.vertex_edit_subject = None
        controller.view.clear_active_segment_line()
        controller.update_view()
    elif key == Qt.Key.Key_Escape and controller.frame_action_state.isolated:
        isolate(controller, ())
    elif (
        key == Qt.Key.Key_A
        and modifiers == Qt.KeyboardModifier.ControlModifier
        and controller.document_tool_handler is None  # Its "all" is not the objects.
    ):
        controller.select_all_objects()
    elif event.matches(QKeySequence.StandardKey.Copy) and subjects:
        copy_frames(controller, subjects)
    elif (
        event.matches(QKeySequence.StandardKey.Paste)
        and controller.frame_action_state.clipboard
    ):
        paste_at(controller, pointer_anchor(controller))
    elif (
        key == Qt.Key.Key_D
        and modifiers == Qt.KeyboardModifier.ControlModifier
        and subjects
    ):
        duplicate_frames(controller, subjects)
    elif (
        key == Qt.Key.Key_Return
        and modifiers == Qt.KeyboardModifier.AltModifier
        and subjects
    ):
        edit_geometry(controller, subjects)
    elif key == Qt.Key.Key_F7 and modifiers == Qt.KeyboardModifier.NoModifier:
        next_attention(controller)
    elif subjects:
        contour = edited_contour(controller, subjects)
        if contour and key in {Qt.Key.Key_G, Qt.Key.Key_Plus, Qt.Key.Key_Minus}:
            state = controller.frame_action_state
            if key == Qt.Key.Key_G:
                state.snap_to_grid = not state.snap_to_grid
            else:
                state.grid_size = max(
                    1, state.grid_size + (1 if key == Qt.Key.Key_Plus else -1)
                )
            controller.update_view()
        elif contour and key in {
            Qt.Key.Key_Tab,
            Qt.Key.Key_Backtab,
            Qt.Key.Key_Return,
            Qt.Key.Key_Delete,
        }:
            edit_vertex(
                controller,
                contour,
                {
                    Qt.Key.Key_Tab: "next",
                    Qt.Key.Key_Backtab: "previous",
                    Qt.Key.Key_Return: "insert",
                    Qt.Key.Key_Delete: "delete",
                }[key],
            )
        elif key in {
            Qt.Key.Key_Left,
            Qt.Key.Key_Right,
            Qt.Key.Key_Up,
            Qt.Key.Key_Down,
        } and not modifiers & (
            Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.MetaModifier
        ):
            step = (
                (
                    10
                    if modifiers & Qt.KeyboardModifier.ControlModifier
                    else 5 if modifiers & Qt.KeyboardModifier.ShiftModifier else 1
                )
                if contour
                else (10 if modifiers & Qt.KeyboardModifier.ShiftModifier else 1)
            )
            dx, dy = {
                Qt.Key.Key_Left: (-step, 0),
                Qt.Key.Key_Right: (step, 0),
                Qt.Key.Key_Up: (0, -step),
                Qt.Key.Key_Down: (0, step),
            }[key]
            if contour:
                edit_vertex(controller, contour, "move", dx=dx, dy=dy)
            else:
                nudge(controller, subjects, dx, dy)
        else:
            return False
    else:
        return False
    event.accept()
    return True
