from __future__ import annotations

import logging

from PySide6.QtCore import QCoreApplication, Qt

from screen_selector.selector.application.creation_tools import (
    ELEMENT_CREATION_INTERACTION_MODES,
    FEATURE_CREATION_INTERACTION_MODES,
    SHAPE_MAGNETIC_PATH,
    SHAPE_POLYGON,
    creation_spec_for_mode,
)
from screen_selector.selector.domain.canvas_image_history import image_display_key
from screen_selector.selector.domain.selection_subject import (
    SelectionSubject,
    SelectionSubjectKind,
)
from screen_selector.selector.ui.canvas.interaction.gesture_policy import effective_mode, uses_resize_handles
from screen_selector.selector.ui.canvas.interaction.quick_commands import VIEW_COMMANDS, add_command_row

from screen_selector.shared.enums import InteractionMode
from ui_common.agent_ui_hooks import add_message_action

logger = logging.getLogger(__name__)

SELECTION_MODES = {InteractionMode.SELECT, InteractionMode.UNIVERSAL}

FEATURE_MODES = FEATURE_CREATION_INTERACTION_MODES

FEATURE_EDIT_MODES = FEATURE_MODES | {
    InteractionMode.SELECT,
    InteractionMode.MOVE,
    InteractionMode.RESIZE,
}

ANNOTATION_CREATE_MODES = ELEMENT_CREATION_INTERACTION_MODES | {
    InteractionMode.RELATION,
}

ANNOTATION_EDIT_MODES = ANNOTATION_CREATE_MODES | {
    InteractionMode.MOVE,
    InteractionMode.RESIZE,
}


def _element_creation_uses_shape(mode: InteractionMode, shape: str) -> bool:
    spec = creation_spec_for_mode(mode)
    return bool(
        mode in ELEMENT_CREATION_INTERACTION_MODES
        and spec is not None
        and spec.shape == shape
    )


ELEMENT_CREATE_MODES = ELEMENT_CREATION_INTERACTION_MODES

ELEMENT_EDIT_MODES = ELEMENT_CREATE_MODES | {
    InteractionMode.SELECT,
    InteractionMode.MOVE,
    InteractionMode.RESIZE,
}
ELEMENT_DRAG_MODES = ELEMENT_CREATE_MODES | {
    InteractionMode.MOVE,
    InteractionMode.RESIZE,
}


def handle_mouse_press(controller, event) -> None:
    if (
        event.button() == Qt.MouseButton.RightButton
        and event.modifiers() == Qt.KeyboardModifier.ShiftModifier
    ):
        from .quick_tools import show_tool_palette

        show_tool_palette(controller, event.globalPosition(), pointer_menu=True)
        event.accept()
        return
    _stop_selection_auto_pan(controller)
    from screen_selector.selector.ui.canvas.interaction.frames.translation import (
        cancel_selection_translation,
    )

    cancel_selection_translation(controller)
    controller.current_mouse_pos = controller.view.map_widget_to_canvas(
        event.position()
    )

    if event.button() == Qt.MouseButton.RightButton:
        from screen_selector.selector.ui.canvas.interaction.frames.universal import (
            cancel_gesture,
        )

        if cancel_gesture(controller):
            return
        try:
            _show_canvas_context_menu(controller, event)
        except Exception:
            logger.exception("CanvasController: context menu routing failed.")
        controller.update_view()
        return

    if event.button() == Qt.MouseButton.LeftButton:
        if controller.edge_controller.relation_pending:
            controller.edge_controller.complete_relation_at(
                controller.current_mouse_pos
            )
            controller._update_cursor_shape(controller.current_mouse_pos)
            return
        locked_layer = _locked_layer_for_left_press(controller)
        if locked_layer:
            _report_locked_layer(controller, locked_layer)
            controller.update_view()
            return

        # An armed point-prompt tool must claim/promote the Canvas lease before
        # selection, marquee, or creation handlers can mutate interaction state.
        try:
            cv_panel = getattr(controller.main_window_logic, "cv_panel", None)
            if cv_panel is None:
                cv_panel = getattr(
                    controller.main_window_logic,
                    "cv_panel_widget",
                    None,
                )
            point_handler = getattr(
                cv_panel,
                "handle_armed_point_prompt_click",
                None,
            )
            if callable(point_handler) and _layer_visible(controller, "cv"):
                pos_canvas = controller.view.map_widget_to_canvas(event.position())
                if point_handler(int(pos_canvas.x()), int(pos_canvas.y())):
                    controller.update_view()
                    return
        except Exception:
            logger.exception("Canvas point-prompt preflight failed closed")
            return

        if controller.interaction_policy.claim_press(event):
            return

        try:
            modifiers = event.modifiers()
            if effective_mode(controller) in SELECTION_MODES and (
                modifiers & Qt.KeyboardModifier.ControlModifier
                or modifiers & Qt.KeyboardModifier.ShiftModifier
            ):
                operation = (
                    "toggle"
                    if modifiers & Qt.KeyboardModifier.ControlModifier
                    else "add"
                )
                modified = _modify_selection_set_subject_at_pos(
                    controller,
                    event,
                    operation=operation,
                )
                if modified or operation == "toggle":
                    controller.update_view()
                    return
        except Exception as e:
            logger.debug(
                "CanvasController: Ctrl+click error for SelectionSet: %s",
                e,
            )

        if uses_resize_handles(controller):
            from screen_selector.selector.ui.canvas.interaction.frames.resizing import (
                begin_resize,
            )

            if begin_resize(controller, event):
                return
            if effective_mode(controller) == InteractionMode.RESIZE:
                _select_subject_by_layer_order(controller, event)
                controller.update_view()
                return

        previous_selection = controller.selection_set
        render_revision_before_selection = controller.view.projection_state().render_revision
        if effective_mode(controller) in SELECTION_MODES and _select_subject_by_layer_order(
            controller, event
        ):
            if not event.modifiers() & (
                Qt.KeyboardModifier.ControlModifier
                | Qt.KeyboardModifier.ShiftModifier
                | Qt.KeyboardModifier.AltModifier
            ):
                controller.clear_selection_set(reason="canvas_plain_click")
            from screen_selector.selector.ui.canvas.interaction.frames.drag import (
                arm_selection_drag,
            )

            arm_selection_drag(controller, event, previous_selection)
            if controller.view.projection_state().render_revision <= render_revision_before_selection:
                # Repeated selection may not emit a signal; a stale projection
                # can also be rejected. Reuse only an actually accepted render.
                controller.update_view()
            else:
                # The synchronous selection owner already published the new
                # context. Arming drag only changes these two affordances.
                controller.view.frame_relation_handle.refresh(controller)
                controller.view.cursor_action_hint.refresh(controller)
            return

        if effective_mode(controller) == InteractionMode.MOVE:
            from screen_selector.selector.ui.canvas.interaction.frames.translation import (
                begin_selection_translation,
            )

            if begin_selection_translation(controller, controller.current_mouse_pos):
                controller.update_view()
                return

        try:
            if (
                controller.feature_controller
                and effective_mode(controller) in FEATURE_MODES
                and effective_mode(controller) != InteractionMode.SELECT
                and _layer_visible(controller, "features")
                and controller.feature_controller.handle_mouse_press(
                    event,
                    effective_mode(controller),
                )
            ):
                controller.update_view()
                return
        except Exception as e:
            logger.debug("CanvasController: Click error for FeatureController: %s", e)

        try:
            cv_panel = getattr(controller.main_window_logic, "cv_panel", None)
            if cv_panel is None:
                cv_panel = getattr(
                    controller.main_window_logic, "cv_panel_widget", None
                )
            if (
                cv_panel
                and _layer_visible(controller, "cv")
                and hasattr(cv_panel, "handle_canvas_click")
            ):
                pos_canvas = controller.view.map_widget_to_canvas(event.position())
                ctrl_pressed = bool(
                    event.modifiers() & Qt.KeyboardModifier.ControlModifier
                )
                if cv_panel.handle_canvas_click(
                    int(pos_canvas.x()),
                    int(pos_canvas.y()),
                    ctrl_pressed=ctrl_pressed,
                ):
                    logger.debug(
                        "CanvasController: Canvas click handled by CVPanel (pos=%s,%s, ctrl=%s)",
                        int(pos_canvas.x()),
                        int(pos_canvas.y()),
                        ctrl_pressed,
                    )
                    controller.update_view()
                    return
        except Exception as e:
            logger.debug("CanvasController: Click error for CVPanel: %s", e)

        if (
            effective_mode(controller) == InteractionMode.UNIVERSAL
            and event.modifiers() == Qt.KeyboardModifier.NoModifier
            and controller.interaction_policy.allow_background_create
        ):
            from . import universal_creation
            from .frames.picking import subjects_at_point

            if not subjects_at_point(controller, controller.current_mouse_pos) and universal_creation.start(controller, event):
                return

        if effective_mode(controller) in SELECTION_MODES:
            begin_marquee = getattr(controller, "begin_object_marquee", None)
            if callable(begin_marquee):
                pos_canvas = controller.view.map_widget_to_canvas(event.position())
                if begin_marquee(pos_canvas, event.modifiers()):
                    controller.update_view()
                    return

    if (
        effective_mode(controller) == InteractionMode.RELATION
        and controller.edge_controller.handle_mouse_press(event, effective_mode(controller))
    ):
        controller.main_window_logic.ui_manager.auto_finalize_if_pending()
        controller.update_view()
        return

    if (
        effective_mode(controller) in ELEMENT_CREATE_MODES
        and effective_mode(controller) != InteractionMode.SELECT
        and controller.element_controller
        and _layer_visible(controller, "annotations")
    ):
        if effective_mode(controller) in ELEMENT_CREATE_MODES:
            controller.main_window_logic.ui_manager.auto_finalize_if_pending()
        controller.element_controller.handle_mouse_press(event, effective_mode(controller))
    elif effective_mode(controller) not in SELECTION_MODES | {InteractionMode.RELATION}:
        logger.warning(
            "CanvasController: Mouse Press in mode %s was not handled by ElementController.",
            effective_mode(controller).name,
        )

    controller.update_view()


def handle_mouse_move(controller, event) -> None:
    controller._frame_modifiers = event.modifiers()
    controller.current_mouse_pos = controller.view.map_widget_to_canvas(
        event.position()
    )

    if controller._universal_creation_mode is not None:
        from .universal_creation import move

        if move(controller, event):
            _update_selection_auto_pan(controller, event)
            return

    if uses_resize_handles(controller):
        if controller.edge_controller.relation_pending:
            controller.edge_controller.handle_mouse_move(event, effective_mode(controller))
            controller._update_cursor_shape(controller.current_mouse_pos)
            return
        from screen_selector.selector.ui.canvas.interaction.frames.resizing import (
            update_resize,
        )

        if update_resize(controller, event):
            _update_selection_auto_pan(controller, event)
            return

    from screen_selector.selector.ui.canvas.interaction.frames.translation import (
        cancel_selection_translation,
        update_selection_translation,
    )
    from screen_selector.selector.ui.canvas.interaction.frames.drag import (
        promote_selection_drag,
    )

    if (
        controller._selection_translation is not None
        and not event.buttons() & Qt.MouseButton.LeftButton
    ):
        cancel_selection_translation(controller)
        return
    pending_drag = promote_selection_drag(controller, event)
    if update_selection_translation(
        controller, controller.current_mouse_pos, event.modifiers()
    ):
        _update_selection_auto_pan(controller, event)
        return
    if pending_drag:
        return
    _update_hover_cursor(controller, event)

    update_marquee = getattr(controller, "update_object_marquee", None)
    if callable(update_marquee) and update_marquee(controller.current_mouse_pos):
        controller.update_view()
        return

    if event.buttons() != Qt.MouseButton.NoButton:
        locked_layer = _locked_layer_for_drag(controller)
        if locked_layer:
            _stop_selection_auto_pan(controller)
            _report_locked_layer(controller, locked_layer)
            controller.update_view()
            return

    try:
        if controller.feature_controller and (effective_mode(controller) in FEATURE_MODES):
            handled = controller.feature_controller.handle_mouse_move(
                event,
                effective_mode(controller),
            )
            _update_selection_auto_pan(controller, event)
            if handled or effective_mode(controller) in FEATURE_MODES:
                return
    except Exception as e:
        logger.debug("CanvasController: Move error for FeatureController: %s", e)

    try:
        cv_panel = getattr(controller.main_window_logic, "cv_panel", None)
        if cv_panel is None:
            cv_panel = getattr(controller.main_window_logic, "cv_panel_widget", None)
        if cv_panel and hasattr(cv_panel, "handle_canvas_hover"):
            pos_canvas = controller.view.map_widget_to_canvas(event.position())
            if cv_panel.handle_canvas_hover(int(pos_canvas.x()), int(pos_canvas.y())):
                logger.debug(
                    "CanvasController: Canvas hover handled by CVPanel (pos=%s,%s)",
                    int(pos_canvas.x()),
                    int(pos_canvas.y()),
                )
                controller.update_view()
    except Exception as e:
        logger.debug("CanvasController: Error while handling hover for CVPanel: %s", e)

    if (
        controller.edge_controller.is_dragging_edge
        or controller.edge_controller.temp_connection_possible
    ):
        _stop_selection_auto_pan(controller)
        controller.edge_controller.handle_mouse_move(event, effective_mode(controller))
        controller.update_view()
        return

    if effective_mode(controller) in ELEMENT_CREATE_MODES and controller.element_controller:
        controller.element_controller.handle_mouse_move(event, effective_mode(controller))
        _update_selection_auto_pan(controller, event)
        return

    _update_selection_auto_pan(controller, event)
    before = _hover_render_state(controller)
    _update_edge_hover(controller, event)
    _update_element_hover(controller, event)
    # The view follows the pointer itself (guides, fill reveal, inspection).
    # The published projection changes only with what is hovered.
    if _hover_render_state(controller) != before:
        controller.update_view()


def _hover_render_state(controller) -> tuple:
    """Everything a plain pointer move can change in the render projection."""
    renderer = getattr(controller.view, "edge_renderer", None)
    return (
        controller.hover_element_id,
        controller.hover_feature_id,
        controller._universal_resize_hover,
        getattr(renderer, "hovered_edge_id", None),
        getattr(renderer, "hovered_mid_edge_id", None),
    )


def handle_mouse_release(controller, event) -> None:
    if event.button() != Qt.MouseButton.LeftButton:
        return
    _stop_selection_auto_pan(controller)
    controller.current_mouse_pos = controller.view.map_widget_to_canvas(
        event.position()
    )

    if controller._universal_creation_mode is not None:
        from .universal_creation import release

        if release(controller, event):
            return

    from screen_selector.selector.ui.canvas.interaction.frames.translation import (
        finish_selection_translation,
    )

    pending_click = controller._selection_drag is not None
    controller._selection_drag = None
    if finish_selection_translation(controller):
        controller._update_cursor_shape(controller.current_mouse_pos)
        return

    if uses_resize_handles(controller):
        if controller.edge_controller.relation_pending:
            return  # Releasing the double click keeps the relation armed.
        from screen_selector.selector.ui.canvas.interaction.frames.resizing import (
            finish_resize,
        )

        if finish_resize(controller, event):
            controller._update_cursor_shape(controller.current_mouse_pos)
            controller.update_view()
            return

    finish_marquee = getattr(controller, "finish_object_marquee", None)
    if callable(finish_marquee) and finish_marquee(controller.current_mouse_pos):
        controller._update_cursor_shape(controller.current_mouse_pos)
        controller.update_view()
        return

    locked_layer = _locked_layer_for_drag(controller)
    if locked_layer:
        _report_locked_layer(controller, locked_layer)
        controller.update_view()
        return

    if controller.edge_controller.is_dragging_edge:
        controller.edge_controller.handle_mouse_release(event, effective_mode(controller))
        controller.update_view()
        return

    if controller.feature_controller and effective_mode(controller) in FEATURE_MODES:
        try:
            if controller.feature_controller.handle_mouse_release(
                event, effective_mode(controller)
            ):
                controller._update_cursor_shape(
                    controller.view.map_widget_to_canvas(event.position())
                )
                controller.update_view()
                return
        except Exception as e:
            logger.debug(
                "CanvasController: Release error for FeatureController: %s", e
            )

    if effective_mode(controller) in ELEMENT_CREATE_MODES and controller.element_controller:
        controller.element_controller.handle_mouse_release(event, effective_mode(controller))

    controller._update_cursor_shape(
        controller.view.map_widget_to_canvas(event.position())
    )
    # An armed click never applied a geometry preview, so the scene needs no
    # second render. Its relation affordance was hidden while the drag was
    # pending, though, and must be refreshed once that state is cleared.
    if pending_click:
        controller.view.frame_relation_handle.refresh(controller)
    else:
        controller.update_view()


def _update_selection_auto_pan(controller, event) -> None:
    auto_pan = getattr(controller, "selection_auto_pan", None)
    updater = getattr(auto_pan, "update_from_mouse_move", None)
    if callable(updater):
        updater(event)


def _stop_selection_auto_pan(controller) -> None:
    auto_pan = getattr(controller, "selection_auto_pan", None)
    stopper = getattr(auto_pan, "stop", None)
    if callable(stopper):
        stopper()


def handle_mouse_double_click(controller, event) -> None:
    if event.button() != Qt.MouseButton.LeftButton:
        return
    if controller._universal_creation_mode is not None:
        from .universal_creation import active_mode

        creation_mode = active_mode(controller)
        if creation_mode is not None:
            if (
                _element_creation_uses_shape(creation_mode, SHAPE_MAGNETIC_PATH)
                or creation_mode == InteractionMode.CREATE_FEATURE_MAGNETIC_LASSO
            ):
                controller.handle_magnetic_lasso_command("finish")
            elif creation_mode == InteractionMode.CREATE_FEATURE_POLYGON:
                controller.feature_controller.finish_polygon_creation()
            elif _element_creation_uses_shape(creation_mode, SHAPE_POLYGON):
                controller.element_controller.finish_polygon_creation()
            controller.update_view()
            return
    if effective_mode(controller) == InteractionMode.UNIVERSAL:
        from screen_selector.selector.ui.authoring.frames.contour import contour_editing_active

        if not contour_editing_active(controller):
            return
    pos = controller.view.map_widget_to_canvas(event.position())
    if (
        _element_creation_uses_shape(effective_mode(controller), SHAPE_MAGNETIC_PATH)
        or effective_mode(controller) == InteractionMode.CREATE_FEATURE_MAGNETIC_LASSO
    ):
        controller.handle_magnetic_lasso_command("finish")
        controller.update_view()
        return
    if (
        effective_mode(controller) == InteractionMode.CREATE_FEATURE_POLYGON
        and controller.feature_controller
    ):
        controller.feature_controller.finish_polygon_creation()
        controller.update_view()
        return

    if (
        _element_creation_uses_shape(effective_mode(controller), SHAPE_POLYGON)
        and controller.element_controller
    ):
        controller.element_controller.finish_polygon_creation()
        controller.update_view()
        return

    if uses_resize_handles(controller):
        # A double click must not leave a first-click resize/translation preview
        # alive while the contour command publishes its own single transaction.
        from screen_selector.selector.ui.canvas.interaction.frames.resizing import cancel_resize
        from screen_selector.selector.ui.canvas.interaction.frames.translation import cancel_selection_translation
        cancel_resize(controller)
        cancel_selection_translation(controller)
        from screen_selector.selector.ui.authoring.frames.contour import (
            edit_vertex,
            vertex_owner,
        )
        from screen_selector.selector.ui.authoring.frames.context import item_for
        from screen_selector.selector.ui.canvas.interaction.frames.geometry import (
            frame_geometry,
        )
        from screen_selector.selector.ui.canvas.interaction.frames.handles import (
            resize_handle_at_point,
        )

        subject = controller.selection_subject
        item = item_for(controller, subject)
        geometry = frame_geometry(item)
        if geometry is not None and geometry.points:
            owner = vertex_owner(controller, subject)
            handle = resize_handle_at_point(owner, item, pos)
            if isinstance(handle, tuple) and handle[0] == "vertex":
                owner.active_vertex_index = handle[1]
                edit_vertex(controller, subject, "delete")
            else:
                edit_vertex(controller, subject, "insert", point=pos)


def handle_mouse_wheel(controller, event) -> None:
    delta_y = event.angleDelta().y()
    if delta_y:
        # Like web maps: a notch is one eased zoom level, a touchpad zooms at once.
        controller.main_window_logic.smooth_wheel_zoom_at(event.position(), delta_y, event.pixelDelta().y())


def _update_edge_hover(controller, event) -> None:
    try:
        pos_canvas = controller.view.map_widget_to_canvas(event.position())
        hovered_marker = None
        if hasattr(controller.view, "edge_renderer"):
            hovered_marker = controller.view.edge_renderer.get_marker_at_pos(
                pos_canvas, scale_factor=controller.view.scale_factor,
            )
        if hovered_marker and hovered_marker.get("type") == "mid":
            controller.view.edge_renderer.set_hovered_mid_edge(
                hovered_marker.get("edge_id")
            )
        else:
            controller.view.edge_renderer.set_hovered_mid_edge(None)
        if hasattr(controller.view, "edge_renderer"):
            hit_width = controller._get_edge_hit_width_canvas()
            edge_info = controller.view.edge_renderer.get_edge_at_pos(
                pos_canvas,
                hit_width,
            )
            edge_id = edge_info.get("edge_id") if edge_info else None
            controller.view.edge_renderer.set_hovered_edge(edge_id)
    except Exception:
        logger.debug("Canvas edge hover update failed", exc_info=True)


def _update_element_hover(controller, event) -> None:
    try:
        if controller.interaction_policy.create_over or controller._universal_creation_mode is not None:
            from .frames.hover import set_hover_subject

            set_hover_subject(controller, None, publish=False)
            return
        if uses_resize_handles(controller):
            from screen_selector.selector.ui.canvas.interaction.frames.universal import (
                update_hover,
            )

            update_hover(controller, event, publish=False)
            return
        if effective_mode(controller) in {InteractionMode.SELECT, InteractionMode.RELATION}:
            from screen_selector.selector.ui.canvas.interaction.frames.hover import (
                update_pointer_hover,
            )

            update_pointer_hover(controller, event, publish=False)
            return
        from screen_selector.selector.ui.canvas.interaction.frames.hover import (
            update_pointer_hover,
        )

        update_pointer_hover(controller, event, publish=False)
    except Exception:
        logger.debug("Canvas element hover update failed", exc_info=True)


def _update_hover_cursor(controller, event) -> None:
    try:
        if event.buttons() != Qt.MouseButton.NoButton:
            return
        if not hasattr(controller, "_update_cursor_shape"):
            return
        if effective_mode(controller) == InteractionMode.RESIZE:
            from .frames.universal import update_hover

            update_hover(controller, event)
        else:
            controller._update_cursor_shape(controller.current_mouse_pos)
    except Exception:
        logger.exception("CanvasController: Error updating the hover cursor.")


def _modify_selection_set_subject_at_pos(
    controller,
    event,
    *,
    operation: str,
) -> bool:
    modify = getattr(
        controller,
        (
            "toggle_selection_set_subject"
            if operation == "toggle"
            else "add_selection_set_subject"
        ),
        None,
    )
    if not callable(modify):
        return False
    from screen_selector.selector.ui.canvas.interaction.frames.picking import (
        choose_at_point,
    )

    pos_canvas = controller.view.map_widget_to_canvas(event.position())
    subject = choose_at_point(controller, pos_canvas, objects_only=True)
    if subject is None:
        return False
    modify(
        subject_kind=subject.kind.value,
        subject_id=subject.id,
        reason=f"canvas_{operation}_click",
    )
    return True


def _select_measurement_at_pos(controller, event) -> bool:
    if effective_mode(controller) != InteractionMode.SELECT:
        return False
    if not _layer_visible(controller, "measurements"):
        return False
    finder = getattr(controller.view, "measurement_at_canvas_position", None)
    if not callable(finder):
        return False
    pos_canvas = controller.view.map_widget_to_canvas(event.position())
    measurement_id = str(finder(pos_canvas) or "")
    if not measurement_id:
        return False
    controller.set_selection_subject(SelectionSubject.measurement(measurement_id))
    return True


def _select_subject_by_layer_order(controller, event) -> bool:
    from screen_selector.selector.ui.canvas.interaction.frames.picking import (
        choose_at_point,
        select_subject,
    )

    pos = controller.view.map_widget_to_canvas(event.position())
    subject = choose_at_point(controller, pos, cycle=True)
    if subject is None:
        return False
    select_subject(controller, subject)
    return True


def _show_canvas_context_menu(controller, event) -> bool:
    from screen_selector.selector.ui.canvas.interaction.frames.picking import (
        subjects_at_point,
        select_subject,
    )

    pos_canvas = controller.view.map_widget_to_canvas(event.position())
    candidates = subjects_at_point(controller, pos_canvas)
    if not candidates:
        return _show_canvas_tool_palette(controller, event, pos_canvas)
    subject = controller.selection_subject
    if subject not in candidates or candidates[0].kind == SelectionSubjectKind.EDGE:
        subject = candidates[0]
    select_subject(controller, subject)
    if subject.kind == SelectionSubjectKind.EDGE:
        global_pos = (
            event.globalPosition() if hasattr(event, "globalPosition") else None
        )
        controller.edge_controller.show_edge_context_menu(subject.id, global_pos)
        return True
    if subject.kind in {SelectionSubjectKind.ELEMENT, SelectionSubjectKind.FEATURE}:
        return _show_unified_element_context_menu(controller, event, subject.id)
    return False


def _show_edge_context_menu_at_pos(controller, event, pos_canvas) -> bool:
    edge_controller = getattr(controller, "edge_controller", None)
    show_edge_menu = getattr(edge_controller, "show_edge_context_menu", None)
    if not callable(show_edge_menu):
        return False
    edge_id = _edge_id_at_pos(controller, pos_canvas)
    if not edge_id:
        return False
    global_pos = event.globalPosition() if hasattr(event, "globalPosition") else None
    _select_edge_for_context_menu(controller, edge_id)
    show_edge_menu(edge_id, global_pos)
    return True


def _edge_id_at_pos(controller, pos_canvas) -> str:
    renderer = getattr(controller.view, "edge_renderer", None)
    if renderer is None:
        return ""
    marker = renderer.get_marker_at_pos(pos_canvas, scale_factor=controller.view.scale_factor)
    edge_id = ""
    if marker and marker.get("type") == "mid":
        edge_id = str(marker.get("edge_id") or "")
    if not edge_id:
        edge_info = renderer.get_edge_at_pos(
            pos_canvas,
            controller._get_edge_hit_width_canvas(),
        )
        edge_id = str((edge_info or {}).get("edge_id") or "")
    return edge_id if edge_id in controller.edges_map else ""


def _measurement_at_pos(controller, pos_canvas) -> str:
    finder = getattr(controller.view, "measurement_at_canvas_position", None)
    return str(finder(pos_canvas) or "") if callable(finder) else ""


def _show_canvas_tool_palette(controller, event, pos_canvas) -> bool:
    if not _canvas_point_is_over_image(controller, pos_canvas):
        return False
    main_window = getattr(controller, "main_window_logic", None)
    tools_panel = getattr(main_window, "tools_panel", None)
    show_palette = getattr(tools_panel, "show_canvas_tool_palette", None)
    if not callable(show_palette):
        logger.error("CanvasController: canvas tool palette is unavailable.")
        return False
    global_pos = event.globalPosition() if hasattr(event, "globalPosition") else None
    palette = show_palette(global_pos, parent=controller.view)
    if palette is not None:
        from screen_selector.selector.ui.authoring.frames.menu import (
            add_background_actions,
        )

        add_command_row(palette, controller, VIEW_COMMANDS)
        palette.addSeparator()
        add_background_actions(palette, controller)
        add_message_action(palette, controller.view, [{
            "object_kind": "place", "image_key": image_display_key(controller.image_source),
            "x": int(pos_canvas.x()), "y": int(pos_canvas.y()),
        }])
        pieces = getattr(main_window, "frame_pieces_controller", None)
        if pieces is not None:
            # An image attached to the frame has its own commands where it is shown.
            pieces.add_menu_actions(palette, pos_canvas)
    return True


def _canvas_point_is_over_image(controller, pos_canvas) -> bool:
    if not _layer_visible(controller, "base"):
        return False
    surface = controller.view.raster_surface_state()
    if not surface.has_source:
        return False
    x = float(pos_canvas.x())
    y = float(pos_canvas.y())
    return 0.0 <= x < float(surface.width) and 0.0 <= y < float(surface.height)


def _show_unified_element_context_menu(
    controller,
    event,
    element_id: str,
) -> bool:
    if not element_id:
        return False
    show_menu = controller.subject_menu.show_menu
    global_pos = event.globalPosition() if hasattr(event, "globalPosition") else None
    if global_pos is None:
        logger.error(
            "CanvasController: context menu event has no global position "
            "for element %s.",
            element_id,
        )
        return False
    if hasattr(global_pos, "toPoint"):
        global_pos = global_pos.toPoint()
    logger.info(
        "CanvasController: opening unified element context menu element_id=%s",
        element_id,
    )
    selected = (
        [s.id for s in controller.selection_set]
        if controller.selection_subject in controller.selection_set
        else [element_id]
    )
    show_menu(element_id, selected, global_pos)
    return True


def _select_element_for_context_menu(controller, element_id: str) -> None:
    clean_id = str(element_id or "").strip()
    if not clean_id:
        return
    callback = getattr(controller, "_on_element_selected_from_controller", None)
    if callable(callback):
        callback(clean_id)
        return
    setter = getattr(controller, "set_selection_subject", None)
    if not callable(setter):
        raise RuntimeError("canvas_selection_subject_api_missing")
    setter(SelectionSubject.element(clean_id))


def _select_edge_for_context_menu(controller, edge_id: str) -> None:
    clean_id = str(edge_id or "").strip()
    if not clean_id:
        return
    setter = getattr(controller, "set_selection_subject", None)
    if not callable(setter):
        raise RuntimeError("canvas_selection_subject_api_missing")
    setter(SelectionSubject.edge(clean_id))


def _layer_locked(controller, layer_id: str) -> bool:
    try:
        return bool(controller.view.layer_locked(layer_id))
    except Exception:
        logger.exception("CanvasController: failed to read layer lock state.")
        return False


def _layer_visible(controller, layer_id: str) -> bool:
    try:
        return bool(controller.view.layer_visible(layer_id))
    except Exception:
        logger.exception("CanvasController: failed to read layer visibility state.")
        return False


def _locked_layer_for_left_press(controller) -> str:
    mode = effective_mode(controller)
    subject = getattr(controller, "selection_subject", SelectionSubject.none())
    if mode in FEATURE_MODES:
        return "features" if _layer_locked(controller, "features") else ""
    if (
        mode in {InteractionMode.MOVE, InteractionMode.RESIZE}
        and subject.kind == SelectionSubjectKind.FEATURE
    ):
        return "features" if _layer_locked(controller, "features") else ""
    if mode in ANNOTATION_CREATE_MODES:
        return "annotations" if _layer_locked(controller, "annotations") else ""
    if mode in {InteractionMode.MOVE, InteractionMode.RESIZE} and subject.kind in {
        SelectionSubjectKind.ELEMENT,
        SelectionSubjectKind.EDGE,
    }:
        return "annotations" if _layer_locked(controller, "annotations") else ""
    return ""


def _locked_layer_for_drag(controller) -> str:
    mode = getattr(controller, "_universal_creation_mode", None) or effective_mode(controller)
    subject = getattr(controller, "selection_subject", SelectionSubject.none())
    if mode in FEATURE_MODES:
        return "features" if _layer_locked(controller, "features") else ""
    if (
        mode in {InteractionMode.MOVE, InteractionMode.RESIZE}
        and subject.kind == SelectionSubjectKind.FEATURE
    ):
        return "features" if _layer_locked(controller, "features") else ""
    if mode in {InteractionMode.MOVE, InteractionMode.RESIZE} and subject.kind in {
        SelectionSubjectKind.ELEMENT,
        SelectionSubjectKind.EDGE,
    }:
        return "annotations" if _layer_locked(controller, "annotations") else ""
    if mode in ANNOTATION_CREATE_MODES:
        return "annotations" if _layer_locked(controller, "annotations") else ""
    return ""


def _report_locked_layer(controller, layer_id: str) -> None:
    layer_title = {
        "annotations": QCoreApplication.translate(
            "CanvasEvents",
            "Элементы и связи",
        ),
        "features": QCoreApplication.translate(
            "CanvasEvents",
            "Признаки",
        ),
    }.get(layer_id, layer_id)
    message = QCoreApplication.translate(
        "CanvasEvents",
        "Слой заблокирован: {layer}",
    ).format(layer=layer_title)
    logger.warning("CanvasController: layer is locked: %s", layer_id)
    main_window = getattr(controller, "main_window_logic", None)
    if main_window is not None and hasattr(main_window, "update_status_bar"):
        main_window.update_status_bar(message)
    elif main_window is not None and hasattr(main_window, "statusBar"):
        main_window.statusBar().showMessage(message, 3000)
