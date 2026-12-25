"""Area basket.

The controller argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from ui_common import notifications

from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP

from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.selection_area import is_selection_area
from screen_selector.selector.domain.selection_subject import (
    SelectionSubject,
    SelectionSubjectKind,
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

from . import history, relations, semantic_commands


def on_selection_area_create_around_requested(controller: InfoPanelController) -> None:
    element = controller._current_element_for_selection_area_action()
    if element is None or is_selection_area(element):
        return
    service = controller._selection_area_service()
    if service is None:
        controller._show_selection_area_service_missing()
        return
    element_ids = [element.id]
    element_ids.extend(controller._descendant_element_ids_for(element.id))
    owner_ids = set(element_ids)
    feature_ids = [
        str(feature.id)
        for feature in controller._features_map().values()
        if str(getattr(feature, "owner_element_id", "") or "") in owner_ids
    ]
    choice = relations._choose_dataset_area_relation(controller, element_ids)
    if choice is None:
        return
    history_boundary = controller._capture_canvas_project_history_boundary()
    try:
        area = service.create_area_around_subjects(
            element_ids=element_ids,
            feature_ids=feature_ids,
            padding=8,
            reason="info_panel_create_area_around_selection",
            dataset_model=choice == DatasetRelationChoice.DATASET,
        )
    except Exception as exc:
        controller._rollback_canvas_project_history_boundary(history_boundary)
        logger.exception(
            "InfoPanelController: failed to create selection area around element %s",
            element.id,
        )
        notifications.warning(
            controller.view,
            QCoreApplication.translate(
                "InfoPanelController", "Не удалось создать область"
            ),
            QCoreApplication.translate(
                "InfoPanelController",
                "Selection area вокруг элемента не создана: {error}",
            ).format(error=str(exc)),
        )
        return
    controller._select_created_selection_area(area.id)
    controller._finalize_selection_area_project_mutation(
        history_boundary,
        element_id=area.id,
        label=QT_TRANSLATE_NOOP("HistoryEntry", "Создать область выделения вокруг объекта"),
    )


def on_selection_area_basket_add_requested(controller: InfoPanelController) -> None:
    subject = controller.current_selection_subject
    subject_id = str(subject.id or "").strip()
    if subject.kind == SelectionSubjectKind.ELEMENT and subject_id:
        element = controller.selection_manager.get_element_by_id(subject_id)
        if not isinstance(element, ScreenElement):
            logger.warning(
                "InfoPanelController: cannot add missing element to selection area basket: %s",
                subject_id,
            )
            notifications.warning(
                controller.view,
                QCoreApplication.translate(
                    "InfoPanelController", "Не удалось добавить в набор"
                ),
                QCoreApplication.translate(
                    "InfoPanelController", "Выбранный элемент не найден."
                ),
            )
            controller._update_selection_area_basket_ui()
            return
        if subject_id in controller._selection_area_basket_element_ids:
            notifications.information(
                controller.view,
                QCoreApplication.translate("InfoPanelController", "Уже в наборе"),
                QCoreApplication.translate(
                    "InfoPanelController", "Этот элемент уже добавлен в набор области."
                ),
            )
            controller._update_selection_area_basket_ui()
            return
        controller._selection_area_basket_element_ids.append(subject_id)
        controller._sync_selection_area_basket_to_canvas()
        logger.info(
            "InfoPanelController: element added to selection area basket: %s",
            subject_id,
        )
        controller._update_selection_area_basket_ui()
        return
    if subject.kind == SelectionSubjectKind.FEATURE and subject_id:
        feature = controller._features_map().get(subject_id)
        if feature is None:
            logger.warning(
                "InfoPanelController: cannot add missing feature to selection area basket: %s",
                subject_id,
            )
            notifications.warning(
                controller.view,
                QCoreApplication.translate(
                    "InfoPanelController", "Не удалось добавить в набор"
                ),
                QCoreApplication.translate(
                    "InfoPanelController", "Выбранный признак не найден."
                ),
            )
            controller._update_selection_area_basket_ui()
            return
        if subject_id in controller._selection_area_basket_feature_ids:
            notifications.information(
                controller.view,
                QCoreApplication.translate("InfoPanelController", "Уже в наборе"),
                QCoreApplication.translate(
                    "InfoPanelController", "Этот признак уже добавлен в набор области."
                ),
            )
            controller._update_selection_area_basket_ui()
            return
        controller._selection_area_basket_feature_ids.append(subject_id)
        controller._sync_selection_area_basket_to_canvas()
        logger.info(
            "InfoPanelController: feature added to selection area basket: %s",
            subject_id,
        )
        controller._update_selection_area_basket_ui()
        return
    logger.warning(
        "InfoPanelController: selection area basket add requested without element/feature selection."
    )
    notifications.information(
        controller.view,
        QCoreApplication.translate("InfoPanelController", "Нет выбранного объекта"),
        QCoreApplication.translate(
            "InfoPanelController",
            "Выберите элемент или признак, чтобы добавить его в набор области.",
        ),
    )
    controller._update_selection_area_basket_ui()


def on_selection_area_basket_create_requested(controller: InfoPanelController) -> None:
    element_ids, feature_ids, stale_subjects = (
        controller._resolve_selection_area_basket_subjects()
    )
    if stale_subjects:
        logger.warning(
            "InfoPanelController: stale subjects removed from selection area basket: %s",
            stale_subjects,
        )
        controller._sync_selection_area_basket_to_canvas()
        notifications.warning(
            controller.view,
            QCoreApplication.translate("InfoPanelController", "Набор области обновлен"),
            QCoreApplication.translate(
                "InfoPanelController",
                "Некоторые объекты из набора уже отсутствуют. Они удалены из набора; повторите создание области.",
            ),
        )
        controller._update_selection_area_basket_ui()
        return
    if not element_ids and not feature_ids:
        notifications.information(
            controller.view,
            QCoreApplication.translate("InfoPanelController", "Набор области пуст"),
            QCoreApplication.translate(
                "InfoPanelController",
                "Добавьте элементы или признаки перед созданием selection area.",
            ),
        )
        controller._update_selection_area_basket_ui()
        return
    service = controller._selection_area_service()
    if service is None:
        controller._show_selection_area_service_missing()
        return
    choice = relations._choose_dataset_area_relation(controller, element_ids)
    if choice is None:
        return
    history_boundary = controller._capture_canvas_project_history_boundary()
    try:
        area = service.create_area_around_subjects(
            element_ids=element_ids,
            feature_ids=feature_ids,
            padding=8,
            reason="info_panel_create_area_from_basket",
            dataset_model=choice == DatasetRelationChoice.DATASET,
        )
    except Exception as exc:
        controller._rollback_canvas_project_history_boundary(history_boundary)
        logger.exception(
            "InfoPanelController: failed to create selection area from basket elements=%s features=%s",
            element_ids,
            feature_ids,
        )
        notifications.warning(
            controller.view,
            QCoreApplication.translate(
                "InfoPanelController", "Не удалось создать область"
            ),
            QCoreApplication.translate(
                "InfoPanelController", "Selection area из набора не создана: {error}"
            ).format(error=str(exc)),
        )
        controller._update_selection_area_basket_ui()
        return
    controller._selection_area_basket_element_ids.clear()
    controller._selection_area_basket_feature_ids.clear()
    controller._clear_canvas_selection_set(
        reason="info_panel_create_area_from_basket",
    )
    logger.info(
        "InfoPanelController: selection area created from basket: area=%s elements=%s features=%s",
        area.id,
        element_ids,
        feature_ids,
    )
    controller._select_created_selection_area(area.id)
    controller._finalize_selection_area_project_mutation(
        history_boundary,
        element_id=area.id,
        label=QT_TRANSLATE_NOOP("HistoryEntry", "Создать область выделения"),
    )


def semantic_selection_area_subjects(
    controller: InfoPanelController,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Read the complete subject set without pruning or changing selection."""
    element_ids, feature_ids, stale = (
        controller._resolve_selection_area_basket_subjects(
            prune_stale=False,
        )
    )
    if stale:
        raise ValueError("Selection-area subjects are stale; refresh the basket")
    if not element_ids and not feature_ids:
        element_ids, feature_ids = (
            controller._semantic_subjects_from_current_selection()
        )
    return tuple(element_ids), tuple(feature_ids)


def create_selection_area_from_semantic_subjects(
    controller: InfoPanelController,
    *,
    element_ids: tuple[str, ...] | None = None,
    feature_ids: tuple[str, ...] | None = None,
    reason: str = "",
    source_text: str = "",
    padding: int = 8,
) -> bool:
    explicit_subjects = element_ids is not None or feature_ids is not None
    if explicit_subjects:
        if element_ids is None or feature_ids is None:
            raise ValueError("Both element and feature subject lists are required")
        element_ids, feature_ids = list(element_ids), list(feature_ids)
        stale_subjects = []
    else:
        element_ids, feature_ids, stale_subjects = (
            controller._resolve_selection_area_basket_subjects()
        )
    if stale_subjects:
        logger.error(
            "selection_semantics.selection_area_subjects_stale: %s",
            stale_subjects,
        )
        controller._sync_selection_area_basket_to_canvas()
        notifications.warning(
            controller.view,
            QCoreApplication.translate("InfoPanelController", "Набор области обновлен"),
            QCoreApplication.translate(
                "InfoPanelController",
                "Некоторые объекты из набора уже отсутствуют. Они удалены из набора; повторите создание области.",
            ),
        )
        controller._update_selection_area_basket_ui()
        return False
    if not explicit_subjects and not element_ids and not feature_ids:
        element_ids, feature_ids = (
            controller._semantic_subjects_from_current_selection()
        )
    if not element_ids and not feature_ids:
        logger.error(
            "selection_semantics.target_missing: cannot create selection area without selected subjects"
        )
        notifications.information(
            controller.view,
            QCoreApplication.translate("InfoPanelController", "Набор области пуст"),
            QCoreApplication.translate(
                "InfoPanelController",
                "Добавьте элементы или признаки перед созданием selection area.",
            ),
        )
        controller._update_selection_area_basket_ui()
        return False
    service = controller._selection_area_service()
    if service is None:
        controller._show_selection_area_service_missing()
        return False
    resolved_reason = reason or "semantic_command_create_area_from_subjects"
    choice = relations._choose_dataset_area_relation(controller, element_ids)
    if choice is None:
        return False
    history_boundary = history.capture_canvas_project_history_boundary(controller)
    try:
        area = service.create_area_around_subjects(
            element_ids=element_ids,
            feature_ids=feature_ids,
            padding=padding,
            reason=resolved_reason,
            dataset_model=choice == DatasetRelationChoice.DATASET,
        )
    except Exception as exc:
        history.rollback_canvas_project_history_boundary(history_boundary)
        logger.exception(
            "selection_semantics.apply_failed: failed to create selection area from semantic subjects elements=%s features=%s",
            element_ids,
            feature_ids,
        )
        notifications.warning(
            controller.view,
            QCoreApplication.translate(
                "InfoPanelController", "Не удалось создать область"
            ),
            QCoreApplication.translate(
                "InfoPanelController", "Selection area из набора не создана: {error}"
            ).format(error=str(exc)),
        )
        controller._update_selection_area_basket_ui()
        return False
    controller._selection_area_basket_element_ids.clear()
    controller._selection_area_basket_feature_ids.clear()
    controller._clear_canvas_selection_set(reason=resolved_reason)
    logger.info(
        "InfoPanelController: semantic command created selection area=%s elements=%s features=%s reason=%s",
        area.id,
        element_ids,
        feature_ids,
        resolved_reason,
    )
    area_after_state: object
    if isinstance(area, ScreenElement):
        area_after_state = semantic_commands.semantic_element_state(area)
    else:
        area_after_state = {"id": str(getattr(area, "id", "") or "")}
    semantic_commands.append_semantic_command_history(
        area,
        target_kind="element",
        action="create_selection_area_from_subjects",
        source_text=source_text,
        reason=resolved_reason,
        after=area_after_state,
        metadata={
            "element_ids": list(element_ids),
            "feature_ids": list(feature_ids),
            "padding": int(padding),
        },
    )
    controller._select_created_selection_area(area.id)
    history.finalize_selection_area_project_mutation(
        controller,
        history_boundary,
        element_id=area.id,
        label=QT_TRANSLATE_NOOP("HistoryEntry", "Создать область выделения из набора"),
    )
    return True


def on_selection_area_basket_clear_requested(controller: InfoPanelController) -> None:
    if (
        controller._selection_area_basket_element_ids
        or controller._selection_area_basket_feature_ids
    ):
        logger.info(
            "InfoPanelController: selection area basket cleared elements=%s features=%s",
            controller._selection_area_basket_element_ids,
            controller._selection_area_basket_feature_ids,
        )
    controller._selection_area_basket_element_ids.clear()
    controller._selection_area_basket_feature_ids.clear()
    controller._clear_canvas_selection_set(reason="info_panel_clear")
    controller._update_selection_area_basket_ui()


def select_created_selection_area(
    controller: InfoPanelController, element_id: str
) -> None:
    try:
        canvas = getattr(controller.main_window, "canvas_controller", None)
        if canvas is None or not hasattr(canvas, "set_selection_subject"):
            raise RuntimeError("canvas_selection_subject_api_missing")
        canvas.set_selection_subject(SelectionSubject.element(element_id))
        controller.element_selected_in_panel.emit(element_id)
    except Exception:
        logger.debug(
            "InfoPanelController: failed to select newly created selection area",
            exc_info=True,
        )


def resolve_selection_area_basket_subjects(
    controller: InfoPanelController,
    *,
    prune_stale: bool = True,
) -> tuple[list[str], list[str], list[str]]:
    element_ids: list[str] = []
    feature_ids: list[str] = []
    stale_subjects: list[str] = []
    for element_id in controller._selection_area_basket_element_ids:
        resolved_id = str(element_id or "").strip()
        element = controller.selection_manager.get_element_by_id(resolved_id)
        if not resolved_id or not isinstance(element, ScreenElement):
            stale_subjects.append(f"element:{resolved_id}")
            continue
        if resolved_id not in element_ids:
            element_ids.append(resolved_id)
    features = controller._features_map()
    for feature_id in controller._selection_area_basket_feature_ids:
        resolved_id = str(feature_id or "").strip()
        if not resolved_id or resolved_id not in features:
            stale_subjects.append(f"feature:{resolved_id}")
            continue
        if resolved_id not in feature_ids:
            feature_ids.append(resolved_id)
    if stale_subjects and prune_stale:
        controller._selection_area_basket_element_ids = element_ids
        controller._selection_area_basket_feature_ids = feature_ids
    return element_ids, feature_ids, stale_subjects


def semantic_subjects_from_current_selection(
    controller: InfoPanelController,
) -> tuple[list[str], list[str]]:
    subject = controller.current_selection_subject
    subject_id = str(subject.id or "").strip()
    if subject.kind == SelectionSubjectKind.ELEMENT and subject_id:
        element = controller.selection_manager.get_element_by_id(subject_id)
        if not isinstance(element, ScreenElement):
            logger.error(
                "selection_semantics.target_element_missing: cannot create area around missing element=%s",
                subject_id,
            )
            return [], []
        element_ids = [element.id]
        element_ids.extend(controller._descendant_element_ids_for(element.id))
        owner_ids = set(element_ids)
        feature_ids = [
            str(feature.id)
            for feature in controller._features_map().values()
            if str(getattr(feature, "owner_element_id", "") or "") in owner_ids
        ]
        return element_ids, feature_ids
    if subject.kind == SelectionSubjectKind.FEATURE and subject_id:
        if subject_id not in controller._features_map():
            logger.error(
                "selection_semantics.target_feature_missing: cannot create area around missing feature=%s",
                subject_id,
            )
            return [], []
        return [], [subject_id]
    logger.error(
        "selection_semantics.target_kind_mismatch: cannot create selection area from subject kind=%s id=%s",
        getattr(subject.kind, "value", subject.kind),
        subject_id,
    )
    return [], []


def update_selection_area_basket_ui(controller: InfoPanelController) -> None:
    if not hasattr(controller.view, "set_selection_area_basket_state"):
        return
    subject_available, subject_in_basket = (
        controller._selection_area_basket_current_subject_state()
    )
    controller.view.set_selection_area_basket_state(
        element_count=len(controller._selection_area_basket_element_ids),
        feature_count=len(controller._selection_area_basket_feature_ids),
        current_subject_available=subject_available,
        current_subject_in_basket=subject_in_basket,
    )


def sync_selection_area_basket_to_canvas(controller: InfoPanelController) -> None:
    canvas = getattr(controller.main_window, "canvas_controller", None)
    setter = getattr(canvas, "set_selection_set", None)
    if not callable(setter):
        return
    setter(
        element_ids=list(controller._selection_area_basket_element_ids),
        feature_ids=list(controller._selection_area_basket_feature_ids),
        reason="info_panel_basket_sync",
    )


def clear_canvas_selection_set(controller: InfoPanelController, *, reason: str) -> None:
    canvas = getattr(controller.main_window, "canvas_controller", None)
    clearer = getattr(canvas, "clear_selection_set", None)
    if callable(clearer):
        clearer(reason=reason)
        return
    setter = getattr(canvas, "set_selection_set", None)
    if callable(setter):
        setter(element_ids=[], feature_ids=[], reason=reason)


def selection_area_basket_current_subject_state(
    controller: InfoPanelController,
) -> tuple[bool, bool]:
    subject = controller.current_selection_subject
    subject_id = str(subject.id or "").strip()
    if subject.kind == SelectionSubjectKind.ELEMENT and subject_id:
        element = controller.selection_manager.get_element_by_id(subject_id)
        return (
            isinstance(element, ScreenElement),
            subject_id in controller._selection_area_basket_element_ids,
        )
    if subject.kind == SelectionSubjectKind.FEATURE and subject_id:
        return (
            subject_id in controller._features_map(),
            subject_id in controller._selection_area_basket_feature_ids,
        )
    return False, False


def selection_area_service(controller: InfoPanelController):
    canvas = getattr(controller.main_window, "canvas_controller", None)
    return getattr(canvas, "selection_area_service", None)
