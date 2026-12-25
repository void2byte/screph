"""Subject menu responsibility: relations."""

from __future__ import annotations
from ui_common import notifications

from .component import MenuComponent
from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP
from PySide6.QtWidgets import QInputDialog
from screen_selector.selector.domain.models import Edge, EdgeEndpoint, ScreenElement
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.ui.relation_creation_dialog import (
    choose_relation_creation,
)
from .ordering import _subject_sort_key
import logging

logger = logging.getLogger(__name__)


class RelationsMenuActions(MenuComponent):
    def __init__(self, context, notifications, policy):
        super().__init__(context)
        self.notifications = notifications
        self.policy = policy

    def _create_relation_from_anchor(self, anchor: SelectionSubject) -> None:
        owner = self.context
        if not isinstance(anchor, SelectionSubject) or anchor.is_none:
            logger.error(
                "ElementContextMenuController: invalid relation anchor: %r", anchor
            )
            return
        target = self._choose_relation_target(anchor)
        if target is None:
            return
        choice = choose_relation_creation(
            parent=owner.view, source=anchor, target=target
        )
        if choice is None:
            return
        canvas = owner.canvas
        creator = getattr(canvas, "create_subject_relation", None)
        if not callable(creator):
            logger.error("ElementContextMenuController: canvas relation API missing.")
            notifications.warning(
                owner.view,
                QCoreApplication.translate(
                    "ElementContextMenuController", "Связи недоступны"
                ),
                QCoreApplication.translate(
                    "ElementContextMenuController",
                    "CanvasController не поддерживает создание связей.",
                ),
            )
            return
        created = creator(choice.source, choice.target, edge_type=choice.edge_type)
        if not isinstance(created, Edge):
            logger.error(
                "ElementContextMenuController: relation was not created: %r -> %r",
                choice.source,
                choice.target,
            )
            notifications.warning(
                owner.view,
                QCoreApplication.translate(
                    "ElementContextMenuController", "Связь не создана"
                ),
                QCoreApplication.translate(
                    "ElementContextMenuController",
                    "Проверьте конечные точки, блокировки и активный режим.",
                ),
            )
            return
        owner.update_for_new_edge_selection(created.id)
        logger.info(
            "ElementContextMenuController: relation created from context menu: %s",
            created.id,
        )

    def _choose_relation_target(
        self, anchor: SelectionSubject
    ) -> SelectionSubject | None:
        owner = self.context
        options = self._relation_endpoint_options(anchor)
        if not options:
            logger.error(
                "ElementContextMenuController: no relation targets available for %r",
                anchor,
            )
            notifications.warning(
                owner.view,
                QCoreApplication.translate(
                    "ElementContextMenuController", "Связь не создана"
                ),
                QCoreApplication.translate(
                    "ElementContextMenuController",
                    "Нет доступных объектов для второй стороны связи.",
                ),
            )
            return None
        labels = [label for label, _subject in options]
        selected, ok = QInputDialog.getItem(
            owner.view,
            QCoreApplication.translate(
                "ElementContextMenuController", "Создание связи"
            ),
            QCoreApplication.translate(
                "ElementContextMenuController", "Вторая сторона связи:"
            ),
            labels,
            0,
            False,
        )
        if not ok:
            return None
        by_label = {label: subject for label, subject in options}
        subject = by_label.get(str(selected or ""))
        if subject is None:
            logger.error(
                "ElementContextMenuController: selected relation target missing: %s",
                selected,
            )
            notifications.warning(
                owner.view,
                QCoreApplication.translate(
                    "ElementContextMenuController", "Связь не создана"
                ),
                QCoreApplication.translate(
                    "ElementContextMenuController", "Выбранный объект не найден."
                ),
            )
        return subject

    def _relation_endpoint_options(
        self, anchor: SelectionSubject
    ) -> list[tuple[str, SelectionSubject]]:
        owner = self.context
        options: list[tuple[str, SelectionSubject]] = []
        elements_getter = getattr(owner, "_elements_map", None)
        elements = (
            elements_getter()
            if callable(elements_getter)
            else getattr(getattr(owner, "selection_manager", None), "elements", {})
        )
        if not isinstance(elements, dict):
            elements = {}
        for element_id, element in sorted(
            elements.items(), key=lambda item: _subject_sort_key(item[0])
        ):
            subject = SelectionSubject.element(str(element_id or ""))
            if subject.is_none or subject == anchor:
                continue
            if not isinstance(element, ScreenElement):
                continue
            options.append((self._relation_endpoint_label(subject), subject))
        features = owner._features_map()
        if not isinstance(features, dict):
            features = {}
        for feature_id, feature in sorted(
            features.items(),
            key=lambda item: (
                _subject_sort_key(getattr(item[1], "display_id", "")),
                str(getattr(item[1], "name", "") or ""),
                str(item[0]),
            ),
        ):
            subject = SelectionSubject.feature(str(feature_id or ""))
            if subject.is_none or subject == anchor:
                continue
            if feature is None:
                continue
            options.append((self._relation_endpoint_label(subject), subject))
        return options

    def _relation_endpoint_label(self, subject: SelectionSubject) -> str:
        owner = self.context
        formatter = getattr(owner, "_format_edge_endpoint", None)
        if callable(formatter):
            try:
                endpoint = EdgeEndpoint(subject.kind, subject.id)
                return str(formatter(endpoint))
            except Exception:
                logger.exception(
                    "ElementContextMenuController: failed to format endpoint %r",
                    subject,
                )
        return f"{subject.kind.value}:{subject.id}"

    def _edges_for_element_ids(self, element_ids: list[str]) -> list[Edge]:
        selected = {str(item) for item in element_ids if str(item or "")}
        edges = []
        for edge in self.context._edges_map().values():
            if not isinstance(edge, Edge):
                continue
            if (
                edge.source.kind.value == "element"
                and edge.source.id in selected
                or (edge.target.kind.value == "element" and edge.target.id in selected)
            ):
                edges.append(edge)
        return edges

    def _edges_for_feature_ids(self, feature_ids: list[str]) -> list[Edge]:
        selected = {str(item) for item in feature_ids if str(item or "")}
        edges = []
        for edge in self.context._edges_map().values():
            if not isinstance(edge, Edge):
                continue
            if (
                edge.source.kind.value == "feature"
                and edge.source.id in selected
                or (edge.target.kind.value == "feature" and edge.target.id in selected)
            ):
                edges.append(edge)
        return edges

    def _delete_edges(self, edge_ids: list[str]) -> None:
        owner = self.context
        clean_ids = [str(edge_id) for edge_id in edge_ids if str(edge_id or "")]
        if not clean_ids:
            return
        if not self.policy._ensure_unlocked("edge", clean_ids):
            return
        service = owner._relation_service()
        if service is None:
            logger.error(
                "ElementContextMenuController: cannot delete edges; RelationService missing."
            )
            notifications.warning(
                owner.view,
                QCoreApplication.translate(
                    "ElementContextMenuController", "Связи недоступны"
                ),
                QCoreApplication.translate(
                    "ElementContextMenuController",
                    "Сервис связей не подключен. Подробности записаны в лог.",
                ),
            )
            return
        history_boundary = (
            owner._capture_canvas_project_history_boundary()
            if callable(
                getattr(owner, "_capture_canvas_project_history_boundary", None)
            )
            else (None, None, None)
        )
        removed: list[str] = []
        for edge_id in clean_ids:
            edge = service.remove_edge(edge_id)
            if edge is not None:
                removed.append(edge_id)
            else:
                logger.error(
                    "ElementContextMenuController: failed to delete edge %s", edge_id
                )
        if not removed:
            notifications.warning(
                owner.view,
                QCoreApplication.translate(
                    "ElementContextMenuController", "Не удалось удалить связи"
                ),
                QCoreApplication.translate(
                    "ElementContextMenuController",
                    "Ни одна связь не была удалена. Подробности записаны в лог.",
                ),
            )
            return
        self.notifications._mark_graph_changed()
        if callable(getattr(owner, "_record_canvas_project_history_boundary", None)):
            owner._record_canvas_project_history_boundary(
                *history_boundary, label=QT_TRANSLATE_NOOP("HistoryEntry", "Удалить связи")
            )
        logger.info("ElementContextMenuController: context edges deleted: %s", removed)
