from __future__ import annotations

import logging

from PySide6.QtCore import QPointF, QRectF, Qt

from screen_selector.selector.application.creation_tools import (
    SHAPE_ELLIPSE,
    SHAPE_MAGNETIC_PATH,
    SHAPE_PATH,
    SHAPE_POLYGON,
    SHAPE_RECT,
    CreationIntent,
    creation_modes_for,
    learning_handoff_properties_for_creation_mode,
)
from screen_selector.selector.application.region_draft import (
    RegionDraft,
    RegionDraftSource,
    finalize_region_draft,
)
from screen_selector.shared.enums import InteractionMode
from screen_selector.selector.domain.models import ElementType


from screen_selector.selector.ui.canvas.interaction.magnetic_lasso import (
    MagneticLassoPathUnavailable,
    MagneticLassoSession,
    options_for_controller,
    report_magnetic_lasso_status,
    resolve_magnetic_lasso_input,
)
from screen_selector.selector.ui.canvas.interaction.creation_support import (
    current_region_draft_owner,
    region_draft_context_for_controller,
)
from screen_selector.selector.ui.canvas.elements.lifecycle_helpers import (
    register_created_element,
)

logger = logging.getLogger(__name__)

ELEMENT_INTENTS = (
    CreationIntent.ELEMENT,
    CreationIntent.SELECTION_AREA,
    CreationIntent.DATASET_AREA,
    CreationIntent.ROI_DATASET_AREA,
)
RECT_OR_ELLIPSE_CREATE_MODES = creation_modes_for(
    intents=ELEMENT_INTENTS,
    shapes=(SHAPE_RECT, SHAPE_ELLIPSE),
)
POLYGON_CREATE_MODES = creation_modes_for(
    intents=ELEMENT_INTENTS,
    shapes=(SHAPE_POLYGON,),
)
LASSO_CREATE_MODES = creation_modes_for(
    intents=ELEMENT_INTENTS,
    shapes=(SHAPE_PATH,),
)
MAGNETIC_LASSO_CREATE_MODES = creation_modes_for(
    intents=ELEMENT_INTENTS,
    shapes=(SHAPE_MAGNETIC_PATH,),
)
CLOSED_AREA_LASSO_CREATE_MODES = creation_modes_for(
    intents=(
        CreationIntent.SELECTION_AREA,
        CreationIntent.DATASET_AREA,
        CreationIntent.ROI_DATASET_AREA,
    ),
    shapes=(SHAPE_PATH, SHAPE_MAGNETIC_PATH),
)
SELECTION_AREA_CREATE_MODES = creation_modes_for(
    intents=(CreationIntent.SELECTION_AREA,),
)
ELLIPSE_CREATE_MODES = creation_modes_for(
    intents=ELEMENT_INTENTS,
    shapes=(SHAPE_ELLIPSE,),
)


def _is_selection_area_mode(mode) -> bool:
    return mode in SELECTION_AREA_CREATE_MODES


def _is_ellipse_mode(mode) -> bool:
    return mode in ELLIPSE_CREATE_MODES


def _clear_region_draft(controller, shape_type: str | None = None) -> None:
    draft = getattr(controller, "region_draft", None)
    if draft is None:
        return
    if shape_type is None or draft.shape == shape_type:
        controller.region_draft = None


def handle_mouse_press(controller, event, mode) -> None:
    logger.debug("ElementController: Mouse Press, Mode: %s", mode)
    pos = controller.view.map_widget_to_canvas(event.position())

    if event.button() != Qt.MouseButton.LeftButton:
        return

    if mode in RECT_OR_ELLIPSE_CREATE_MODES:
        controller.is_creating_element = True
        controller.region_draft = RegionDraft.rect(
            region_draft_context_for_controller(controller, mode=mode),
            pos,
            current_point=pos,
        )
        return

    if mode in POLYGON_CREATE_MODES:
        if not controller.is_creating_polygon:
            controller.is_creating_polygon = True
            controller.region_draft = RegionDraft.polygon(
                region_draft_context_for_controller(controller, mode=mode)
            )
        _update_polygon_preview(controller, pos)
        if controller.region_draft.is_close_requested(min_points=3):
            controller.finish_polygon_creation(force_close=True)
            return
        controller.region_draft = controller.region_draft.add_point(pos)
        controller.canvas_controller.update_view()
        return

    if mode in LASSO_CREATE_MODES:
        controller.is_creating_lasso = True
        controller.region_draft = RegionDraft.path(
            region_draft_context_for_controller(controller, mode=mode),
            first_point=pos,
        )
        controller.canvas_controller.update_view()
        return

    if mode in MAGNETIC_LASSO_CREATE_MODES:
        if not controller.is_creating_lasso:
            resolved_input = resolve_magnetic_lasso_input(controller)
            if resolved_input is None:
                return
            controller.is_creating_lasso = True
            controller._magnetic_lasso_creation_mode = mode
            options = options_for_controller(controller)
            try:
                controller.magnetic_lasso_session = MagneticLassoSession.begin(
                    resolved_input.image,
                    pos,
                    options,
                    input_token=resolved_input.token,
                )
            except MagneticLassoPathUnavailable as exc:
                logger.warning(
                    "Magnetic lasso unavailable: %s",
                    exc.unavailable.code.value,
                )
                report_magnetic_lasso_status(controller, exc.unavailable)
                controller.is_creating_lasso = False
                controller._magnetic_lasso_creation_mode = None
                return
            controller.region_draft = RegionDraft.path(
                region_draft_context_for_controller(
                    controller,
                    mode=mode,
                    tool_options={
                        "width": options.width,
                        "contrast": options.contrast,
                        "frequency": options.frequency,
                    },
                    pixel_input_token=resolved_input.token,
                ),
                first_point=pos,
                source=RegionDraftSource.MAGNETIC_LASSO,
            )
            _sync_magnetic_lasso_preview(controller)
        else:
            session = getattr(controller, "magnetic_lasso_session", None)
            if session is not None:
                if not _magnetic_lasso_input_is_current(controller, session):
                    return
                session.commit_at(
                    pos,
                    close_radius=controller._get_close_snap_radius(),
                )
                _sync_magnetic_lasso_preview(controller)
                if session.close_requested:
                    controller.finish_magnetic_lasso_creation()
        controller.canvas_controller.update_view()
        return


def handle_mouse_move(controller, event, mode) -> None:
    pos = controller.view.map_widget_to_canvas(event.position())

    if (
        mode in RECT_OR_ELLIPSE_CREATE_MODES
        and controller.is_creating_element
        and event.buttons() & Qt.MouseButton.LeftButton
    ):
        controller.region_draft = controller.region_draft.update_rect(pos)
        controller.canvas_controller.update_view()
        return

    if mode in POLYGON_CREATE_MODES and controller.is_creating_polygon:
        _update_polygon_preview(controller, pos)
        controller.canvas_controller.update_view()
        return

    if (
        mode in LASSO_CREATE_MODES
        and controller.is_creating_lasso
        and (event.buttons() & Qt.MouseButton.LeftButton)
    ):
        _update_lasso_preview(controller, pos)
        controller.canvas_controller.update_view()
        return

    if mode in MAGNETIC_LASSO_CREATE_MODES and controller.is_creating_lasso:
        session = getattr(controller, "magnetic_lasso_session", None)
        if session is not None:
            if not _magnetic_lasso_input_is_current(controller, session):
                return
            session.update_preview(
                pos,
                close_radius=controller._get_close_snap_radius(),
            )
            _sync_magnetic_lasso_preview(controller)
            controller.canvas_controller.update_view()
        return


def handle_mouse_release(controller, event, mode) -> None:
    logger.debug("ElementController: Mouse Release, Mode: %s", mode)
    if event.button() != Qt.MouseButton.LeftButton:
        return
    pos = controller.view.map_widget_to_canvas(event.position())

    if mode in RECT_OR_ELLIPSE_CREATE_MODES and controller.is_creating_element:
        controller.region_draft = controller.region_draft.update_rect(pos)
        _finalize_rect_or_ellipse_creation(controller, mode)
    elif mode in LASSO_CREATE_MODES and controller.is_creating_lasso:
        _update_lasso_preview(controller, pos)
        _finalize_lasso_creation(controller, mode)
    elif mode in POLYGON_CREATE_MODES and controller.is_creating_polygon:
        controller.canvas_controller.update_view()
        return

    if mode in MAGNETIC_LASSO_CREATE_MODES and controller.is_creating_lasso:
        controller.canvas_controller.update_view()
        return

    controller.reset_state()
    controller.canvas_controller.update_view()


def _update_polygon_preview(controller, pos: QPointF) -> None:
    controller.region_draft = controller.region_draft.update_polygon_preview(
        pos,
        controller._get_close_snap_radius(),
    )


def _update_lasso_preview(controller, pos: QPointF) -> None:
    controller.region_draft = controller.region_draft.append_path_point(
        pos,
        controller._get_close_snap_radius(),
    )


def _finalize_rect_or_ellipse_creation(controller, mode) -> None:
    draft = getattr(controller, "region_draft", None)
    if draft is not None and draft.shape in {"rect", "ellipse"}:
        min_w, min_h = _get_min_size(controller)
        result = finalize_region_draft(
            draft,
            current_owner=current_region_draft_owner(controller),
            min_extent=min(min_w, min_h),
            min_area=float(min_w * min_h),
        )
        geometry = result.geometry
        if (
            result.accepted
            and geometry is not None
            and geometry.bounds.width >= min_w
            and geometry.bounds.height >= min_h
        ):
            bounds = geometry.bounds
            rect = QRectF(bounds.left, bounds.top, bounds.width, bounds.height)
            is_area_mode = _is_selection_area_mode(mode)
            history_before = _capture_project_history_before(controller)
            new_element = controller._finish_creating_element(
                rect,
                element_type=(
                    ElementType.SELECTION_AREA if is_area_mode else ElementType.GENERIC
                ),
                name_prefix="SelectionArea" if is_area_mode else "Element",
                properties=learning_handoff_properties_for_creation_mode(mode),
            )
            register_created_element(
                controller,
                new_element,
                geometry.kind.value,
                None,
                history_before=history_before,
            )
    controller.is_creating_element = False
    _clear_region_draft(controller, None)


def _finalize_lasso_creation(controller, mode) -> None:
    draft = getattr(controller, "region_draft", None)
    if draft is None or draft.shape != "path":
        draft = None
    point_count = len(draft.points) if draft is not None else 0
    if point_count < 2:
        logger.debug(
            "ElementController: path draft has too few points; creation cancelled."
        )
        controller.is_creating_lasso = False
        _clear_region_draft(controller, "path")
        return
    if mode in CLOSED_AREA_LASSO_CREATE_MODES or draft.close_requested:
        draft = draft.close_explicitly()
        controller.region_draft = draft
    min_w, min_h = _get_min_size(controller)
    result = finalize_region_draft(
        draft,
        current_owner=current_region_draft_owner(
            controller,
            pixel_input_token=getattr(
                getattr(controller, "magnetic_lasso_session", None),
                "input_token",
                None,
            ),
        ),
        min_extent=min(min_w, min_h),
        min_area=float(min_w * min_h),
    )
    geometry = result.geometry
    if not result.accepted or geometry is None:
        logger.debug(
            "ElementController: region draft rejected: %s",
            [issue.code.value for issue in result.issues],
        )
        controller.is_creating_lasso = False
        _clear_region_draft(controller, "path")
        return
    bounds = geometry.bounds
    rect = QRectF(bounds.left, bounds.top, bounds.width, bounds.height)
    is_area_mode = _is_selection_area_mode(mode)
    history_before = _capture_project_history_before(controller)
    new_element = controller._finish_creating_element(
        rect,
        element_type=(
            ElementType.SELECTION_AREA if is_area_mode else ElementType.GENERIC
        ),
        name_prefix="SelectionArea" if is_area_mode else "Element",
        properties=learning_handoff_properties_for_creation_mode(mode),
    )
    register_created_element(
        controller,
        new_element,
        "path" if geometry.kind.value == "polyline" else "polygon",
        list(geometry.points),
        history_before=history_before,
    )
    controller.is_creating_lasso = False
    _clear_region_draft(controller, "path")


def _sync_magnetic_lasso_preview(controller) -> None:
    session = getattr(controller, "magnetic_lasso_session", None)
    if session is None:
        return
    draft = getattr(controller, "region_draft", None)
    if draft is None:
        return
    controller.region_draft = draft.with_magnetic_preview(
        points=session.points(),
        anchor_points=session.anchor_points,
        cursor_point=session.cursor_point,
        detection_radius=session.detection_radius,
        close_requested=session.close_requested,
        tool_options={
            "width": session.options.width,
            "contrast": session.options.contrast,
            "frequency": session.options.frequency,
        },
    )
    report_magnetic_lasso_status(controller, session.last_unavailable)


def finish_magnetic_lasso_creation(controller, *, confirmed: bool = False) -> bool:
    session = getattr(controller, "magnetic_lasso_session", None)
    if session is None or not controller.is_creating_lasso:
        return False
    if not _magnetic_lasso_input_is_current(controller, session):
        return False
    if session.last_unavailable is not None:
        report_magnetic_lasso_status(controller, session.last_unavailable)
        return False
    session.commit_preview()
    _sync_magnetic_lasso_preview(controller)
    if not confirmed:
        controller.canvas_controller.update_view()
        return True
    mode = getattr(
        controller,
        "_magnetic_lasso_creation_mode",
        InteractionMode.CREATE_MAGNETIC_LASSO,
    )
    _finalize_lasso_creation(controller, mode)
    controller.magnetic_lasso_session = None
    controller._magnetic_lasso_creation_mode = None
    controller.canvas_controller.update_view()
    return True


def cancel_magnetic_lasso_creation(controller) -> bool:
    session = getattr(controller, "magnetic_lasso_session", None)
    if session is None:
        return False
    if session.cancellation is not None:
        session.cancellation.cancel()
    controller.magnetic_lasso_session = None
    controller._magnetic_lasso_creation_mode = None
    controller.is_creating_lasso = False
    _clear_region_draft(controller, "path")
    controller.canvas_controller.update_view()
    return True


def undo_magnetic_lasso_anchor(controller) -> bool:
    session = getattr(controller, "magnetic_lasso_session", None)
    if session is None:
        return False
    if not _magnetic_lasso_input_is_current(controller, session):
        return False
    changed = session.undo_anchor(
        close_radius=controller._get_close_snap_radius(),
    )
    if changed:
        _sync_magnetic_lasso_preview(controller)
        controller.canvas_controller.update_view()
    return changed


def adjust_magnetic_lasso_width(controller, delta: int) -> bool:
    session = getattr(controller, "magnetic_lasso_session", None)
    if session is None:
        return False
    if not _magnetic_lasso_input_is_current(controller, session):
        return False
    session.adjust_width(
        delta,
        close_radius=controller._get_close_snap_radius(),
    )
    _sync_magnetic_lasso_preview(controller)
    controller.canvas_controller.update_view()
    return True


def refresh_magnetic_lasso_preview(controller) -> bool:
    session = getattr(controller, "magnetic_lasso_session", None)
    if session is None:
        return False
    if not _magnetic_lasso_input_is_current(controller, session):
        return False
    session.update_preview(
        session.cursor_point,
        close_radius=controller._get_close_snap_radius(),
        allow_auto_anchor=False,
    )
    _sync_magnetic_lasso_preview(controller)
    controller.canvas_controller.update_view()
    return True


def _magnetic_lasso_input_is_current(controller, session) -> bool:
    if (
        resolve_magnetic_lasso_input(
            controller,
            expected_token=getattr(session, "input_token", None),
        )
        is not None
    ):
        return True
    controller.cancel_magnetic_lasso_creation()
    return False


def _get_min_size(controller) -> tuple[int, int]:
    return controller.settings_accessor.get_min_size()


def _capture_project_history_before(controller):

    gateway = getattr(
        getattr(controller, "canvas_controller", None),
        "_project_mutation_gateway",
        lambda: None,
    )()

    if gateway is None:

        return None

    return gateway.begin_element_creation()
