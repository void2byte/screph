"""Markup groups.

The controller argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

import copy
from typing import TYPE_CHECKING, Callable

from screen_selector.selector.application.markup_group_service import MarkupGroupService
from screen_selector.selector.domain.markup_groups import MarkupGroup
from screen_selector.selector.domain.selection_subject import (
    SelectionSubject,
    SelectionSubjectKind,
)
from screph_process.messages import QT_TRANSLATE_NOOP, translate

if TYPE_CHECKING:
    from screen_selector.selector.ui.canvas.controller import CanvasController

import logging

logger = logging.getLogger("screen_selector.selector.ui.canvas.controller")


def markup_group_service(controller: CanvasController) -> MarkupGroupService:
    return MarkupGroupService(
        groups_map=controller.markup_groups_cache,
        elements_map=controller.elements_cache,
        features_map=controller.features_cache,
        mutation_guard=controller.require_objects_unlocked,
    )


def add_group(controller: CanvasController, group: MarkupGroup) -> None:
    operation = lambda: add_group_without_history(controller, group)
    gateway = getattr(controller, "_project_mutation_gateway", lambda: None)()
    if gateway is None:
        operation()
        return
    gateway.run_mapping_item_mutation(
        "markup_groups_cache",
        str(getattr(group, "id", "") or ""),
        operation,
        label=QT_TRANSLATE_NOOP("HistoryEntry", "Создать группу разметки"),
    )


def add_group_without_history(controller: CanvasController, group: MarkupGroup) -> None:
    commit, publish = controller._prepare_markup_group_change()
    stored = controller._markup_group_service().add(group)
    try:
        commit()
    except Exception:
        controller.markup_groups_cache.pop(stored.id, None)
        controller._refresh_after_markup_group_rollback()
        raise
    publish()


def update_group(controller: CanvasController, group: MarkupGroup) -> None:
    operation = lambda: update_group_without_history(controller, group)
    gateway = getattr(controller, "_project_mutation_gateway", lambda: None)()
    if gateway is None:
        operation()
        return
    gateway.run_mapping_item_mutation(
        "markup_groups_cache",
        str(getattr(group, "id", "") or ""),
        operation,
        label=QT_TRANSLATE_NOOP("HistoryEntry", "Изменить группу разметки"),
    )


def update_group_without_history(
    controller: CanvasController, group: MarkupGroup
) -> None:
    commit, publish = controller._prepare_markup_group_change()
    previous = copy.deepcopy(controller.markup_groups_cache.get(group.id))
    controller._markup_group_service().update(group)
    try:
        commit()
    except Exception:
        if previous is not None:
            controller.markup_groups_cache[group.id] = previous
        controller._refresh_after_markup_group_rollback()
        raise
    publish()


def remove_group(controller: CanvasController, group_id: str) -> MarkupGroup:
    gateway = getattr(controller, "_project_mutation_gateway", lambda: None)()
    if gateway is None:
        return remove_group_without_history(controller, group_id)
    result = gateway.run_mapping_item_mutation(
        "markup_groups_cache",
        str(group_id or "").strip(),
        lambda: remove_group_without_history(controller, group_id),
        label=QT_TRANSLATE_NOOP("HistoryEntry", "Удалить группу разметки"),
    )
    if result is False:
        raise RuntimeError(translate(
            "SelectorMessages",
            "Удаление группы разметки не изменило состояние",
        ))
    return result


def clean_selection_set_subjects(
    controller: CanvasController,
    raw_subjects: object,
) -> list[SelectionSubject]:
    result: list[SelectionSubject] = []
    try:
        values = tuple(raw_subjects or ())
    except TypeError:
        logger.error("CanvasController: SelectionSet subjects must be iterable.")
        return result
    sources = {
        SelectionSubjectKind.ELEMENT: controller.elements_cache,
        SelectionSubjectKind.FEATURE: controller.features_cache,
    }
    for subject in values:
        if not isinstance(subject, SelectionSubject) or subject.kind not in sources:
            logger.warning(
                "CanvasController: unsupported SelectionSet subject skipped: %r",
                subject,
            )
            continue
        if subject.id not in sources[subject.kind]:
            logger.warning(
                "CanvasController: missing SelectionSet subject skipped: %s:%s",
                subject.kind.value,
                subject.id,
            )
            continue
        if subject not in result:
            result.append(subject)
    return result


def remove_group_without_history(
    controller: CanvasController, group_id: str
) -> MarkupGroup:
    commit, publish = controller._prepare_markup_group_change()
    removed = controller._markup_group_service().remove(group_id)
    try:
        commit()
    except Exception:
        controller.markup_groups_cache[removed.id] = removed
        controller._refresh_after_markup_group_rollback()
        raise
    publish()
    return removed


def prepare_markup_group_change(
    controller: CanvasController,
) -> tuple[Callable[[], None], Callable[[], None]]:
    marker = controller.mark_canonical_markup_dirty
    update_view = getattr(controller, "update_view", None)
    if not callable(update_view):
        raise RuntimeError(
            "CanvasController.update_view is required for markup group changes."
        )
    signal_emit = getattr(
        getattr(controller, "markup_groups_changed_signal", None),
        "emit",
        None,
    )
    if not callable(signal_emit):
        raise RuntimeError(
            "CanvasController markup_groups_changed_signal is unavailable."
        )
    auto_save = getattr(
        getattr(controller, "data_manager", None),
        "trigger_auto_save",
        None,
    )
    if not callable(auto_save):
        raise RuntimeError(
            "CanvasController data manager cannot persist markup group changes."
        )

    def commit() -> None:
        update_view()
        marker()

    def publish() -> None:
        try:
            signal_emit()
        except Exception:
            logger.exception(
                "CanvasController failed to publish committed markup group change."
            )
        try:
            auto_save()
        except Exception:
            logger.exception(
                "CanvasController failed to schedule markup group autosave."
            )

    return commit, publish


def refresh_after_markup_group_rollback(controller: CanvasController) -> None:
    try:
        controller.update_view()
    except Exception:
        logger.exception(
            "CanvasController failed to refresh after markup group rollback."
        )
