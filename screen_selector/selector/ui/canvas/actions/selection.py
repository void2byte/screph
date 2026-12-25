"""Selection.

The controller argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from screen_selector.selector.domain.selection_subject import (
    SelectionSubject,
    SelectionSubjectKind,
)

if TYPE_CHECKING:
    from screen_selector.selector.ui.canvas.controller import CanvasController

import logging

logger = logging.getLogger("screen_selector.selector.ui.canvas.controller")


def set_selection_set(
    controller: CanvasController,
    *,
    subjects: object = None,
    element_ids: list[str] | tuple[str, ...] | None = None,
    feature_ids: list[str] | tuple[str, ...] | None = None,
    anchor: SelectionSubject | None = None,
    reason: str = "",
) -> bool:
    if subjects is not None:
        next_subjects = controller._clean_selection_set_subjects(subjects)
    else:
        next_element_ids = controller._clean_selection_set_ids(
            element_ids,
            controller.elements_cache,
            "element",
        )
        next_feature_ids = controller._clean_selection_set_ids(
            feature_ids,
            controller.features_cache,
            "feature",
        )
        next_subjects = [SelectionSubject.element(value) for value in next_element_ids]
        next_subjects.extend(
            SelectionSubject.feature(value) for value in next_feature_ids
        )
    resolved_anchor = (
        anchor if anchor is not None else controller._selection_state.anchor
    )
    if not controller._selection_state.replace_selection_set(
        next_subjects,
        anchor=resolved_anchor,
    ):
        return False
    logger.info(
        "CanvasController: selection set updated reason=%s elements=%s features=%s",
        reason,
        controller._selection_state.ids(SelectionSubjectKind.ELEMENT),
        controller._selection_state.ids(SelectionSubjectKind.FEATURE),
    )
    controller._emit_selection_set_changed()
    controller.update_view()
    return True


def clear_selection_set(controller: CanvasController, *, reason: str = "") -> bool:
    return controller.set_selection_set(
        element_ids=[],
        feature_ids=[],
        reason=reason or "clear_selection_set",
    )


def toggle_selection_set_subject(
    controller: CanvasController,
    *,
    subject_kind: str,
    subject_id: str,
    reason: str = "",
) -> bool:
    subject = controller._selection_set_subject(subject_kind, subject_id)
    if subject is None:
        return False
    begun = set_to_extend(controller)
    if not controller.selection_set and begun and subject not in begun:
        return controller.set_selection_set(subjects=(*begun, subject), anchor=subject, reason=reason)
    if not controller._selection_state.toggle(subject):
        return False
    logger.info(
        "CanvasController: selection set toggled reason=%s subject=%s:%s",
        reason,
        subject.kind.value,
        subject.id,
    )
    controller._emit_selection_set_changed()
    controller.update_view()
    return True


def add_selection_set_subject(
    controller: CanvasController,
    *,
    subject_kind: str,
    subject_id: str,
    reason: str = "",
) -> bool:
    subject = controller._selection_set_subject(subject_kind, subject_id)
    if subject is None:
        return False
    changed = controller.set_selection_set(
        subjects=(*set_to_extend(controller), subject),
        anchor=subject,
        reason=reason or "selection_set_add",
    )
    return bool(changed)


def set_to_extend(controller: CanvasController) -> tuple[SelectionSubject, ...]:
    """A new set begins with the object of the last plain click: the person sees it selected."""
    active = controller.selection_subject
    if controller.selection_set or active.kind not in (SelectionSubjectKind.ELEMENT, SelectionSubjectKind.FEATURE):
        return controller.selection_set
    return (active,)


def selection_set_subject(
    controller: CanvasController,
    subject_kind: object,
    subject_id: object,
) -> SelectionSubject | None:
    kind = str(subject_kind or "").strip().lower()
    resolved_id = str(subject_id or "").strip()
    if kind not in {"element", "feature"} or not resolved_id:
        logger.warning(
            "CanvasController: invalid selection-set toggle kind=%s id=%s",
            subject_kind,
            subject_id,
        )
        return None
    if kind == "element":
        if resolved_id not in controller.elements_cache:
            logger.warning(
                "CanvasController: cannot toggle missing selection-set element: %s",
                resolved_id,
            )
            return None
        return SelectionSubject.element(resolved_id)
    elif resolved_id not in controller.features_cache:
        logger.warning(
            "CanvasController: cannot toggle missing selection-set feature: %s",
            resolved_id,
        )
        return None
    return SelectionSubject.feature(resolved_id)


def emit_selection_set_changed(controller: CanvasController) -> None:
    payload = controller.selection_set_payload()
    controller.selection_set_changed.emit(payload)


def prune_selection_set(
    controller: CanvasController,
    *,
    reason: str,
    exclude_hidden: bool = False,
) -> bool:
    def exists(subject: SelectionSubject) -> bool:
        source = (
            controller.elements_cache
            if subject.kind == SelectionSubjectKind.ELEMENT
            else controller.features_cache
        )
        if subject.id not in source:
            return False
        if not exclude_hidden:
            return True
        hidden = (
            controller.hidden_element_ids
            if subject.kind == SelectionSubjectKind.ELEMENT
            else controller.hidden_feature_ids
        )
        return subject.id not in hidden

    if not controller._selection_state.prune(exists):
        return False
    logger.info("CanvasController: selection set pruned reason=%s", reason)
    controller._emit_selection_set_changed()
    return True


def clean_selection_set_ids(
    raw_ids,
    source_map: dict,
    subject_kind: str,
) -> list[str]:
    result: list[str] = []
    source = source_map if isinstance(source_map, dict) else {}
    for raw_id in raw_ids or []:
        subject_id = str(raw_id or "").strip()
        if not subject_id:
            continue
        if subject_id not in source:
            logger.warning(
                "CanvasController: selection area multi-%s id is missing and will be skipped: %s",
                subject_kind,
                subject_id,
            )
            continue
        if subject_id not in result:
            result.append(subject_id)
    return result


def _active_subject(owner) -> SelectionSubject:
    subject = getattr(owner, "selection_subject", None)
    if isinstance(subject, SelectionSubject):
        return subject
    state = getattr(owner, "_selection_state", None)
    active = getattr(state, "active", None)
    return active if isinstance(active, SelectionSubject) else SelectionSubject.none()
