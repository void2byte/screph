"""Assemble the same subject actions for Canvas and the inspector."""

from __future__ import annotations
from ui_common.agent_ui_hooks import add_message_action

from .component import MenuComponent
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QMenu
from screen_selector.selector.ui.cv_compute_actions import (
    add_deferred_compute_action,
    add_open_cv_binding_action,
)
from screen_selector.selector.domain.image_capture_frame import is_image_capture_frame
from screen_selector.selector.domain.selection_area import (
    is_selection_area,
    is_structural_selection_area,
)
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.ui.context_menu import (
    add_owned_submenu,
    popup_context_menu,
)
import logging

logger = logging.getLogger(__name__)
from .labels import LabelsMenuActions
from .notifications import NotificationsMenuActions
from .policy import PolicyMenuActions
from .selection_set import SelectionSetMenuActions
from .areas import AreasMenuActions
from .modules import ModulesMenuActions
from .mutations import MutationsMenuActions
from .relations import RelationsMenuActions


class SubjectMenuPresenter(MenuComponent):
    def __init__(self, context):
        super().__init__(context)
        self.labels = LabelsMenuActions(context)
        self.notifications = NotificationsMenuActions(context)
        self.policy = PolicyMenuActions(context)
        self.selection_set = SelectionSetMenuActions(context)
        self.areas = AreasMenuActions(context, self.notifications, self.policy)
        self.modules = ModulesMenuActions(context, self.labels)
        self.mutations = MutationsMenuActions(
            context, self.labels, self.notifications, self.policy
        )
        self.relations = RelationsMenuActions(context, self.notifications, self.policy)

    def show_menu(
        self, anchor_element_id: str, selected_element_ids: object, global_pos: object
    ) -> None:
        owner = self.context
        anchor_id = str(anchor_element_id or "")
        elements = getattr(owner.selection_manager, "elements", {})
        features = owner._features_map()
        if anchor_id in owner._edges_map():
            owner.canvas.edge_controller.show_edge_context_menu(anchor_id, global_pos)
            return
        # A message takes the whole selection, frames and features together.
        named = [
            {"object_kind": kind, "id": str(item)}
            for item in dict.fromkeys(selected_element_ids or [anchor_id])
            for kind, items in (
                ("element", elements),
                ("feature", features),
                ("edge", owner._edges_map()),
            )
            if str(item) in items
        ]
        if anchor_id in features:
            selected_feature_ids = [
                str(item)
                for item in selected_element_ids or []
                if str(item or "") in features
            ]
            if not selected_feature_ids:
                selected_feature_ids = [anchor_id]
            self._show_feature_menu(
                anchor_id, selected_feature_ids, named, global_pos
            )
            return
        selected_ids = [
            str(item)
            for item in selected_element_ids or []
            if str(item or "") in elements
        ]
        if not anchor_id or anchor_id not in elements:
            logger.error(
                "ElementContextMenuController: context menu requested for missing element: %s",
                anchor_element_id,
            )
            return
        if not selected_ids:
            selected_ids = [anchor_id]
        menu = QMenu(owner.view)
        multi = len(selected_ids) > 1
        title = (
            QCoreApplication.translate(
                "ElementContextMenuController", "Элементы: {count}"
            ).format(count=len(selected_ids))
            if multi
            else self.labels._element_menu_label(anchor_id)
        )
        title_action = menu.addAction(title)
        title_action.setEnabled(False)
        menu.addSeparator()
        select_action = menu.addAction(
            QCoreApplication.translate("ElementContextMenuController", "Выбрать")
        )
        select_action.setObjectName("subjectMenuSelect")
        select_action.triggered.connect(
            lambda _checked=False, eid=anchor_id: owner.on_element_selected_from_tree(
                eid
            )
        )
        add_message_action(menu, owner.view, named)
        relation_action = menu.addAction(
            QCoreApplication.translate(
                "ElementContextMenuController", "Создать связь..."
            )
        )
        relation_action.setObjectName("subjectMenuCreateRelation")
        relation_action.setEnabled(
            bool(
                self.relations._relation_endpoint_options(
                    SelectionSubject.element(anchor_id)
                )
            )
        )
        relation_action.triggered.connect(
            lambda _checked=False, eid=anchor_id: self.relations._create_relation_from_anchor(
                SelectionSubject.element(eid)
            )
        )
        if not multi and is_image_capture_frame(elements[anchor_id]):
            self.areas._add_frame_capture_actions(menu, anchor_id)
        elif not multi and is_structural_selection_area(elements[anchor_id]):
            self.areas._add_selection_area_actions(menu, anchor_id)
        if not multi:
            add_open_cv_binding_action(menu, owner.main_window, anchor_id)
            add_deferred_compute_action(menu, owner.main_window, anchor_id)
        from screen_selector.selector.ui.authoring.actions import add_authoring_actions

        add_authoring_actions(
            menu,
            owner.canvas,
            SelectionSubject.element(anchor_id),
            element_ids=selected_ids,
        )
        hide_action = menu.addAction(
            QCoreApplication.translate("ElementContextMenuController", "Скрыть дерево")
        )
        hide_action.triggered.connect(
            lambda _checked=False, ids=selected_ids: self.mutations._set_elements_visibility(
                ids, False
            )
        )
        show_action = menu.addAction(
            QCoreApplication.translate(
                "ElementContextMenuController", "Показать дерево"
            )
        )
        show_action.triggered.connect(
            lambda _checked=False, ids=selected_ids: self.mutations._set_elements_visibility(
                ids, True
            )
        )
        locked_element_ids = self.policy._locked_ids("element", selected_ids)
        lock_action = menu.addAction(
            QCoreApplication.translate("ElementContextMenuController", "Заблокировать")
        )
        lock_action.setEnabled(len(locked_element_ids) < len(selected_ids))
        lock_action.triggered.connect(
            lambda _checked=False, ids=selected_ids: self.mutations._set_objects_locked(
                "element", ids, True
            )
        )
        unlock_action = menu.addAction(
            QCoreApplication.translate("ElementContextMenuController", "Разблокировать")
        )
        unlock_action.setEnabled(bool(locked_element_ids))
        unlock_action.triggered.connect(
            lambda _checked=False, ids=selected_ids: self.mutations._set_objects_locked(
                "element", ids, False
            )
        )
        self.selection_set._add_selection_set_actions(menu)
        menu.addSeparator()
        self.modules._add_tree_module_menu(menu, anchor_id)
        menu.addSeparator()
        convert_action = menu.addAction(
            QCoreApplication.translate(
                "ElementContextMenuController", "Сделать областью"
            )
            if not multi
            else QCoreApplication.translate(
                "ElementContextMenuController", "Сделать областями"
            )
        )
        convert_action.setEnabled(
            any((not is_selection_area(elements[eid]) for eid in selected_ids))
            and (not self.policy._locked_ids("element", selected_ids))
        )
        convert_action.triggered.connect(
            lambda _checked=False, ids=selected_ids: self.mutations._convert_to_selection_areas(
                ids
            )
        )
        edges = self.relations._edges_for_element_ids(selected_ids)
        if len(edges) == 1:
            edge = edges[0]
            edge_action = menu.addAction(
                QCoreApplication.translate(
                    "ElementContextMenuController", "Удалить связь: {label}"
                ).format(label=self.labels._edge_menu_label(edge))
            )
            edge_action.setObjectName("subjectMenuDeleteRelation")
            edge_action.setData(edge.id)
            edge_action.triggered.connect(
                lambda _checked=False, eid=edge.id: self.relations._delete_edges([eid])
            )
            edge_action.setEnabled(not self.policy._locked_ids("edge", [edge.id]))
        elif len(edges) > 1:
            edges_menu = add_owned_submenu(
                menu,
                QCoreApplication.translate(
                    "ElementContextMenuController", "Удалить связи"
                ),
            )
            all_action = edges_menu.addAction(
                QCoreApplication.translate(
                    "ElementContextMenuController", "Удалить все связи ({count})"
                ).format(count=len(edges))
            )
            edges_menu.setObjectName("subjectMenuRelations")
            all_action.setObjectName("subjectMenuDeleteAllRelations")
            all_action.triggered.connect(
                lambda _checked=False, eids=[
                    edge.id for edge in edges
                ]: self.relations._delete_edges(eids)
            )
            all_action.setEnabled(
                not self.policy._locked_ids("edge", [edge.id for edge in edges])
            )
            edges_menu.addSeparator()
            for edge in edges:
                action = edges_menu.addAction(self.labels._edge_menu_label(edge))
                action.setObjectName("subjectMenuDeleteRelation")
                action.setData(edge.id)
                action.triggered.connect(
                    lambda _checked=False, eid=edge.id: self.relations._delete_edges(
                        [eid]
                    )
                )
                action.setEnabled(not self.policy._locked_ids("edge", [edge.id]))
        else:
            no_edges_action = menu.addAction(
                QCoreApplication.translate("ElementContextMenuController", "Связей нет")
            )
            no_edges_action.setObjectName("subjectMenuNoRelations")
            no_edges_action.setEnabled(False)
        menu.addSeparator()
        delete_action = menu.addAction(
            QCoreApplication.translate("ElementContextMenuController", "Удалить")
            if not multi
            else QCoreApplication.translate(
                "ElementContextMenuController", "Удалить выбранные ({count})"
            ).format(count=len(selected_ids))
        )
        if any(
            (
                elements[key].properties.get("learning_dataset_receipt")
                for key in selected_ids
            )
        ):
            delete_action.setText(
                QCoreApplication.translate(
                    "ElementContextMenuController", "Удалить только рамки с канваса"
                )
                if multi
                else QCoreApplication.translate(
                    "ElementContextMenuController", "Удалить только рамку с канваса"
                )
            )
            delete_action.setToolTip(
                QCoreApplication.translate(
                    "ElementContextMenuController",
                    "Разметка и изображения в датасете сохранятся. Для их удаления используйте команды датасета.",
                )
            )
        delete_action.triggered.connect(
            lambda _checked=False, ids=selected_ids: self.mutations._delete_elements(
                ids
            )
        )
        delete_action.setEnabled(not self.policy._locked_ids("element", selected_ids))
        menu.addSeparator()
        expand_action = menu.addAction(
            QCoreApplication.translate(
                "ElementContextMenuController", "Развернуть поддерево"
            )
        )
        expand_action.triggered.connect(
            lambda _checked=False, eid=anchor_id: self._expand_tree_item(eid, True)
        )
        collapse_action = menu.addAction(
            QCoreApplication.translate(
                "ElementContextMenuController", "Свернуть поддерево"
            )
        )
        collapse_action.triggered.connect(
            lambda _checked=False, eid=anchor_id: self._expand_tree_item(eid, False)
        )
        refresh_action = menu.addAction(
            QCoreApplication.translate(
                "ElementContextMenuController", "Обновить список"
            )
        )
        refresh_action.triggered.connect(
            lambda _checked=False: owner.refresh_element_tree()
        )
        logger.info(
            "ElementContextMenuController: popup element context menu anchor=%s selected=%s multi=%s",
            anchor_id,
            selected_ids,
            multi,
        )
        popup_context_menu(menu, global_pos)

    def _show_feature_menu(
        self,
        feature_id: str,
        selected_feature_ids: list[str],
        named: list[dict[str, str]],
        global_pos: object,
    ) -> None:
        owner = self.context
        features = owner._features_map()
        feature = features.get(feature_id)
        if not feature:
            return
        selected_ids = [
            str(item) for item in selected_feature_ids if str(item or "") in features
        ]
        if not selected_ids:
            selected_ids = [feature_id]
        multi = len(selected_ids) > 1
        menu = QMenu(owner.view)
        from screen_selector.selector.ui.authoring.actions import add_authoring_actions

        add_authoring_actions(
            menu,
            owner.canvas,
            SelectionSubject.feature(feature_id),
            feature_ids=selected_ids,
        )
        display_name = (
            getattr(feature, "display_name", None)
            or getattr(feature, "name", None)
            or feature_id
        )
        title = (
            QCoreApplication.translate(
                "ElementContextMenuController", "Признаки: {count}"
            ).format(count=len(selected_ids))
            if multi
            else QCoreApplication.translate(
                "ElementContextMenuController", "Признак: {name}"
            ).format(name=display_name)
        )
        title_action = menu.addAction(title)
        title_action.setEnabled(False)
        menu.addSeparator()
        select_action = menu.addAction(
            QCoreApplication.translate("ElementContextMenuController", "Выбрать")
        )
        select_action.setObjectName("subjectMenuSelect")
        select_action.triggered.connect(
            lambda _checked=False, fid=feature_id: owner.on_feature_selected_from_tree(
                fid
            )
        )
        add_message_action(menu, owner.view, named)
        menu.addSeparator()
        relation_action = menu.addAction(
            QCoreApplication.translate(
                "ElementContextMenuController", "Создать связь..."
            )
        )
        relation_action.setObjectName("subjectMenuCreateRelation")
        relation_action.setEnabled(
            bool(
                self.relations._relation_endpoint_options(
                    SelectionSubject.feature(feature_id)
                )
            )
        )
        relation_action.triggered.connect(
            lambda _checked=False, fid=feature_id: self.relations._create_relation_from_anchor(
                SelectionSubject.feature(fid)
            )
        )
        canvas = owner.canvas
        visible_checker = getattr(canvas, "is_feature_visible", None)
        feature_visibility = {
            item_id: (
                bool(visible_checker(item_id)) if callable(visible_checker) else True
            )
            for item_id in selected_ids
        }
        hide_action = menu.addAction(
            QCoreApplication.translate("ElementContextMenuController", "Скрыть")
        )
        hide_action.setEnabled(any(feature_visibility.values()))
        hide_action.triggered.connect(
            lambda _checked=False, ids=selected_ids: self.mutations._set_features_visibility(
                ids, False
            )
        )
        show_action = menu.addAction(
            QCoreApplication.translate("ElementContextMenuController", "Показать")
        )
        show_action.setEnabled(not all(feature_visibility.values()))
        show_action.triggered.connect(
            lambda _checked=False, ids=selected_ids: self.mutations._set_features_visibility(
                ids, True
            )
        )
        locked_feature_ids = self.policy._locked_ids("feature", selected_ids)
        lock_action = menu.addAction(
            QCoreApplication.translate("ElementContextMenuController", "Заблокировать")
        )
        lock_action.setEnabled(len(locked_feature_ids) < len(selected_ids))
        lock_action.triggered.connect(
            lambda _checked=False, ids=selected_ids: self.mutations._set_objects_locked(
                "feature", ids, True
            )
        )
        unlock_action = menu.addAction(
            QCoreApplication.translate("ElementContextMenuController", "Разблокировать")
        )
        unlock_action.setEnabled(bool(locked_feature_ids))
        unlock_action.triggered.connect(
            lambda _checked=False, ids=selected_ids: self.mutations._set_objects_locked(
                "feature", ids, False
            )
        )
        self.selection_set._add_selection_set_actions(menu)
        owned_ids = [
            item_id
            for item_id in selected_ids
            if str(getattr(features[item_id], "owner_element_id", "") or "")
        ]
        detach_action = menu.addAction(
            QCoreApplication.translate(
                "ElementContextMenuController", "Отсоединить от владельца"
            )
        )
        detach_action.setEnabled(
            bool(owned_ids) and (not self.policy._locked_ids("feature", owned_ids))
        )
        detach_action.triggered.connect(
            lambda _checked=False, ids=owned_ids: self.mutations._detach_feature_owners(
                ids
            )
        )
        edges = self.relations._edges_for_feature_ids(selected_ids)
        if edges:
            edges_menu = add_owned_submenu(
                menu,
                QCoreApplication.translate(
                    "ElementContextMenuController", "Удалить связи"
                ),
            )
            all_action = edges_menu.addAction(
                QCoreApplication.translate(
                    "ElementContextMenuController", "Удалить все связи ({count})"
                ).format(count=len(edges))
            )
            edges_menu.setObjectName("subjectMenuRelations")
            all_action.setObjectName("subjectMenuDeleteAllRelations")
            all_action.setEnabled(
                not self.policy._locked_ids("edge", [edge.id for edge in edges])
            )
            all_action.triggered.connect(
                lambda _checked=False, edge_ids=[
                    edge.id for edge in edges
                ]: self.relations._delete_edges(edge_ids)
            )
            edges_menu.addSeparator()
            for edge in edges:
                action = edges_menu.addAction(self.labels._edge_menu_label(edge))
                action.setObjectName("subjectMenuDeleteRelation")
                action.setData(edge.id)
                action.setEnabled(not self.policy._locked_ids("edge", [edge.id]))
                action.triggered.connect(
                    lambda _checked=False, edge_id=edge.id: self.relations._delete_edges(
                        [edge_id]
                    )
                )
        else:
            no_edges_action = menu.addAction(
                QCoreApplication.translate("ElementContextMenuController", "Связей нет")
            )
            no_edges_action.setObjectName("subjectMenuNoRelations")
            no_edges_action.setEnabled(False)
        menu.addSeparator()
        delete_action = menu.addAction(
            QCoreApplication.translate("ElementContextMenuController", "Удалить")
            if not multi
            else QCoreApplication.translate(
                "ElementContextMenuController", "Удалить выбранные ({count})"
            ).format(count=len(selected_ids))
        )
        delete_action.setEnabled(not self.policy._locked_ids("feature", selected_ids))
        delete_action.triggered.connect(
            lambda _checked=False, ids=selected_ids: self.mutations._delete_features(
                ids
            )
        )
        popup_context_menu(menu, global_pos)

    def _expand_tree_item(self, element_id: str, expanded: bool) -> None:
        self.context.expand_tree_item(element_id, expanded)
