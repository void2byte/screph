"""Marquee.

The controller argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication, QPointF, Qt

from screen_selector.selector.application.object_marquee import (
    ObjectMarqueeContextToken,
    ObjectMarqueePreview,
    ObjectMarqueeSession,
    SelectionBounds,
    SelectionCandidate,
)
from screen_selector.selector.domain.features import ImagePrimitiveFeature
from screen_selector.selector.domain.selection_subject import (
    SelectionSubject,
    SelectionSubjectKind,
)
from screen_selector.shared.enums import InteractionMode

from .selection import set_to_extend

if TYPE_CHECKING:
    from screen_selector.selector.ui.canvas.controller import CanvasController

import logging

logger = logging.getLogger("screen_selector.selector.ui.canvas.controller")


def selection_set_payload(controller: CanvasController) -> dict[str, list[str]]:
    return {
        "element_ids": controller._selection_state.ids(SelectionSubjectKind.ELEMENT),
        "feature_ids": controller._selection_state.ids(SelectionSubjectKind.FEATURE),
    }


def begin_object_marquee(
    controller: CanvasController, point: QPointF, modifiers: object
) -> bool:
    if (
        controller.mode not in {InteractionMode.SELECT, InteractionMode.UNIVERSAL}
        or controller._object_marquee_session is not None
    ):
        return False
    operation = "replace"
    try:
        if modifiers & Qt.KeyboardModifier.AltModifier:
            operation = "subtract"
        elif modifiers & Qt.KeyboardModifier.ShiftModifier:
            operation = "add"
    except TypeError:
        pass
    scale = max(0.1, float(getattr(controller.view, "scale_factor", 1.0) or 1.0))
    controller._object_marquee_session = ObjectMarqueeSession(
        start=(point.x(), point.y()),
        candidates=controller._object_marquee_candidates(),
        context_token=controller._object_marquee_context_token(),
        existing_selection=_set_before(controller, operation),
        operation=operation,
        activation_distance=4.0 / scale,
    )
    controller._object_marquee_view = controller.view
    controller._publish_object_marquee_preview(
        controller._object_marquee_session.preview
    )
    return True


def update_object_marquee(controller: CanvasController, point: QPointF) -> bool:
    session = controller._object_marquee_session
    if session is None:
        return False
    preview = session.update((point.x(), point.y()))
    controller._publish_object_marquee_preview(preview)
    controller._report_object_marquee_status(preview)
    return True


def finish_object_marquee(controller: CanvasController, point: QPointF) -> bool:
    session = controller._object_marquee_session
    if session is None:
        return False
    if not controller._object_marquee_session_is_current(session):
        return controller._reject_stale_object_marquee()
    preview = session.update((point.x(), point.y()))
    result = preview.result
    anchor = controller.selection_set_anchor
    if anchor not in result:
        anchor = result[-1] if result else SelectionSubject.none()
    changed = controller.set_selection_set(
        subjects=result,
        anchor=anchor,
        reason=f"object_marquee_{preview.operation}",
    )
    if not preview.active and preview.operation == "replace":
        controller.set_selection_subject(SelectionSubject.none())
        controller.element_selected_on_canvas.emit(None)
        controller.feature_selected_on_canvas.emit(None)
    controller._clear_object_marquee_session()
    controller._report_object_marquee_status(preview, finished=True)
    if not changed:
        controller.update_view()
    return True


def cancel_object_marquee(controller: CanvasController, *, reason: str = "") -> bool:
    if controller._object_marquee_session is None:
        return False
    logger.info("CanvasController: object marquee cancelled reason=%s", reason)
    controller._clear_object_marquee_session()
    controller.update_view()
    return True


def handle_object_marquee_key_event(controller: CanvasController, event) -> bool:
    from screen_selector.selector.ui.canvas.interaction.frames.translation import (
        cancel_selection_translation,
    )
    from screen_selector.selector.ui.canvas.interaction.frames.universal import (
        cancel_gesture,
    )

    if event.key() == Qt.Key.Key_Escape and cancel_gesture(controller):
        event.accept()
        return True
    if event.key() == Qt.Key.Key_Escape and cancel_selection_translation(controller):
        event.accept()
        return True
    if event.key() != Qt.Key.Key_Escape or not controller.object_marquee_active:
        return False
    controller.cancel_object_marquee(reason="escape")
    event.accept()
    return True


def object_marquee_candidates(
    controller: CanvasController,
) -> tuple[SelectionCandidate, ...]:
    result: list[SelectionCandidate] = []
    if controller._object_marquee_layer_selectable("annotations"):
        for element_id, element in controller.visible_elements_map().items():
            result.append(
                SelectionCandidate(
                    SelectionSubject.element(element_id),
                    SelectionBounds.from_points(
                        (element.x1, element.y1),
                        (element.x2, element.y2),
                    ),
                    element.geometry_v1,
                )
            )
    if controller._object_marquee_layer_selectable("features"):
        for feature_id, feature in controller.visible_features_map().items():
            bounds = controller._feature_selection_bounds(feature)
            if bounds is not None:
                geometry = getattr(feature, "geometry", None)
                result.append(
                    SelectionCandidate(
                        SelectionSubject.feature(feature_id),
                        bounds,
                        geometry.geometry_v1 if geometry is not None else None,
                    )
                )
    return tuple(result)


def object_marquee_context_token(
    controller: CanvasController,
) -> ObjectMarqueeContextToken:
    view = controller.view
    interaction_context = controller.interaction_context
    pane_id = str(
        getattr(interaction_context, "pane_id", "")
        or getattr(view, "pane_id", "")
        or "primary"
    )
    interaction_revision = int(
        getattr(interaction_context, "interaction_revision", 0) or 0
    )
    frame_getter = getattr(view, "current_presentation_frame", None)
    frame = frame_getter() if callable(frame_getter) else None
    return ObjectMarqueeContextToken(
        pane_id=pane_id,
        presentation_id=str(getattr(view, "presentation_id", "") or "source"),
        presentation_revision=int(getattr(frame, "content_revision", 0) or 0),
        material_revision=int(getattr(frame, "material_revision", 0) or 0),
        applied_pipeline_revision=int(
            getattr(frame, "applied_pipeline_revision", 0) or 0
        ),
        source_token=controller.geometry_source_revision_token(),
        source_revision=controller.source_revision,
        context_revision=controller.context_revision,
        project_generation=int(controller._project_generation),
        interaction_revision=interaction_revision,
    )


def object_marquee_session_is_current(
    controller: CanvasController,
    session: ObjectMarqueeSession,
) -> bool:
    return session.matches_current_state(
        context_token=controller._object_marquee_context_token(),
        candidates=controller._object_marquee_candidates(),
        existing_selection=_set_before(controller, session.operation),
    )


def _set_before(controller: CanvasController, operation: str) -> tuple[SelectionSubject, ...]:
    return set_to_extend(controller) if operation == "add" else controller.selection_set


def reject_stale_object_marquee(controller: CanvasController) -> bool:
    controller._clear_object_marquee_session()
    updater = getattr(controller.main_window_logic, "update_status_bar", None)
    if callable(updater):
        updater(
            QCoreApplication.translate(
                "CanvasController",
                "Рамочное выделение отменено: содержимое или контекст "
                "холста изменились.",
            )
        )
    logger.info("CanvasController: stale object marquee commit rejected")
    controller.update_view()
    return True


def select_all_objects(controller: CanvasController) -> bool:
    """Select what a marquee around the whole image would select."""
    subjects = tuple(
        candidate.subject for candidate in controller._object_marquee_candidates()
    )
    if not subjects:
        return False
    anchor = controller.selection_set_anchor
    controller.set_selection_set(
        subjects=subjects,
        anchor=anchor if anchor in subjects else subjects[-1],
        reason="select_all",
    )
    return True


def object_marquee_layer_selectable(
    controller: CanvasController, layer_id: str
) -> bool:
    try:
        from screen_selector.selector.ui.canvas.interaction.frames.picking import (
            layer_selectable,
        )

        return layer_selectable(controller, layer_id)
    except Exception:
        logger.exception("CanvasController: cannot inspect marquee layer: %s", layer_id)
        return False


def feature_selection_bounds(
    feature: ImagePrimitiveFeature,
) -> SelectionBounds | None:
    geometry = getattr(feature, "geometry", None)
    if geometry is not None:
        return SelectionBounds.from_points(
            (geometry.x, geometry.y),
            (geometry.x + geometry.w, geometry.y + geometry.h),
        )
    point = getattr(feature, "point", None) or getattr(
        feature,
        "target_point",
        None,
    )
    if point is not None:
        return SelectionBounds.from_points(
            (point.x, point.y),
            (point.x, point.y),
        )
    return None


def publish_object_marquee_preview(
    controller: CanvasController,
    preview: ObjectMarqueePreview,
) -> None:
    view = controller._object_marquee_view or controller.view
    setter = getattr(view, "set_object_marquee_overlay", None)
    if not callable(setter):
        return
    element_count = sum(
        subject.kind == SelectionSubjectKind.ELEMENT for subject in preview.result
    )
    feature_count = sum(
        subject.kind == SelectionSubjectKind.FEATURE for subject in preview.result
    )
    setter(
        {
            "enabled": bool(preview.active),
            "rect": preview.bounds.as_rect(),
            "operation": preview.operation,
            "count": len(preview.result),
            "element_count": element_count,
            "feature_count": feature_count,
            "source_count": preview.source_count,
            "candidate_count": preview.candidate_count,
            "exact_count": preview.exact_count,
            "evaluation_ms": preview.evaluation_duration_ns / 1_000_000.0,
            "matches": [candidate.bounds.as_rect() for candidate in preview.matched],
        }
    )
    if preview.active:
        controller.render_metrics.record(
            "object_marquee_preview",
            preview.evaluation_duration_ns,
            element_count=preview.source_count,
            item_count=preview.source_count,
            candidate_count=preview.candidate_count,
            evaluated_count=preview.exact_count,
        )


def clear_object_marquee_session(controller: CanvasController) -> None:
    view = controller._object_marquee_view or controller.view
    clearer = getattr(view, "clear_object_marquee_overlay", None)
    if callable(clearer):
        clearer()
    controller._object_marquee_session = None
    controller._object_marquee_view = None


def report_object_marquee_status(
    controller: CanvasController,
    preview: ObjectMarqueePreview,
    *,
    finished: bool = False,
) -> None:
    if not preview.active and not finished:
        return
    operation_label = {
        "replace": QCoreApplication.translate("CanvasController", "заменить"),
        "add": QCoreApplication.translate("CanvasController", "добавить"),
        "subtract": QCoreApplication.translate("CanvasController", "вычесть"),
    }[preview.operation]
    message = QCoreApplication.translate(
        "CanvasController", "Выделение: {count}, {operation}"
    ).format(
        count=QCoreApplication.translate(
            "CanvasController", "{total} (элементов: {elements}, признаков: {features})"
        ).format(
            total=len(preview.result),
            elements=sum(
                subject.kind == SelectionSubjectKind.ELEMENT
                for subject in preview.result
            ),
            features=sum(
                subject.kind == SelectionSubjectKind.FEATURE
                for subject in preview.result
            ),
        ),
        operation=operation_label,
    )
    updater = getattr(controller.main_window_logic, "update_status_bar", None)
    if callable(updater):
        updater(message)
    if finished:
        logger.info(
            "CanvasController: object marquee finished source=%s "
            "candidates=%s exact=%s evaluation_ms=%.3f profile=%s",
            preview.source_count,
            preview.candidate_count,
            preview.exact_count,
            preview.evaluation_duration_ns / 1_000_000.0,
            controller.render_metrics.scenario_summary(
                "object_marquee_preview",
                pane_count=1,
                element_count=preview.source_count,
            ),
        )
