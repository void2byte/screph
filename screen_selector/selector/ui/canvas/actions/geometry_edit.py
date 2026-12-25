"""Geometry edit.

The controller argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Iterable

from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.selection_subject import SelectionSubjectKind
from screen_selector.shared.selection_context import (
    SelectionContextChange,
    SelectionContextToken,
)
from screph_process.messages import QT_TRANSLATE_NOOP

if TYPE_CHECKING:
    from screen_selector.selector.ui.canvas.controller import CanvasController

import logging

logger = logging.getLogger("screen_selector.selector.ui.canvas.controller")

from screen_selector.selector.ui.canvas.actions.selection import _active_subject
from ui_common.interaction_policy import is_simplified_mode


def begin_geometry_edit(
    controller: CanvasController,
    element_id: str,
    *,
    related_element_ids: Iterable[str] = (),
) -> bool:
    normalized = str(element_id or "").strip()
    element = controller.elements_cache.get(normalized)
    if element is None:
        logger.error("Cannot begin geometry edit for missing element %s", normalized)
        return False
    related_elements: list[ScreenElement] = []
    seen_ids = {normalized}
    for raw_element_id in related_element_ids:
        related_id = str(raw_element_id or "").strip()
        if not related_id or related_id in seen_ids:
            continue
        related = controller.elements_cache.get(related_id)
        if related is None:
            logger.error(
                "Cannot begin related geometry edit for missing element %s",
                related_id,
            )
            return False
        seen_ids.add(related_id)
        related_elements.append(related)
    from screen_selector.selector.ui.canvas.interaction.frames.source_affinity import (
        require_geometry_source,
    )

    if not require_geometry_source(controller, (element, *related_elements)):
        return False
    pending = controller._geometry_edit_manager.session
    if pending is not None and pending.primary_element_id != normalized:
        controller.finalize_pending_geometry_edit(trigger="another_element_edit")
    controller._geometry_edit_manager.begin(
        element,
        original_context=controller.build_selection_context_token(normalized),
        related_elements=related_elements,
    )
    gateway = getattr(controller, "_project_mutation_gateway", lambda: None)()
    if gateway is not None:
        controller._geometry_project_history_before = dict(
            controller._geometry_edit_manager.session.snapshots
        )
    else:
        controller._geometry_project_history_before = None
    return True


def mark_geometry_edit_draft(controller: CanvasController, element_id: str) -> None:
    pending = controller._geometry_edit_manager.session
    if pending is None or pending.primary_element_id != str(element_id or ""):
        logger.error(
            "Geometry draft changed without a matching edit session element=%s",
            element_id,
        )
        return
    was_changed = pending.draft_changed
    if not controller._geometry_edit_manager.refresh_draft_changed(
        controller.elements_cache
    ):
        if was_changed:
            controller.element_geometry_edit_pending.emit(
                {"element_id": pending.primary_element_id, "pending": False}
            )
        logger.debug(
            "Geometry edit release has no geometry delta element=%s",
            pending.primary_element_id,
        )
        return
    first_change = not was_changed
    if first_change:
        controller.element_geometry_edit_pending.emit(
            {
                "element_id": pending.primary_element_id,
                "context": SelectionContextToken.from_value(
                    pending.original_context
                ).to_dict(),
            }
        )
        impacts = controller._current_geometry_context_impacts_for_elements(
            pending.snapshots
        )
        controller._geometry_edit_manager.set_context_impacts(impacts)
        logger.info(
            "Geometry edit impact snapshot element=%s impacts=%s",
            pending.primary_element_id,
            impacts,
        )


def finalize_pending_geometry_edit(
    controller: CanvasController,
    *,
    trigger: str,
    decision: object | None = None,
) -> bool:
    pending = controller._geometry_edit_manager.session
    if pending is None:
        return True
    if controller._finalizing_geometry_edit:
        return False
    was_pending = pending.draft_changed
    # A restored view can return geometry to its original boundary without a
    # final interactive edit signal. Ask only about the current, actual delta.
    if not controller._geometry_edit_manager.refresh_draft_changed(controller.elements_cache):
        controller._geometry_edit_manager.clear()
        controller._geometry_project_history_before = None
        if was_pending:
            controller.element_geometry_edit_pending.emit(
                {"element_id": pending.primary_element_id, "pending": False}
            )
        return True
    controller._finalizing_geometry_edit = True
    try:
        resolved = decision or controller._resolve_geometry_edit_decision(pending)
        if not bool(getattr(resolved, "commit", False)):
            restored = controller._geometry_edit_manager.rollback(
                controller.elements_cache
            )
            controller.update_view()
            controller.element_geometry_edit_pending.emit(
                {"element_id": pending.primary_element_id, "pending": False}
            )
            logger.info(
                "Geometry edit rolled back element=%s affected=%s trigger=%s",
                pending.primary_element_id,
                restored,
                trigger,
            )
            controller._geometry_project_history_before = None
            return False

        result = controller._geometry_edit_manager.commit(controller.elements_cache)
        if result is None or not result.changed_element_ids:
            controller._geometry_project_history_before = None
            controller.element_geometry_edit_pending.emit(
                {"element_id": pending.primary_element_id, "pending": False}
            )
            return True
        for element_id in result.changed_element_ids:
            controller._mark_selection_area_membership_stale_for_geometry_commit(
                element_id,
                reason=f"geometry_committed:{trigger}",
            )
        gateway = getattr(controller, "_project_mutation_gateway", lambda: None)()
        history_before = controller._geometry_project_history_before
        if (
            gateway is not None
            and isinstance(history_before, dict)
            and result.changed_element_ids
        ):
            from screen_selector.selector.application.geometry_edit_session import (
                ElementGeometrySnapshot,
            )

            after_geometry = {
                element_id: ElementGeometrySnapshot.capture(
                    controller.elements_cache[element_id]
                )
                for element_id in result.changed_element_ids
            }
            before_geometry = {
                element_id: history_before[element_id]
                for element_id in result.changed_element_ids
            }
            gateway.record_geometry_applied(
                before_geometry,
                after_geometry,
                label=QT_TRANSLATE_NOOP("HistoryEntry", "Изменить геометрию элемента"),
            )
        controller._geometry_project_history_before = None
        controller.data_manager.trigger_auto_save()
        marker = getattr(controller.main_window_logic, "mark_dirty", None)
        if callable(marker) and gateway is None:
            marker()
        current = controller.build_selection_context_token(result.primary_element_id)
        change = SelectionContextChange(
            reason="geometry_changed",
            previous=SelectionContextToken.from_value(result.original_context),
            current=current,
            affected_element_ids=result.changed_element_ids,
            refresh_targets=tuple(getattr(resolved, "refresh_targets", ()) or ()),
        )
        controller.element_geometry_committed.emit(change.to_dict())
        controller.element_geometry_edit_pending.emit(
            {"element_id": result.primary_element_id, "pending": False}
        )
        logger.info(
            "Geometry edit committed element=%s revision=%s affected=%s refresh=%s trigger=%s",
            result.primary_element_id,
            current.geometry_revision,
            result.changed_element_ids,
            change.refresh_targets,
            trigger,
        )
        return True
    finally:
        controller._finalizing_geometry_edit = False


def resolve_geometry_edit_decision(controller: CanvasController, pending):
    from screen_selector.cv.context_settings import CVSelectionContextSettings
    from screen_selector.geometry_change_settings import (
        geometry_change_confirmation_enabled,
        geometry_change_refresh_defaults,
    )
    from screen_selector.selector.ui.dialogs.geometry_change_dialog import (
        TARGET_CV,
        TARGET_MODE_WORKSPACES,
        TARGET_VIDEO_CV,
        GeometryChangeDecision,
        ask_geometry_change_decision,
    )

    settings = CVSelectionContextSettings.load(
        getattr(controller.main_window_logic, "settings_manager", None)
    )
    if (
        settings.geometry_commit_policy == "refresh_current"
        or is_simplified_mode(getattr(controller.main_window_logic, "settings_manager", None))
    ):
        return GeometryChangeDecision(
            commit=True,
            refresh_targets=(TARGET_CV, TARGET_VIDEO_CV, TARGET_MODE_WORKSPACES),
        )
    if settings.geometry_commit_policy == "mark_stale":
        return GeometryChangeDecision(commit=True)
    element = controller.elements_cache.get(pending.primary_element_id)
    name = str(getattr(element, "name", "") or pending.primary_element_id)
    captured_impacts = dict(getattr(pending, "context_impacts", {}) or {})
    live_impacts = controller._current_geometry_context_impacts_for_elements(
        pending.snapshots
    )
    impacts = captured_impacts or live_impacts
    targets = (TARGET_CV, TARGET_VIDEO_CV, TARGET_MODE_WORKSPACES)
    impacts = {target: bool(impacts.get(target, False)) for target in targets}
    selected = str(
        _active_subject(controller).id
        if _active_subject(controller).kind == SelectionSubjectKind.ELEMENT
        else ""
    )
    logger.info(
        "Geometry edit decision context element=%s selected=%s captured=%s live=%s resolved=%s",
        pending.primary_element_id,
        selected,
        captured_impacts,
        live_impacts,
        impacts,
    )
    if not any(impacts.values()):
        logger.info(
            "Geometry edit has no refreshable CV context; committing without prompt element=%s",
            pending.primary_element_id,
        )
        return GeometryChangeDecision(commit=True)
    settings_manager = getattr(controller.main_window_logic, "settings_manager", None)
    if not geometry_change_confirmation_enabled(settings_manager):
        # The configured actions are the decision; the dialog is an opt-in review.
        configured = geometry_change_refresh_defaults(settings_manager)
        refresh_targets = tuple(
            target for target in targets if impacts[target] and configured.get(target, False)
        )
        logger.info(
            "Geometry edit applies configured actions without confirmation element=%s refresh=%s",
            pending.primary_element_id,
            refresh_targets,
        )
        return GeometryChangeDecision(commit=True, refresh_targets=refresh_targets)
    return ask_geometry_change_decision(
        controller.main_window_logic,
        element_name=name,
        impacts=impacts,
        settings_manager=settings_manager,
    )


def current_geometry_context_impacts(
    controller: CanvasController, element_id: str
) -> dict[str, bool]:
    panel = getattr(controller.main_window_logic, "cv_panel_widget", None)
    impact_builder = getattr(panel, "selection_context_impacts", None)
    if not callable(impact_builder):
        return {}
    try:
        return dict(impact_builder(str(element_id or "")) or {})
    except Exception:
        logger.exception(
            "Failed to inspect CV impacts for geometry edit element=%s",
            element_id,
        )
        return {}


def current_geometry_context_impacts_for_elements(
    controller: CanvasController,
    element_ids: Iterable[str],
) -> dict[str, bool]:
    combined: dict[str, bool] = {}
    for element_id in element_ids:
        for target, affected in controller._current_geometry_context_impacts(
            str(element_id)
        ).items():
            combined[str(target)] = combined.get(str(target), False) or bool(affected)
    return combined


def mark_selection_area_membership_stale_for_geometry_commit(
    controller: CanvasController,
    element_id: str,
    *,
    reason: str,
) -> None:
    element = controller.elements_cache.get(str(element_id or ""))
    if element is None:
        return
    controller.selection_area_service.mark_membership_stale_for_element(
        element.id,
        reason=reason,
    )
