"""Area membership.

The controller argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from ui_common import notifications

from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP
from PySide6.QtWidgets import QInputDialog, QMessageBox

from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.selection_area import (
    is_open_path,
    is_selection_area,
    is_structural_selection_area,
    mark_as_selection_area,
    selection_area_has_image_payload,
    unmark_selection_area,
)
from screen_selector.selector.ui.dataset_area_relation_warning import (
    DatasetRelationChoice,
)

if TYPE_CHECKING:
    from ..info_panel_controller import InfoPanelController

import logging

logger = logging.getLogger(
    "screen_selector.selector.ui.info_panel.controllers.info_panel_controller"
)

from . import history, relations


def on_selection_area_refresh_requested(controller: InfoPanelController) -> None:
    element = controller._current_element_for_selection_area_action()
    if not is_structural_selection_area(element):
        return
    service = controller._selection_area_service()
    if service is None:
        controller._show_selection_area_service_missing()
        return
    preview_builder = getattr(service, "preview_area", None)
    apply_preview = getattr(service, "apply_membership_preview", None)
    if not callable(preview_builder) or not callable(apply_preview):
        logger.error("InfoPanelController: selection-area preview/apply API missing.")
        notifications.warning(
            controller.view,
            QCoreApplication.translate("InfoPanelController", "Область недоступна"),
            QCoreApplication.translate(
                "InfoPanelController",
                "Сервис управления составом области не подключен.",
            ),
        )
        return
    preview = preview_builder(element.id, reason="info_panel_preview")
    has_changes = bool(getattr(preview, "has_changes", False))
    blocking_issues = tuple(getattr(preview, "blocking_issues", ()) or ())
    exclusions = tuple(getattr(preview, "exclusions", ()) or ())
    if blocking_issues:
        notifications.warning(
            controller.view,
            QCoreApplication.translate(
                "InfoPanelController", "Состав области недоступен"
            ),
            QCoreApplication.translate(
                "InfoPanelController", "Предпросмотр заблокирован: {count}."
            ).format(count=len(blocking_issues)),
        )
        return
    if not has_changes and not exclusions:
        notifications.information(
            controller.view,
            QCoreApplication.translate("InfoPanelController", "Состав области"),
            QCoreApplication.translate(
                "InfoPanelController", "Состав структурной области уже актуален."
            ),
        )
        return
    if not has_changes:
        notifications.information(
            controller.view,
            QCoreApplication.translate("InfoPanelController", "Состав области"),
            QCoreApplication.translate(
                "InfoPanelController", "Изменений нет; исключено объектов: {count}."
            ).format(count=len(exclusions)),
        )
        return
    addition_count = len(getattr(preview, "additions", ()) or ())
    removal_count = len(getattr(preview, "removals", ()) or ())
    reparent_count = len(getattr(preview, "reparents", ()) or ())
    exclusion_count = len(exclusions)
    summary = QCoreApplication.translate(
        "InfoPanelController",
        "Добавления: {additions}; удаления: {removals}; переназначения: {reparents}.",
    ).format(
        additions=addition_count,
        removals=removal_count,
        reparents=reparent_count,
    )
    if exclusion_count:
        summary += "\n" + QCoreApplication.translate(
            "InfoPanelController", "Явно исключено: {count}."
        ).format(count=exclusion_count)
    summary += "\n" + QCoreApplication.translate(
        "InfoPanelController", "Применить изменения?"
    )
    if (
        QMessageBox.question(
            controller.view,
            QCoreApplication.translate(
                "InfoPanelController", "Предпросмотр состава области"
            ),
            summary,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        != QMessageBox.StandardButton.Yes
    ):
        return
    history_boundary = history.capture_selection_area_membership_history_boundary(
        controller,
        preview,
    )
    try:
        report = apply_preview(preview, reason="info_panel_refresh")
    except RuntimeError as exc:
        history.rollback_selection_area_membership_history_boundary(
            controller,
            history_boundary,
        )
        notifications.warning(
            controller.view,
            QCoreApplication.translate("InfoPanelController", "Предпросмотр устарел"),
            QCoreApplication.translate(
                "InfoPanelController",
                "Состав изменился. Постройте предпросмотр заново.",
            ),
        )
        logger.warning(
            "InfoPanelController: selection area preview apply rejected: %s",
            exc,
        )
        return
    controller._finalize_selection_area_project_mutation(
        history_boundary,
        element_id=element.id,
        label=QT_TRANSLATE_NOOP("HistoryEntry", "Обновить состав области выделения"),
        membership_delta=True,
    )
    logger.info(
        "InfoPanelController: selection area refreshed: %s",
        report.to_dict(),
    )


def on_selection_area_detach_requested(controller: InfoPanelController) -> None:
    element = controller._current_element_for_selection_area_action()
    if not is_structural_selection_area(element):
        return
    candidates = controller._selection_area_detach_candidates(element)
    if not candidates:
        notifications.information(
            controller.view,
            QCoreApplication.translate("InfoPanelController", "Нечего отвязывать"),
            QCoreApplication.translate(
                "InfoPanelController",
                "У этой selection area нет дочерних элементов или признаков.",
            ),
        )
        return
    labels = list(candidates.keys())
    selected_label, accepted = QInputDialog.getItem(
        controller.view,
        QCoreApplication.translate("InfoPanelController", "Отвязать от области"),
        QCoreApplication.translate("InfoPanelController", "Выберите дочерний объект:"),
        labels,
        0,
        False,
    )
    if not accepted or not selected_label:
        return
    subject_kind, subject_id = candidates[str(selected_label)]
    service = controller._selection_area_service()
    if service is None:
        controller._show_selection_area_service_missing()
        return
    history_boundary = controller._capture_canvas_project_history_boundary()
    if not service.detach_from_area(
        area_id=element.id,
        subject_id=subject_id,
        subject_kind=subject_kind,
        reason="info_panel_detach",
    ):
        notifications.warning(
            controller.view,
            QCoreApplication.translate("InfoPanelController", "Не удалось отвязать"),
            QCoreApplication.translate(
                "InfoPanelController",
                "Объект не был отвязан. Подробности записаны в лог.",
            ),
        )
        return
    controller._finalize_selection_area_project_mutation(
        history_boundary,
        element_id=element.id,
        label=QT_TRANSLATE_NOOP("HistoryEntry", "Отвязать объект от области выделения"),
    )


def on_selection_area_attach_requested(controller: InfoPanelController) -> None:
    element = controller._current_element_for_selection_area_action()
    if not is_structural_selection_area(element):
        return
    service = controller._selection_area_service()
    if service is None:
        controller._show_selection_area_service_missing()
        return
    try:
        raw_candidates = service.manual_attach_candidates(element.id)
    except Exception:
        logger.exception(
            "InfoPanelController: failed to collect manual attach candidates for area %s",
            element.id,
        )
        notifications.warning(
            controller.view,
            QCoreApplication.translate(
                "InfoPanelController", "Не удалось получить кандидатов"
            ),
            QCoreApplication.translate(
                "InfoPanelController",
                "Список объектов для привязки не был построен. Подробности записаны в лог.",
            ),
        )
        return
    candidates = controller._selection_area_attach_candidate_labels(raw_candidates)
    if not candidates:
        notifications.information(
            controller.view,
            QCoreApplication.translate("InfoPanelController", "Нечего привязывать"),
            QCoreApplication.translate(
                "InfoPanelController",
                "Внутри selection area нет непривязанных элементов или признаков.",
            ),
        )
        return
    labels = list(candidates.keys())
    selected_label, accepted = QInputDialog.getItem(
        controller.view,
        QCoreApplication.translate("InfoPanelController", "Привязать к области"),
        QCoreApplication.translate(
            "InfoPanelController", "Выберите объект внутри области:"
        ),
        labels,
        0,
        False,
    )
    if not accepted or not selected_label:
        return
    subject_kind, subject_id = candidates[str(selected_label)]
    choice = relations._choose_dataset_area_relation(
        controller,
        (element.id, subject_id) if subject_kind == "element" else (element.id,),
    )
    if choice is None:
        return
    history_boundary = controller._capture_canvas_project_history_boundary()
    if not service.attach_to_area(
        area_id=element.id,
        subject_id=subject_id,
        subject_kind=subject_kind,
        reason="info_panel_manual_attach",
        dataset_model=choice == DatasetRelationChoice.DATASET,
    ):
        notifications.warning(
            controller.view,
            QCoreApplication.translate("InfoPanelController", "Не удалось привязать"),
            QCoreApplication.translate(
                "InfoPanelController",
                "Объект не был привязан. Подробности записаны в лог.",
            ),
        )
        return
    controller._finalize_selection_area_project_mutation(
        history_boundary,
        element_id=element.id,
        label=QT_TRANSLATE_NOOP("HistoryEntry", "Привязать объект к области выделения"),
    )


def on_selection_area_attach_all_requested(controller: InfoPanelController) -> None:
    element = controller._current_element_for_selection_area_action()
    if not is_structural_selection_area(element):
        return
    service = controller._selection_area_service()
    if service is None:
        controller._show_selection_area_service_missing()
        return
    choice = relations._choose_dataset_area_relation(
        controller,
        (
            element.id,
            *(
                item["id"]
                for item in service.manual_attach_candidates(element.id)
                if item["kind"] == "element"
            ),
        ),
    )
    if choice is None:
        return
    history_boundary = controller._capture_canvas_project_history_boundary()
    report = service.attach_all_candidates(
        element.id,
        reason="info_panel_manual_attach_all",
        dataset_model=choice == DatasetRelationChoice.DATASET,
    )
    attached_count = len(report.attached_element_ids) + len(report.attached_feature_ids)
    if attached_count <= 0:
        notifications.information(
            controller.view,
            QCoreApplication.translate("InfoPanelController", "Нечего привязывать"),
            QCoreApplication.translate(
                "InfoPanelController",
                "Внутри selection area нет непривязанных элементов или признаков.",
            ),
        )
        return
    logger.info(
        "InfoPanelController: selection area attach-all completed: %s",
        report.to_dict(),
    )
    controller._finalize_selection_area_project_mutation(
        history_boundary,
        element_id=element.id,
        label=QT_TRANSLATE_NOOP("HistoryEntry", "Привязать объекты к области выделения"),
    )


def on_selection_area_convert_to_element_requested(
    controller: InfoPanelController,
) -> None:
    element = controller._current_element_for_selection_area_action()
    if not is_structural_selection_area(element):
        return
    history_boundary = controller._capture_canvas_project_history_boundary()
    unmark_selection_area(element)
    logger.info(
        "InfoPanelController: selection area converted to ordinary element: %s",
        element.id,
    )
    controller._finalize_selection_area_project_mutation(
        history_boundary,
        element_id=element.id,
        label=QT_TRANSLATE_NOOP("HistoryEntry", "Преобразовать область выделения в элемент"),
    )


def on_selection_area_convert_from_element_requested(
    controller: InfoPanelController,
) -> None:
    element = controller._current_element_for_selection_area_action()
    if element is None or is_selection_area(element):
        return
    if selection_area_has_image_payload(element):
        logger.warning(
            "InfoPanelController: conversion to selection area blocked for "
            "image-bearing element %s.",
            element.id,
        )
        notifications.warning(
            controller.view,
            QCoreApplication.translate(
                "InfoPanelController", "Преобразование недоступно"
            ),
            QCoreApplication.translate(
                "InfoPanelController",
                "Рамка содержит изображения и не может стать geometry-only "
                "областью. Сначала удалите её изображения.",
            ),
        )
        return
    if is_open_path(element):
        tell_that_a_line_is_not_an_area(controller)
        return
    history_boundary = controller._capture_canvas_project_history_boundary()
    if not controller._release_frame_capture_element(
        element.id,
        reason="info_panel_convert_to_selection_area",
    ):
        notifications.warning(
            controller.view,
            QCoreApplication.translate(
                "InfoPanelController", "Преобразование не выполнено"
            ),
            QCoreApplication.translate(
                "InfoPanelController",
                "Не удалось очистить привязки рамки к кадрам. "
                "Подробности записаны в лог.",
            ),
        )
        return
    mark_as_selection_area(element)
    service = controller._selection_area_service()
    if service is not None:
        service.mark_membership_stale_for_element(
            element.id,
            reason="info_panel_convert_to_selection_area",
        )
    logger.info(
        "InfoPanelController: element converted to selection area: %s",
        element.id,
    )
    controller._finalize_selection_area_project_mutation(
        history_boundary,
        element_id=element.id,
        label=QT_TRANSLATE_NOOP("HistoryEntry", "Преобразовать элемент в область выделения"),
    )


def on_selection_area_membership_lock_requested(
    controller: InfoPanelController,
) -> None:
    element = controller._current_element_for_selection_area_action()
    if not is_structural_selection_area(element):
        return
    service = controller._selection_area_service()
    if service is None:
        controller._show_selection_area_service_missing()
        return
    raw_candidates = service.membership_lock_candidates(element.id)
    candidates = controller._selection_area_lock_candidate_labels(raw_candidates)
    if not candidates:
        notifications.information(
            controller.view,
            QCoreApplication.translate(
                "InfoPanelController", "Нет объектов для блокировки"
            ),
            QCoreApplication.translate(
                "InfoPanelController",
                "В этой selection area нет элементов или признаков для lock/unlock.",
            ),
        )
        return
    labels = list(candidates.keys())
    selected_label, accepted = QInputDialog.getItem(
        controller.view,
        QCoreApplication.translate("InfoPanelController", "Блокировка membership"),
        QCoreApplication.translate("InfoPanelController", "Выберите объект:"),
        labels,
        0,
        False,
    )
    if not accepted or not selected_label:
        return
    subject_kind, subject_id, currently_locked = candidates[str(selected_label)]
    target_locked = not currently_locked
    if target_locked:
        title = QCoreApplication.translate(
            "InfoPanelController", "Заблокировать membership?"
        )
        message = QCoreApplication.translate(
            "InfoPanelController",
            "Объект останется в текущем состоянии и не будет автоматически перепривязан.",
        )
    else:
        title = QCoreApplication.translate(
            "InfoPanelController", "Снять блокировку membership?"
        )
        message = QCoreApplication.translate(
            "InfoPanelController",
            "Объект снова сможет автоматически попадать в selection area.",
        )
    answer = QMessageBox.question(
        controller.view,
        title,
        message,
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.Yes,
    )
    if answer != QMessageBox.StandardButton.Yes:
        return
    history_boundary = controller._capture_canvas_project_history_boundary()
    if not service.set_membership_locked(
        subject_id=subject_id,
        subject_kind=subject_kind,
        locked=target_locked,
        reason="info_panel_membership_lock_toggle",
    ):
        notifications.warning(
            controller.view,
            QCoreApplication.translate(
                "InfoPanelController", "Не удалось изменить блокировку"
            ),
            QCoreApplication.translate(
                "InfoPanelController",
                "Membership lock не был изменен. Подробности записаны в лог.",
            ),
        )
        return
    if not target_locked:
        service.mark_membership_stale_for_element(
            element.id,
            reason="info_panel_membership_unlock",
        )
    controller._finalize_selection_area_project_mutation(
        history_boundary,
        element_id=element.id,
        label=QT_TRANSLATE_NOOP("HistoryEntry", "Изменить блокировку состава области"),
    )


def current_element_for_selection_area_action(
    controller: InfoPanelController,
) -> ScreenElement | None:
    element_id = controller.current_selected_element_id
    if not element_id:
        return None
    element = controller.selection_manager.get_element_by_id(element_id)
    return element if isinstance(element, ScreenElement) else None


def selection_area_detach_candidates(
    controller: InfoPanelController,
    area: ScreenElement,
) -> dict[str, tuple[str, str]]:
    candidates: dict[str, tuple[str, str]] = {}
    elements_map = getattr(
        getattr(controller.main_window, "canvas_controller", None),
        "elements_map",
        {},
    )
    if not isinstance(elements_map, dict):
        elements_map = {}
    for child_id in list(getattr(area, "children_ids", []) or []):
        child = elements_map.get(str(child_id or ""))
        if not isinstance(child, ScreenElement):
            continue
        label = QCoreApplication.translate(
            "InfoPanelController", "Элемент {id}: {name}"
        ).format(
            id=child.id,
            name=str(child.name or child.id),
        )
        candidates[label] = ("element", child.id)
    for feature in controller._features_map().values():
        if str(getattr(feature, "owner_element_id", "") or "") != str(area.id):
            continue
        label = QCoreApplication.translate(
            "InfoPanelController", "Признак {id}: {name}"
        ).format(
            id=feature.id,
            name=str(getattr(feature, "name", "") or feature.id),
        )
        candidates[label] = ("feature", feature.id)
    return candidates


def selection_area_attach_candidate_labels(
    controller: InfoPanelController,
    raw_candidates: list[dict],
) -> dict[str, tuple[str, str]]:
    candidates: dict[str, tuple[str, str]] = {}
    for item in raw_candidates or []:
        subject_kind = str(item.get("kind") or "").strip().lower()
        subject_id = str(item.get("id") or "").strip()
        if subject_kind not in {"element", "feature"} or not subject_id:
            continue
        kind_label = (
            QCoreApplication.translate("InfoPanelController", "Элемент")
            if subject_kind == "element"
            else QCoreApplication.translate("InfoPanelController", "Признак")
        )
        lock_label = (
            QCoreApplication.translate("InfoPanelController", "заблокирован")
            if str(item.get("locked") or "").lower() == "true"
            else QCoreApplication.translate("InfoPanelController", "свободен")
        )
        label = QCoreApplication.translate(
            "InfoPanelController", "{kind} {id}: {name} ({lock})"
        ).format(
            kind=kind_label,
            id=subject_id,
            name=str(item.get("name") or subject_id),
            lock=lock_label,
        )
        candidates[label] = (subject_kind, subject_id)
    return candidates


def selection_area_lock_candidate_labels(
    controller: InfoPanelController,
    raw_candidates: list[dict],
) -> dict[str, tuple[str, str, bool]]:
    candidates: dict[str, tuple[str, str, bool]] = {}
    for item in raw_candidates or []:
        subject_kind = str(item.get("kind") or "").strip().lower()
        subject_id = str(item.get("id") or "").strip()
        if subject_kind not in {"element", "feature"} or not subject_id:
            continue
        kind_label = (
            QCoreApplication.translate("InfoPanelController", "Элемент")
            if subject_kind == "element"
            else QCoreApplication.translate("InfoPanelController", "Признак")
        )
        locked = str(item.get("locked") or "").lower() == "true"
        lock_label = (
            QCoreApplication.translate("InfoPanelController", "заблокирован")
            if locked
            else QCoreApplication.translate("InfoPanelController", "свободен")
        )
        attached_label = (
            QCoreApplication.translate("InfoPanelController", "привязан")
            if str(item.get("attached") or "").lower() == "true"
            else QCoreApplication.translate("InfoPanelController", "кандидат")
        )
        label = QCoreApplication.translate(
            "InfoPanelController", "{kind} {id}: {name} ({state}, {membership})"
        ).format(
            kind=kind_label,
            id=subject_id,
            name=str(item.get("name") or subject_id),
            state=lock_label,
            membership=attached_label,
        )
        candidates[label] = (subject_kind, subject_id, locked)
    return candidates


def descendant_element_ids_for(
    controller: InfoPanelController, element_id: str
) -> list[str]:
    canvas = getattr(controller.main_window, "canvas_controller", None)
    elements_map = getattr(canvas, "elements_map", {})
    if not isinstance(elements_map, dict):
        elements_map = {}
    result: list[str] = []
    queue = list(
        getattr(elements_map.get(str(element_id or "")), "children_ids", []) or []
    )
    seen: set[str] = set()
    while queue:
        child_id = str(queue.pop(0) or "")
        if not child_id or child_id in seen:
            continue
        seen.add(child_id)
        child = elements_map.get(child_id)
        if not isinstance(child, ScreenElement):
            continue
        result.append(child_id)
        queue.extend(list(getattr(child, "children_ids", []) or []))
    return result


def tell_that_a_line_is_not_an_area(controller: InfoPanelController) -> None:
    notifications.warning(
        controller.view,
        QCoreApplication.translate(
            "InfoPanelController", "Преобразование недоступно"
        ),
        QCoreApplication.translate(
            "InfoPanelController",
            "Линия не замкнута и не может стать областью. Создайте область "
            "вокруг неё или нарисуйте замкнутый контур.",
        ),
    )


def show_selection_area_service_missing(controller: InfoPanelController) -> None:
    logger.warning("SelectionAreaService is unavailable for the InfoPanel action.")
    notifications.warning(
        controller.view,
        QCoreApplication.translate("InfoPanelController", "Selection area недоступна"),
        QCoreApplication.translate(
            "InfoPanelController",
            "Сервис selection area не подключен. Подробности записаны в лог.",
        ),
    )


def mark_selection_area_changed(
    controller: InfoPanelController,
    element_id: str | None,
    *,
    mark_project_dirty: bool = True,
) -> None:
    canvas = getattr(controller.main_window, "canvas_controller", None)
    if canvas and hasattr(canvas, "elements_changed_signal"):
        canvas.elements_changed_signal.emit()
    if canvas and hasattr(canvas, "features_changed_signal"):
        canvas.features_changed_signal.emit()
    if canvas and hasattr(canvas, "update_view"):
        canvas.update_view()
    if canvas and getattr(canvas, "data_manager", None):
        canvas.data_manager.trigger_auto_save()
    if controller.main_window and mark_project_dirty:
        controller.main_window.mark_dirty()
    controller.update_tree_display()
    if element_id:
        try:
            controller._update_view_for_selected_element(element_id)
        except Exception:
            # A missing optional presentation/settings context must not
            # invalidate a mutation that has already been committed to
            # the canonical model and history.
            logger.exception(
                "InfoPanelController: failed to refresh selection-area details"
            )
