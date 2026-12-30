"""Temporary isolation and navigation over existing CV/Learning status owners."""

from PySide6.QtCore import QCoreApplication

from screen_selector.selector.application.dataset_area_policy import is_dataset_area
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.ui.canvas.adapters.source_navigation import (
    open_object_source,
)
from screen_selector.selector.ui.canvas.interaction.frames.picking import select_subject
from screen_selector.selector.ui.canvas.interaction.frames.source_affinity import (
    report_block,
)
from screen_selector.selector.ui.authoring.frames.context import item_for


def reason_for(controller, subject):
    item = item_for(controller, subject)
    if item is None:
        return ""
    properties = item.properties or {}
    if is_dataset_area(item) and not properties.get("learning_annotation", {}).get(
        "class_id"
    ):
        return QCoreApplication.translate("FrameActions", "Не назначен класс")
    if is_dataset_area(item) and not properties.get("learning_dataset_receipt"):
        return QCoreApplication.translate(
            "FrameActions", "Область ещё не импортирована в датасет"
        )
    projection = controller.frame_status.receipts.get(subject)
    if projection is not None and projection.state != "imported":
        return QCoreApplication.translate(
            "FrameActions", "Проверьте разметку датасета: рамка или данные изменены"
        )
    cv = getattr(controller.main_window_logic, "deferred_cv_binding", None)
    if cv is not None and properties.get("cv_compute_binding"):
        state = cv.state_for(subject.id)
        # A processing that has never been calculated, or is waiting its turn, is not a problem.
        if state is not None and str(state.state) in {"stale", "error"}:
            return QCoreApplication.translate(
                "FrameActions", "CV требует расчёта или проверки"
            )
        if state is not None and str(state.state) == "ready" and not state.result_saved:
            return QCoreApplication.translate(
                "FrameActions", "Результат CV ещё не сохранён"
            )
    if any(
        meta.get("stale")
        for meta in getattr(item, "asset_meta", {}).values()
        if isinstance(meta, dict)
    ):
        return QCoreApplication.translate("FrameActions", "Материалы признака устарели")
    return ""


def subjects_needing_attention(controller):
    result = []
    for kind, items, hidden in (
        ("element", controller.elements_cache, controller.hidden_element_ids),
        ("feature", controller.features_cache, controller.hidden_feature_ids),
    ):
        for key in items:
            subject = (
                SelectionSubject.element(key)
                if kind == "element"
                else SelectionSubject.feature(key)
            )
            if key not in hidden and reason_for(controller, subject):
                result.append(subject)
    return tuple(sorted(result, key=lambda s: (s.kind.value, s.id)))


def isolate(controller, subjects, *, related=False):
    chosen = {(s.kind.value, s.id) for s in subjects}
    if related:
        seeds = set(chosen)
        for kind, key in tuple(seeds):
            item = controller.elements_cache.get(key) if kind == "element" else None
            dataset = (
                (item.properties.get("learning_dataset") or {}).get("dataset_id")
                if item
                else None
            )
            if dataset:
                seeds.add(("dataset_model", dataset))
        for edge in controller.edges_map.values():
            ends = {
                (edge.source.kind.value, edge.source.id),
                (edge.target.kind.value, edge.target.id),
            }
            if ends & seeds:
                chosen.update(ends)
        dataset_ids = {key for kind, key in chosen if kind == "dataset_model"}
        for key, item in controller.elements_cache.items():
            if (
                item.properties.get("learning_dataset", {}).get("dataset_id")
                in dataset_ids
            ):
                chosen.add(("element", key))
    from screen_selector.selector.ui.canvas.interaction.frames.universal import (
        cancel_gesture,
    )
    from screen_selector.selector.ui.canvas.interaction.frames.translation import (
        cancel_selection_translation,
    )

    cancel_gesture(controller)
    cancel_selection_translation(controller)
    controller.cancel_object_marquee(reason="isolate")
    controller.frame_action_state.isolated = frozenset(chosen)
    controller.update_view()


def isolate_attention(controller):
    subjects = subjects_needing_attention(controller)
    if subjects:
        isolate(controller, subjects)
    else:
        report_block(
            controller,
            QCoreApplication.translate(
                "FrameActions", "Нет областей, требующих внимания"
            ),
        )


def next_attention(controller):
    subjects = subjects_needing_attention(controller)
    if not subjects:
        report_block(
            controller,
            QCoreApplication.translate(
                "FrameActions", "Нет областей, требующих внимания"
            ),
        )
        return False
    active = controller.selection_subject
    subject = (
        subjects[(subjects.index(active) + 1) % len(subjects)]
        if active in subjects
        else subjects[0]
    )
    controller.frame_action_state.isolated = frozenset()
    item = item_for(controller, subject)
    if not open_object_source(controller, item):
        return False
    select_subject(controller, subject)
    report_block(controller, reason_for(controller, subject))
    return True
