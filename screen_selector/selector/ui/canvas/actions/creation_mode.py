"""Creation mode.

The controller argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication, Qt

from screen_selector.selector.application.creation_tools import (
    ELEMENT_CREATION_INTERACTION_MODES,
    SHAPE_MAGNETIC_PATH,
    creation_spec_for_mode,
)
from screen_selector.selector.application.mode_feature_profiles import (
    feature_interaction_mode_allowed,
    feature_kind_for_interaction_mode,
    feature_profile_for_owner,
)
from screen_selector.selector.application.mode_status_hints import mode_status_message
from screen_selector.shared.enums import InteractionMode

from screen_selector.selector.ui.canvas.interaction.magnetic_lasso import (
    MagneticLassoOptions,
)
from screen_selector.selector.ui.canvas.interaction.creation_support import (
    undo_polygon_vertex,
)

if TYPE_CHECKING:
    from screen_selector.selector.ui.canvas.controller import CanvasController

import logging

logger = logging.getLogger("screen_selector.selector.ui.canvas.controller")


def set_magnetic_lasso_options(
    controller: CanvasController,
    width: int,
    contrast: int,
    frequency: int,
) -> None:
    options = MagneticLassoOptions(
        width=width,
        contrast=contrast,
        frequency=frequency,
    )
    if options != controller._magnetic_lasso_options:
        controller._magnetic_lasso_options = options
        controller._magnetic_lasso_options_revision += 1


def magnetic_lasso_options(controller: CanvasController) -> MagneticLassoOptions:
    return controller._magnetic_lasso_options


def magnetic_lasso_active(controller: CanvasController) -> bool:
    active = controller._active_magnetic_lasso_controller()
    return bool(getattr(active, "magnetic_lasso_session", None) is not None)


def region_draft_state(controller: CanvasController) -> dict[str, object]:
    """Return the pane-local Apply/Cancel contract for the active draft."""

    from screen_selector.selector.application.region_draft import (
        completion_policy_for,
    )

    for controller_name in ("element_controller", "feature_controller"):
        child = getattr(controller, controller_name, None)
        draft = getattr(child, "region_draft", None)
        if draft is None:
            continue
        completion = completion_policy_for(draft)
        return {
            "draft_id": draft.draft_id,
            "draft_revision": draft.revision,
            "pane_id": draft.context.owner.pane_id,
            "target": draft.context.spec.purpose,
            "completion": completion.kind.value,
            "requires_confirmation": completion.requires_confirmation,
            "apply_available": True,
            "cancel_available": True,
        }
    return {
        "draft_id": "",
        "apply_available": False,
        "cancel_available": False,
    }


def apply_region_draft(controller: CanvasController) -> bool:
    """Apply an explicitly confirmable region through its owning controller."""

    if controller.magnetic_lasso_active():
        owner = controller._active_magnetic_lasso_controller()
        apply_magnetic = getattr(owner, "finish_magnetic_lasso_creation", None)
        return bool(callable(apply_magnetic) and apply_magnetic(confirmed=True))
    if getattr(controller.element_controller, "is_creating_polygon", False):
        created = controller.element_controller.finish_polygon_creation(
            force_close=True
        )
        controller.update_view()
        return created
    if getattr(controller.feature_controller, "is_creating_polygon", False):
        created = controller.feature_controller.finish_polygon_creation(
            force_close=True
        )
        controller.update_view()
        return created
    return False


def cancel_region_draft(controller: CanvasController) -> bool:
    """Cancel the active pane-owned draft without mutating project state."""

    cancelled = False
    for controller_name in ("element_controller", "feature_controller"):
        child = getattr(controller, controller_name, None)
        if getattr(child, "region_draft", None) is None:
            continue
        cancel_magnetic = getattr(child, "cancel_magnetic_lasso_creation", None)
        if getattr(child, "magnetic_lasso_session", None) is not None:
            cancelled = (
                bool(callable(cancel_magnetic) and cancel_magnetic()) or cancelled
            )
        else:
            child.reset_state()
            cancelled = True
    if cancelled:
        controller.selection_auto_pan.stop()
        session = getattr(controller, "interaction_session", None)
        if session is not None:
            session.finish_gesture(session.active_pane_id, kind="region_draft")
            # Drag-only figures still own a nonpersistent pointer lease.
            session.complete_gesture_if_idle(session.active_pane_id)
        controller.interaction_policy.sticky = False
        controller.interaction_policy.gesture_mode = None
        controller.interaction_policy.gesture_override = None
        controller._universal_creation_mode = None
        controller.update_view()
    return cancelled


def handle_region_draft_command(controller: CanvasController, command: str) -> bool:
    """Keep editing commands with the active draft until it is finished."""
    if controller.handle_magnetic_lasso_command(command):
        return True
    for child in (
        controller.element_controller,
        controller.feature_controller.creation,
    ):
        draft = child.region_draft
        if draft is None:
            continue
        if command == "cancel":
            controller.cancel_region_draft()
        elif command == "undo":
            if draft.shape == "polygon":
                undo_polygon_vertex(child)
            else:
                controller.cancel_region_draft()
        elif command == "finish" and draft.shape == "polygon":
            controller.apply_region_draft()
        else:
            return False
        return True
    return False


def handle_region_draft_key_event(controller: CanvasController, event) -> bool:
    if controller.handle_magnetic_lasso_key_event(event):
        return True
    command = {
        Qt.Key.Key_Return: "finish",
        Qt.Key.Key_Enter: "finish",
        Qt.Key.Key_Escape: "cancel",
        Qt.Key.Key_Delete: "undo",
        Qt.Key.Key_Backspace: "undo",
    }.get(event.key())
    if command is None or not controller.handle_region_draft_command(command):
        return False
    event.accept()
    return True


def handle_magnetic_lasso_command(controller: CanvasController, command: str) -> bool:
    active = controller._active_magnetic_lasso_controller()
    if active is None or getattr(active, "magnetic_lasso_session", None) is None:
        return False
    normalized = str(command or "").strip().lower()
    method_name = {
        "finish": "finish_magnetic_lasso_creation",
        "cancel": "cancel_magnetic_lasso_creation",
        "undo": "undo_magnetic_lasso_anchor",
        "widen": "widen_magnetic_lasso",
        "narrow": "narrow_magnetic_lasso",
    }.get(normalized, "")
    handler = getattr(active, method_name, None)
    if not callable(handler):
        return False
    if normalized == "finish":
        handler(confirmed=True)
    else:
        handler()
    controller.update_view()
    # While a magnetic path is active the command belongs to that path even
    # when, for example, there is no earlier anchor left to remove.  It must
    # never fall through to deletion of an already selected object.
    return True


def handle_magnetic_lasso_key_event(controller: CanvasController, event) -> bool:
    if not controller.magnetic_lasso_active():
        return False
    command = {
        Qt.Key.Key_Return: "finish",
        Qt.Key.Key_Enter: "finish",
        Qt.Key.Key_Escape: "cancel",
        Qt.Key.Key_Delete: "undo",
        Qt.Key.Key_Backspace: "undo",
        Qt.Key.Key_BracketRight: "widen",
        Qt.Key.Key_BracketLeft: "narrow",
    }.get(event.key())
    if not command:
        return False
    handled = controller.handle_magnetic_lasso_command(command)
    if handled:
        event.accept()
    return handled


def active_magnetic_lasso_controller(controller: CanvasController):
    from screen_selector.selector.ui.canvas.interaction.universal_creation import active_mode

    mode = active_mode(controller) or controller.mode
    if mode == InteractionMode.CREATE_FEATURE_MAGNETIC_LASSO:
        return controller.feature_controller
    creation_spec = creation_spec_for_mode(mode)
    if (
        mode in ELEMENT_CREATION_INTERACTION_MODES
        and creation_spec is not None
        and creation_spec.shape == SHAPE_MAGNETIC_PATH
    ):
        return controller.element_controller
    return None


def program_mode_transition_blocker(owner: CanvasController) -> str | None:
    """Observe in-progress authoring; a mode switch must not commit/cancel it."""
    if owner.input_binding.gesture_active or owner.object_marquee_active:
        return "canvas_gesture_active"
    if owner._geometry_edit_manager.session is not None:
        return "canvas_geometry_edit_pending"
    for controller in (owner.element_controller, owner.feature_controller):
        if (
            controller.region_draft is not None
            or controller.is_creating_polygon
            or controller.is_creating_lasso
            or bool(getattr(controller, "is_creating_element", False))
            or bool(getattr(controller, "is_creating_feature", False))
        ):
            return "canvas_creation_active"
    edge = owner.edge_controller
    if edge.is_dragging_edge or edge.relation_pending or edge.dragging_marker_info is not None:
        return "canvas_relation_active"
    return None


def set_mode(controller: CanvasController, new_mode_str: str):
    from screen_selector.selector.ui.canvas.interaction.frames.translation import (
        cancel_selection_translation,
    )
    from screen_selector.selector.ui.canvas.interaction.frames.universal import (
        cancel_gesture,
    )

    cancel_gesture(controller)
    cancel_selection_translation(controller)
    controller.clear_pointer_hover()
    controller._universal_create_over = False
    logger.debug(f"CanvasController: Attempt to set mode: {new_mode_str}")

    try:
        mode_enum_member = InteractionMode[new_mode_str.upper()]
    except KeyError:
        logger.error(
            f"CanvasController: Unknown mode '{new_mode_str}'. Keeping the current mode: {controller.mode.name if isinstance(controller.mode, InteractionMode) else controller.mode}"
        )
        return

    feature_kind = feature_kind_for_interaction_mode(mode_enum_member)
    if feature_kind and not feature_interaction_mode_allowed(
        controller.main_window_logic,
        mode_enum_member,
        context="CanvasController.set_mode",
    ):
        profile = feature_profile_for_owner(
            controller.main_window_logic,
            context="CanvasController.set_mode.profile",
        )
        message = QCoreApplication.translate(
            "CanvasController",
            "Режим признака '{mode}' недоступен для режима селектора "
            "'{selector_mode}'.",
        ).format(
            mode=mode_enum_member.value,
            selector_mode=profile.mode.value,
        )
        logger.error(
            "CanvasController: feature mode blocked by selector mode "
            "profile mode=%s feature_kind=%s selector_mode=%s",
            mode_enum_member.value,
            feature_kind,
            profile.mode.value,
        )
        if controller.main_window_logic and hasattr(
            controller.main_window_logic,
            "update_status_bar",
        ):
            controller.main_window_logic.update_status_bar(message)
        return

    if controller.mode == mode_enum_member:
        return

    controller.interaction_policy.reset()
    controller.finalize_pending_geometry_edit(trigger="tool_mode_changed")
    controller.cancel_object_marquee(reason="tool_mode_changed")
    controller.element_controller.reset_state()
    controller.edge_controller.reset_state()
    controller.feature_controller.reset_state()
    controller._universal_creation_mode = None
    controller.selection_auto_pan.stop()
    controller.mode = mode_enum_member
    controller._mode_revision += 1

    # Update the status bar through main_window_logic, passing the enum value
    if controller.main_window_logic and hasattr(
        controller.main_window_logic, "update_status_bar"
    ):
        controller.main_window_logic.update_status_bar(
            mode_status_message(controller.mode.value, click_create=controller.click_create)
        )
    else:
        logger.info(f"CanvasController: Mode set: {controller.mode.value}")

    controller.mode_changed.emit(
        controller.mode.value
    )  # Emit the signal about the mode change

    if controller.view:
        controller.view.set_custom_cursor(Qt.CursorShape.ArrowCursor)
        try:
            if controller.mode == InteractionMode.CREATE and hasattr(
                controller.view, "clear_cv_overlay"
            ):
                controller.view.clear_cv_overlay()
        except Exception:
            pass

    controller.update_view()
