"""History.

The controller argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication

from screen_selector.selector.domain.models import Edge, EdgeType

if TYPE_CHECKING:
    from ..info_panel_controller import InfoPanelController

import logging

logger = logging.getLogger(
    "screen_selector.selector.ui.info_panel.controllers.info_panel_controller"
)


def run_canvas_project_mutation(
    controller: InfoPanelController, operation, *, label: str
):
    canvas = getattr(controller.main_window, "canvas_controller", None)
    gateway = getattr(canvas, "_project_mutation_gateway", lambda: None)()
    if gateway is None:
        return operation()
    return gateway.run(operation, label=label)


def run_canvas_element_mutation(
    controller: InfoPanelController,
    element_ids,
    operation,
    *,
    label: str,
):
    canvas = getattr(controller.main_window, "canvas_controller", None)
    gateway = getattr(canvas, "_project_mutation_gateway", lambda: None)()
    if gateway is None:
        return operation()
    return gateway.run_element_mutation(element_ids, operation, label=label)


def run_canvas_edge_mutation(
    controller: InfoPanelController,
    edge: Edge | None,
    operation,
    *,
    label: str,
    target_edge_type: EdgeType | None = None,
):
    canvas = getattr(controller.main_window, "canvas_controller", None)
    gateway = getattr(canvas, "_project_mutation_gateway", lambda: None)()
    if gateway is None:
        return operation()
    if (
        isinstance(edge, Edge)
        and edge.edge_type != EdgeType.HIERARCHY
        and target_edge_type != EdgeType.HIERARCHY
    ):
        return gateway.run_mapping_item_mutation(
            "edges_map",
            edge.id,
            operation,
            label=label,
        )
    return gateway.run(operation, label=label)


def mark_dirty_for_legacy_host(controller: InfoPanelController) -> None:
    """Keep legacy hosts dirty without overriding project history clean state."""

    if controller.main_window is None:
        return
    if getattr(controller.main_window, "project_undo_service", None) is None:
        controller.main_window.mark_dirty()


def capture_canvas_project_history_boundary(controller: InfoPanelController):
    """Return ``(gateway, before_state)`` for legacy inspector mutations.

    A few inspector actions also touch artifact metadata and therefore
    cannot be expressed as a small CanvasController operation.  Capturing
    the canonical state at their shared boundary still gives them one
    project command while keeping selection/focus in local history.
    """
    main_window = getattr(controller, "main_window", None)
    canvas = getattr(main_window, "canvas_controller", None)
    gateway = getattr(canvas, "_project_mutation_gateway", lambda: None)()
    if gateway is None or canvas is None:
        return None, None, None
    return gateway, canvas, gateway.begin_checkpoint()


def capture_selection_area_membership_history_boundary(
    controller: InfoPanelController, preview
):
    """Capture the bounded participants named by one frozen membership plan."""

    main_window = getattr(controller, "main_window", None)
    canvas = getattr(main_window, "canvas_controller", None)
    gateway = getattr(canvas, "_project_mutation_gateway", lambda: None)()
    if gateway is None or canvas is None:
        return None, None, None
    return gateway, canvas, gateway.begin_selection_area_membership(preview)


def record_canvas_project_history_boundary(gateway, canvas, before, *, label: str):
    if gateway is None or canvas is None or before is None:
        return False
    try:
        return bool(
            gateway.record_checkpoint_applied(
                before,
                label=label,
            )
        )
    except Exception:
        logger.exception("Failed to record inspector mutation in project history")
        raise


def rollback_canvas_project_history_boundary(boundary) -> None:
    gateway, _canvas, before = boundary
    if gateway is None or before is None:
        return
    gateway.rollback_checkpoint(before)


def rollback_selection_area_membership_history_boundary(boundary) -> None:
    gateway, _canvas, before = boundary
    if gateway is None or before is None:
        return
    gateway.rollback_selection_area_membership(before)


def finalize_selection_area_project_mutation(
    controller: InfoPanelController,
    boundary,
    *,
    element_id: str | None,
    label: str,
    membership_delta: bool = False,
) -> bool:
    gateway, canvas, before = boundary
    if membership_delta:
        recorded = bool(
            gateway is not None
            and canvas is not None
            and before is not None
            and gateway.record_selection_area_membership_applied(
                before,
                label=label,
            )
        )
    else:
        recorded = record_canvas_project_history_boundary(
            gateway,
            canvas,
            before,
            label=label,
        )
    # Signals, view refresh and autosave are effects of the mutation, not
    # separate commands.  With a project gateway the command itself owns
    # dirty-state; legacy hosts keep the previous mark_dirty path.
    marker = getattr(controller, "_mark_selection_area_changed", None)
    if callable(marker):
        try:
            marker(
                element_id,
                mark_project_dirty=gateway is None,
            )
        except TypeError:
            # Compatibility for lightweight controller doubles and older
            # embedders that expose the legacy one-argument callback.
            marker(element_id)
    basket_updater = getattr(controller, "_update_selection_area_basket_ui", None)
    if callable(basket_updater):
        basket_updater()
    return recorded


def require_object_unlocked(
    controller: InfoPanelController,
    kind: str,
    object_id: str,
    operation: str,
) -> bool:
    canvas = getattr(controller.main_window, "canvas_controller", None)
    guard = getattr(canvas, "require_objects_unlocked", None)
    if not callable(guard):
        logger.error(
            "InfoPanelController: object lock guard is unavailable for %s.",
            operation,
        )
        return False
    allowed = bool(
        guard(
            [(kind, str(object_id or ""))],
            operation=operation,
        )
    )
    if allowed:
        return True
    status = getattr(controller.main_window, "update_status_bar", None)
    if callable(status):
        status(
            QCoreApplication.translate(
                "InfoPanelController", "Объект заблокирован: изменение отменено."
            )
        )
    return False
