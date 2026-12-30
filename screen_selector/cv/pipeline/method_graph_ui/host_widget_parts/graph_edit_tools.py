from __future__ import annotations

from ui_common import notifications

import logging
from collections import defaultdict

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication, QInputDialog, QMenu

from ....methods.core.registry import get_method_by_step_type
from ..catalog import get_graph_node_authoring_catalog, graph_spec_cv_mode
from ..clipboard import clipboard_text_to_package
from ..comment_frame_dialog import CommentFrameDialog
from ..comment_frames import (
    add_comment_frame,
    create_comment_frame_from_nodes,
    find_comment_frame,
    get_comment_frames,
    remove_comment_frame,
    update_comment_frame,
)
from ..connection_impact import preview_graph_connection_impact
from ..edit_ops import (
    add_graph_node,
    connect_graph_nodes,
    disconnect_graph_edge,
    remove_graph_node,
    unavailable_graph_inputs,
    update_graph_node,
)
from ..lock_state import is_comment_frame_locked, is_graph_node_locked
from ..mutation_service import (
    GraphIdentityPolicy,
    GraphMutationRejected,
    clone_graph_spec,
)
from ..node_settings_dialog import AdvancedMethodNodeSettingsDialog
from ..text_formatting import plain_tooltip_html
from ...registry import merge_params_with_defaults
from screen_selector.cv.pipeline.method_graph_ui.control_presentation import control_title

logger = logging.getLogger(__name__)


class MethodFlowGraphEditMethods:
    """Methods composed explicitly into the method-flow host."""
    def _on_graph_view_node_context_menu(self, node_id: str, global_pos) -> None:
        node = next(
            (
                item
                for item in (self._graph_spec.nodes or [])
                if str(item.id or "") == str(node_id or "")
            ),
            None,
        )
        if node is None:
            logger.debug("node context menu requested for missing node_id=%s", node_id)
            return
        logger.debug(
            "node context menu node_id=%s title=%s selected_nodes=%d selected_edges=%d selected_frames=%d",
            str(node.id or ""),
            str(node.title or ""),
            len(self.graph_view.get_selected_nodes()),
            len(self.graph_view.get_selected_edges()),
            len(self.graph_view.get_selected_comment_frames()),
        )
        self._show_selection_actions_menu(global_pos, focus_node_id=str(node.id or ""))


    def _on_graph_view_edge_context_menu(self, edge_id: str, global_pos) -> None:
        edge = self._find_edge_by_id(edge_id)
        if edge is None:
            logger.debug("edge context menu requested for missing edge_id=%s", edge_id)
            return
        logger.debug(
            "edge context menu edge_id=%s source=%s target=%s",
            str(edge.id or ""),
            str(edge.source_node_id or ""),
            str(edge.target_node_id or ""),
        )
        locked = self._is_graph_node_locked(str(edge.source_node_id or "")) or self._is_graph_node_locked(
            str(edge.target_node_id or "")
        )
        menu = QMenu(self)
        reroute_action = None
        if self._edge_kind(edge) in {"image", "mask", "contours"}:
            reroute_action = menu.addAction(QCoreApplication.translate('MethodFlowGraphEditTools', "Вставить reroute"))
            menu.addSeparator()
        delete_action = menu.addAction(QCoreApplication.translate('MethodFlowGraphEditTools', "Удалить связь"))
        if locked:
            if reroute_action is not None:
                reroute_action.setEnabled(False)
            delete_action.setEnabled(False)
        chosen = menu.exec(global_pos)
        if chosen == reroute_action:
            self._insert_reroute_for_edge(edge_id)
        elif chosen == delete_action:
            result = disconnect_graph_edge(self._graph_spec, edge.id)
            if not result.ok:
                notifications.warning(self, QCoreApplication.translate('MethodFlowGraphEditTools', "Невозможно разъединить"), result.message)
                return
            self.graph_view.set_graph_spec(self._graph_spec)
            if not self._record_history("Delete connection"):
                return
            self.set_status_message(result.message or QCoreApplication.translate('MethodFlowGraphEditTools', "Связь графа обработки удалена"))
            self.refresh_view()
            self.changed.emit()


    def _on_graph_view_comment_frame_context_menu(self, frame_id: str, global_pos) -> None:
        frame = self._find_comment_frame_by_id(frame_id)
        if frame is None:
            logger.debug("comment frame context menu requested for missing frame_id=%s", frame_id)
            return
        logger.debug(
            "comment frame context menu frame_id=%s title=%s",
            str(frame.id or ""),
            str(frame.title or ""),
        )
        locked = is_comment_frame_locked(frame)
        menu = QMenu(self)
        edit_action = menu.addAction(QCoreApplication.translate('MethodFlowGraphEditTools', "Редактировать группу/комментарий..."))
        lock_action = menu.addAction(
            QCoreApplication.translate('MethodFlowGraphEditTools', "Разблокировать группу/комментарий") if locked else QCoreApplication.translate('MethodFlowGraphEditTools', "Заблокировать группу/комментарий")
        )
        delete_action = menu.addAction(QCoreApplication.translate('MethodFlowGraphEditTools', "Удалить группу/комментарий"))
        edit_action.setEnabled(not locked)
        delete_action.setEnabled(not locked)
        chosen = menu.exec(global_pos)
        if chosen == edit_action:
            self._edit_comment_frame(frame_id)
        elif chosen == lock_action:
            self._set_comment_frame_locked(frame_id, not locked)
            self.graph_view.set_graph_spec(self._graph_spec)
            self.graph_view.select_comment_frame(frame_id)
            if not self._record_history(
                "Unlock group/comment" if locked else "Lock group/comment"
            ):
                return
            self.set_status_message(
                QCoreApplication.translate('MethodFlowGraphEditTools', "Группа/комментарий разблокированы")
                if locked
                else QCoreApplication.translate('MethodFlowGraphEditTools', "Группа/комментарий заблокированы")
            )
            self.refresh_view()
            self.changed.emit()
        elif chosen == delete_action:
            self._delete_comment_frame(frame_id)


    def _on_graph_view_canvas_context_menu(self, global_pos) -> None:
        logger.debug(
            "canvas context menu requested selected_nodes=%d selected_edges=%d selected_frames=%d",
            len(self.graph_view.get_selected_nodes()),
            len(self.graph_view.get_selected_edges()),
            len(self.graph_view.get_selected_comment_frames()),
        )
        menu = QMenu(self)
        quick_add_action = menu.addAction(QCoreApplication.translate('MethodFlowGraphEditTools', "Быстро добавить..."))
        snippets_action = menu.addAction(QCoreApplication.translate('MethodFlowGraphEditTools', "Вставить фрагмент..."))
        recent_snippet_actions = {}
        recent_snippets = self._recent_snippets(limit=5)
        if recent_snippets:
            recent_menu = menu.addMenu(QCoreApplication.translate('MethodFlowGraphEditTools', "Вставить недавний фрагмент"))
            for snippet in recent_snippets:
                action = recent_menu.addAction(str(snippet.title or snippet.snippet_id or QCoreApplication.translate('MethodFlowGraphEditTools', "Фрагмент")))
                action.setToolTip(
                    plain_tooltip_html(
                        str(snippet.description or "").strip() or QCoreApplication.translate('MethodFlowGraphEditTools', "Недавний фрагмент")
                    )
                )
                recent_snippet_actions[action] = str(snippet.snippet_id or "")
        add_action = menu.addAction(QCoreApplication.translate('MethodFlowGraphEditTools', "Добавить узел..."))
        paste_action = menu.addAction(QCoreApplication.translate('MethodFlowGraphEditTools', "Вставить"))
        add_group_action = menu.addAction(QCoreApplication.translate('MethodFlowGraphEditTools', "Добавить группу/комментарий..."))
        paste_action.setEnabled(
            clipboard_text_to_package(QApplication.clipboard().text()) is not None
        )
        selected_nodes = self.graph_view.get_selected_nodes()
        frame_selection_action = None
        if selected_nodes:
            frame_selection_action = menu.addAction(QCoreApplication.translate('MethodFlowGraphEditTools', "Создать frame из выбора"))
        auto_layout_action = menu.addAction(QCoreApplication.translate('MethodFlowGraphEditTools', "Автораскладка"))
        chosen = menu.exec(global_pos)
        scene_pos = self.graph_view.view.mapToScene(self.graph_view.view.mapFromGlobal(global_pos))
        if chosen == quick_add_action:
            self._open_quick_add_dialog(scene_pos=scene_pos)
        elif chosen == snippets_action:
            self._open_snippet_dialog(scene_pos=scene_pos)
        elif chosen in recent_snippet_actions:
            self._insert_snippet(recent_snippet_actions[chosen], scene_pos=scene_pos)
        elif chosen == add_action:
            self._on_add_node_clicked()
        elif chosen == paste_action:
            self._paste_clipboard_items(scene_pos=scene_pos)
        elif chosen == add_group_action:
            self._open_add_comment_frame_dialog(scene_pos=scene_pos)
        elif chosen == frame_selection_action:
            self._create_frame_from_selection()
        elif chosen == auto_layout_action:
            self._on_auto_layout_clicked()


    def _open_add_comment_frame_dialog(self, *, scene_pos=None) -> None:
        position = self._suggest_new_group_position(scene_pos=scene_pos)
        dialog = CommentFrameDialog(self)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        title, comment, size, color = dialog.get_result()
        result = add_comment_frame(
            self._graph_spec,
            title=title,
            comment=comment,
            position=position,
            size=size,
            color=color,
        )
        if not result.ok or result.frame is None:
            notifications.warning(
                self,
                QCoreApplication.translate('MethodFlowGraphEditTools', "Невозможно добавить группу"),
                result.message or QCoreApplication.translate('MethodFlowGraphEditTools', "Не удалось добавить frame группы/комментария."),
            )
            return
        self.graph_view.set_graph_spec(self._graph_spec)
        self.graph_view.select_comment_frame(result.frame.id)
        if not self._record_history("Add group/comment"):
            return
        self.set_status_message(result.message or QCoreApplication.translate('MethodFlowGraphEditTools', "Frame группы/комментария добавлен"))
        self.refresh_view()
        self.changed.emit()


    def _create_frame_from_selection(self) -> None:
        selected_nodes = self.graph_view.get_selected_nodes()
        if not selected_nodes:
            notifications.information(
                self,
                QCoreApplication.translate('MethodFlowGraphEditTools', "Создать frame"),
                QCoreApplication.translate('MethodFlowGraphEditTools', "Сначала выберите один или несколько узлов."),
            )
            return
        result = create_comment_frame_from_nodes(
            self._graph_spec,
            [str(node.id or "") for node in selected_nodes],
        )
        if not result.ok or result.frame is None:
            notifications.warning(self, QCoreApplication.translate('MethodFlowGraphEditTools', "Невозможно создать frame"), result.message)
            return
        self.graph_view.set_graph_spec(self._graph_spec)
        self.graph_view.select_comment_frame(result.frame.id)
        if not self._record_history("Create frame from selection"):
            return
        self.set_status_message(result.message or QCoreApplication.translate('MethodFlowGraphEditTools', "Frame создан из выделения"))
        self.refresh_view()
        self.changed.emit()


    def _edit_comment_frame(self, frame_id: str) -> None:
        frame = self._find_comment_frame_by_id(frame_id)
        if frame is None:
            return
        if is_comment_frame_locked(frame):
            self.set_status_message(QCoreApplication.translate('MethodFlowGraphEditTools', "Разблокируйте группу/комментарий перед редактированием"))
            return
        base_spec, expectation = self._capture_graph_mutation_base()
        base_frame = find_comment_frame(base_spec, frame_id)
        if base_frame is None:
            return
        dialog = CommentFrameDialog(
            self,
            title=str(base_frame.title or ""),
            comment=str(base_frame.comment or ""),
            width=int(base_frame.size[0]),
            height=int(base_frame.size[1]),
            color=str(base_frame.color or ""),
        )
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        title, comment, size, color = dialog.get_result()
        result = update_comment_frame(
            base_spec,
            frame_id,
            title=title,
            comment=comment,
            size=size,
            color=color,
        )
        if not result.ok:
            notifications.warning(self, QCoreApplication.translate('MethodFlowGraphEditTools', "Невозможно обновить группу"), result.message)
            return
        try:
            prepared = self._commit_graph_candidate(
                base_spec,
                base_spec=self._committed_graph_spec,
                message="Update group/comment",
                origin="ui",
                operation="update_comment_frame",
                identity_policy=GraphIdentityPolicy.PRESERVE,
                expectation=expectation,
                record_history=True,
            )
        except GraphMutationRejected:
            notifications.warning(
                self,
                QCoreApplication.translate('MethodFlowGraphEditTools', "Группа была изменена"),
                QCoreApplication.translate('MethodFlowGraphEditTools',
                    "Граф изменился, пока диалог был открыт. "
                    "Откройте настройки группы ещё раз."
                ),
            )
            return
        if not prepared.changed:
            return
        self.graph_view.select_comment_frame(frame_id)
        self.set_status_message(result.message or QCoreApplication.translate('MethodFlowGraphEditTools', "Группа/комментарий обновлены"))
        self.refresh_view()
        self.changed.emit()


    def _delete_comment_frame(self, frame_id: str) -> None:
        if self._is_comment_frame_locked(frame_id):
            self.set_status_message(QCoreApplication.translate('MethodFlowGraphEditTools', "Разблокируйте группу/комментарий перед удалением"))
            return
        result = remove_comment_frame(self._graph_spec, frame_id)
        if not result.ok:
            notifications.warning(self, QCoreApplication.translate('MethodFlowGraphEditTools', "Невозможно удалить группу"), result.message)
            return
        self.graph_view.set_graph_spec(self._graph_spec)
        if not self._record_history("Delete group/comment"):
            return
        self.set_status_message(result.message or QCoreApplication.translate('MethodFlowGraphEditTools', "Группа/комментарий удалены"))
        self.refresh_view()
        self.changed.emit()


    def _find_node_by_id(self, node_id: str):
        target_id = str(node_id or "").strip()
        for item in (self._graph_spec.nodes or []):
            if str(item.id or "") == target_id:
                return item
        return None


    def _find_edge_by_id(self, edge_id: str):
        target_id = str(edge_id or "").strip()
        for item in (self._graph_spec.edges or []):
            if str(item.id or "") == target_id:
                return item
        return None


    def _find_comment_frame_by_id(self, frame_id: str):
        return find_comment_frame(self._graph_spec, frame_id)


    def _choose_detach_edge_for_output(self, node_id: str, port_key: str, edges, global_pos) -> str:
        source_node = self._find_node_by_id(node_id)
        menu = QMenu(self)
        action_to_edge_id: dict[object, str] = {}
        reconnect_label = QCoreApplication.translate(
            'MethodFlowGraphEditTools',
            'Отсоединить/переподключить',
        )
        for number, edge in enumerate(edges, 1):
            target_node = self._find_node_by_id(str(getattr(edge, "target_node_id", "") or ""))
            label = (
                f"{number}. {reconnect_label} -> "
                f"{getattr(target_node, 'title', getattr(edge, 'target_node_id', ''))}:"
                f"{str(getattr(edge, 'target_port_key', '') or '')}"
            )
            action = menu.addAction(label)
            action.setToolTip(
                QCoreApplication.translate('MethodFlowGraphEditTools', "Отсоединить или переподключить только эту downstream-связь от выбранного fan-out выхода.")
            )
            action_to_edge_id[action] = str(getattr(edge, "id", "") or "")

        if source_node is not None:
            menu.setToolTipsVisible(True)
            menu.setTitle(f"{source_node.title}:{port_key}")

        chosen = menu.exec(global_pos)
        return str(action_to_edge_id.get(chosen) or "")


    def _edge_kind(self, edge) -> str:
        if edge is None:
            return ""
        source = self._find_node_by_id(str(getattr(edge, "source_node_id", "") or ""))
        for port in (getattr(source, "outputs", ()) or ()):
            if str(getattr(port, "key", "") or "") == str(getattr(edge, "source_port_key", "") or ""):
                return str(getattr(port, "kind", "") or "")
        target = self._find_node_by_id(str(getattr(edge, "target_node_id", "") or ""))
        for port in (getattr(target, "inputs", ()) or ()):
            if str(getattr(port, "key", "") or "") == str(getattr(edge, "target_port_key", "") or ""):
                return str(getattr(port, "kind", "") or "")
        return ""


    def _insert_reroute_for_edge(self, edge_id: str) -> None:
        edge = self._find_edge_by_id(edge_id)
        if edge is None:
            return
        if self._is_graph_node_locked(str(edge.source_node_id or "")) or self._is_graph_node_locked(
            str(edge.target_node_id or "")
        ):
            self.set_status_message(QCoreApplication.translate('MethodFlowGraphEditTools', "Разблокируйте связанные узлы перед вставкой reroute"))
            return
        reroute_type_map = {
            "image": "reroute_image",
            "mask": "reroute_mask",
            "contours": "reroute_contours",
        }
        kind = self._edge_kind(edge)
        reroute_type = reroute_type_map.get(kind)
        if not reroute_type:
            notifications.information(
                self,
                QCoreApplication.translate('MethodFlowGraphEditTools', "Вставить reroute"),
                QCoreApplication.translate('MethodFlowGraphEditTools', "Reroute сейчас доступен только для связей image, mask и contours."),
            )
            return
        source = self._find_node_by_id(edge.source_node_id)
        target = self._find_node_by_id(edge.target_node_id)
        source_pos = getattr(source, "position", (80.0, 80.0))
        target_pos = getattr(target, "position", (360.0, 80.0))
        position = (
            (float(source_pos[0]) + float(target_pos[0])) * 0.5,
            (float(source_pos[1]) + float(target_pos[1])) * 0.5,
        )

        graph_candidate = clone_graph_spec(self._committed_graph_spec)
        candidate_edge = next(
            (
                item
                for item in graph_candidate.edges
                if str(item.id or "") == str(edge.id or "")
            ),
            None,
        )
        if candidate_edge is None:
            notifications.warning(
                self,
                QCoreApplication.translate('MethodFlowGraphEditTools', "Вставить reroute"),
                QCoreApplication.translate('MethodFlowGraphEditTools', "Связь больше не существует в текущем графе."),
            )
            return
        disconnect_result = disconnect_graph_edge(graph_candidate, candidate_edge.id)
        if not disconnect_result.ok:
            notifications.warning(self, QCoreApplication.translate('MethodFlowGraphEditTools', "Вставить reroute"), disconnect_result.message)
            return
        add_result = add_graph_node(graph_candidate, reroute_type, position=position)
        reroute_node = add_result.node
        if not add_result.ok or reroute_node is None:
            notifications.warning(
                self,
                QCoreApplication.translate('MethodFlowGraphEditTools', "Вставить reroute"),
                add_result.message or QCoreApplication.translate('MethodFlowGraphEditTools', "Не удалось добавить узел reroute."),
            )
            return
        input_key = str(reroute_node.inputs[0].key or "") if reroute_node.inputs else ""
        output_key = str(reroute_node.outputs[0].key or "") if reroute_node.outputs else ""
        first_connect = connect_graph_nodes(
            graph_candidate,
            source_node_id=candidate_edge.source_node_id,
            source_port_key=candidate_edge.source_port_key,
            target_node_id=reroute_node.id,
            target_port_key=input_key,
        )
        second_connect = connect_graph_nodes(
            graph_candidate,
            source_node_id=reroute_node.id,
            source_port_key=output_key,
            target_node_id=candidate_edge.target_node_id,
            target_port_key=candidate_edge.target_port_key,
        )
        if not first_connect.ok or not second_connect.ok:
            notifications.warning(
                self,
                QCoreApplication.translate('MethodFlowGraphEditTools', "Вставить reroute"),
                first_connect.message if not first_connect.ok else second_connect.message,
            )
            return
        self._commit_graph_candidate(
            graph_candidate,
            base_spec=self._committed_graph_spec,
            message="Insert reroute",
            origin="ui",
            operation="insert_reroute",
            identity_policy=GraphIdentityPolicy.PRESERVE,
            record_history=True,
        )
        self.graph_view.select_node(reroute_node.id)
        self.set_status_message(QCoreApplication.translate('MethodFlowGraphEditTools', "Reroute вставлен"))
        self.refresh_view()
        self.changed.emit()


    def _rename_graph_node(self, node_id: str) -> None:
        node = self._find_node_by_id(node_id)
        if node is None:
            return
        if is_graph_node_locked(node):
            self.set_status_message(QCoreApplication.translate('MethodFlowGraphEditTools', "Разблокируйте узел перед переименованием"))
            return
        base_spec, expectation = self._capture_graph_mutation_base()
        base_node = next(
            (
                item
                for item in base_spec.nodes
                if str(item.id or "") == str(node_id or "")
            ),
            None,
        )
        if base_node is None:
            return
        text, ok = QInputDialog.getText(
            self,
            QCoreApplication.translate('MethodFlowGraphEditTools', "Переименовать узел"),
            QCoreApplication.translate('MethodFlowGraphEditTools', "Отображаемое название"),
            text=str(base_node.title or base_node.node_type or ""),
        )
        if not ok:
            return
        result = update_graph_node(base_spec, node_id, title=str(text or ""))
        if not result.ok:
            notifications.warning(self, QCoreApplication.translate('MethodFlowGraphEditTools', "Невозможно переименовать узел"), result.message)
            return
        try:
            prepared = self._commit_graph_candidate(
                base_spec,
                base_spec=self._committed_graph_spec,
                message="Rename node",
                origin="ui",
                operation="rename_node",
                identity_policy=GraphIdentityPolicy.PRESERVE,
                expectation=expectation,
                record_history=True,
            )
        except GraphMutationRejected:
            notifications.warning(
                self,
                QCoreApplication.translate('MethodFlowGraphEditTools', "Узел был изменён"),
                QCoreApplication.translate('MethodFlowGraphEditTools',
                    "Граф изменился, пока диалог был открыт. "
                    "Повторите переименование."
                ),
            )
            return
        if not prepared.changed:
            return
        self.graph_view.select_node(node_id)
        self.set_status_message(QCoreApplication.translate('MethodFlowGraphEditTools', "Узел графа обработки переименован"))
        self.refresh_view()
        self.changed.emit()


    def _set_graph_node_enabled(self, node_id: str, enabled: bool) -> None:
        if self._is_graph_node_locked(node_id):
            self.set_status_message(QCoreApplication.translate('MethodFlowGraphEditTools', "Разблокируйте узел перед изменением его состояния"))
            return
        if not enabled and self._is_required_graph_node(node_id):
            self.set_status_message(
                QCoreApplication.translate('MethodFlowGraphEditTools', "Обязательные узлы «Входное изображение» и «Выход результата» всегда остаются включёнными")
            )
            return
        result = update_graph_node(self._graph_spec, node_id, enabled=bool(enabled))
        if not result.ok:
            notifications.warning(self, QCoreApplication.translate('MethodFlowGraphEditTools', "Невозможно обновить узел"), result.message)
            return
        self.graph_view.set_graph_spec(self._graph_spec)
        self.graph_view.select_node(node_id)
        if not self._record_history(
            "Enable node" if enabled else "Disable node"
        ):
            return
        self.set_status_message(QCoreApplication.translate('MethodFlowGraphEditTools', "Узел графа обработки обновлён"))
        self.refresh_view()
        self.changed.emit()


    def edit_node_param(self, node_id: str, name: str, value) -> None:
        """Edit one parameter from another view of this graph (its card on Canvas)."""
        node = self._find_node_by_id(node_id)
        if node is None or is_graph_node_locked(node):
            return
        cv_mode = graph_spec_cv_mode(self._committed_graph_spec)
        params = merge_params_with_defaults(node.node_type, dict(node.params or {}), cv_mode=cv_mode)
        params[name] = value

        def change(spec) -> None:
            result = update_graph_node(spec, node_id, params=params)
            if not result.ok:
                raise ValueError(result.message)

        prepared = self.mutate_graph_spec(
            change,
            mutation_operation="update_node_settings",
            mutation_message="Update node settings",
        )
        method = get_method_by_step_type(node.node_type, cv_mode=cv_mode)
        if prepared.changed and method is not None:
            method.remember_authoring_params(self._panel, {name: value}, cv_mode=cv_mode)

    def _create_node_settings_dialog(self, node_id: str):
        node = self._find_node_by_id(node_id)
        if node is None:
            return
        if is_graph_node_locked(node):
            self.set_status_message(QCoreApplication.translate('MethodFlowGraphEditTools', "Разблокируйте узел перед редактированием настроек"))
            return
        base_spec, expectation = self._capture_graph_mutation_base()
        base_node = next(
            (
                item
                for item in base_spec.nodes
                if str(item.id or "") == str(node_id or "")
            ),
            None,
        )
        if base_node is None:
            return
        from ..data_operation_widgets import value_fields_for_node
        value_fields = (value_fields_for_node(base_spec, node_id, self._runtime_snapshot())
                        if base_node.node_type in {"condition_value", "extract_value"} else [])
        dialog = AdvancedMethodNodeSettingsDialog(base_node, self, value_fields=value_fields)
        authority = {
            "base_spec": base_spec,
            "expectation": expectation,
        }

        def _apply_dialog_result(*, quiet=False) -> bool:
            try:
                title, enabled, params = dialog.get_result()
            except Exception as exc:
                if not quiet:
                    notifications.warning(self, QCoreApplication.translate('MethodFlowGraphEditTools', "Некорректные настройки"), str(exc))
                return False
            candidate = clone_graph_spec(authority["base_spec"])
            previous_params = dict(next(item for item in candidate.nodes if item.id == node_id).params)
            result = update_graph_node(
                candidate,
                node_id,
                title=title,
                enabled=enabled,
                params=params,
            )
            if not result.ok:
                if not quiet:
                    notifications.warning(self, QCoreApplication.translate('MethodFlowGraphEditTools', "Невозможно обновить узел"), result.message)
                return False
            try:
                prepared = self._commit_graph_candidate(
                    candidate,
                    base_spec=self._committed_graph_spec,
                    message="Update node settings",
                    origin="ui",
                    operation="update_node_settings",
                    identity_policy=GraphIdentityPolicy.PRESERVE,
                    expectation=authority["expectation"],
                    record_history=True,
                )
            except GraphMutationRejected:
                if not quiet:
                    notifications.warning(
                        self,
                        QCoreApplication.translate('MethodFlowGraphEditTools', "Настройки устарели"),
                        QCoreApplication.translate('MethodFlowGraphEditTools',
                            "Граф изменился, пока диалог был открыт. "
                            "Откройте настройки узла ещё раз."
                        ),
                    )
                return False
            authority["base_spec"], authority["expectation"] = (
                self._capture_graph_mutation_base()
            )
            if not prepared.changed:
                self.set_status_message(QCoreApplication.translate('MethodFlowGraphEditTools', "Настройки уже применены"))
                return True
            method = get_method_by_step_type(base_node.node_type, cv_mode=graph_spec_cv_mode(candidate))
            if method is not None:
                changed_params = {key: value for key, value in params.items()
                                  if previous_params.get(key) != value}
                method.remember_authoring_params(self._panel, changed_params, cv_mode=graph_spec_cv_mode(candidate))
            self.graph_view.select_node(node_id)
            self.set_status_message(QCoreApplication.translate('MethodFlowGraphEditTools', "Настройки узла графа обработки обновлены"))
            self.refresh_view()
            self.changed.emit()
            return True

        apply_requested = getattr(dialog, "applyRequested", None)
        if apply_requested is not None and hasattr(apply_requested, "connect"):
            apply_requested.connect(_apply_dialog_result)
        dialog.commit_settings = _apply_dialog_result

        def _open_preview():
            from screen_selector.cv.panel.constants import UI_MODE_PIPELINE_GRAPH

            preview = self._panel.preview
            preview.processing_preview.editing_stage(UI_MODE_PIPELINE_GRAPH, node_id)
            preview.show_large_preview(origin=dialog.preview_button, settings_dialog=dialog)

        dialog.previewRequested.connect(_open_preview)
        return dialog

    def _open_node_settings_dialog(self, node_id: str) -> None:
        dialog = self._create_node_settings_dialog(node_id)
        if dialog is None:
            return
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        dialog.commit_settings()


    def _on_add_node_clicked(self) -> None:
        menu = QMenu(self)
        categories = defaultdict(list)
        from screen_selector.cv.extension_policy import filter_graph_catalog
        catalog_entries = filter_graph_catalog(self._panel, get_graph_node_authoring_catalog(
            graph_spec_cv_mode(self._graph_spec),
            execution_family=self._graph_spec.execution_family,
        )).items()
        for node_type, descriptor in sorted(
            catalog_entries,
            key=lambda item: (
                str(item[1].category or ""),
                str(item[1].title or item[0]),
            ),
        ):
            if self._protect_required_nodes_enabled() and str(node_type or "") in set(self._required_node_types()):
                continue
            categories[str(descriptor.category or "general")].append((node_type, descriptor))

        for category, entries in sorted(categories.items(), key=lambda item: item[0]):
            submenu = menu.addMenu(self._format_category_title(category))
            for node_type, descriptor in entries:
                action = submenu.addAction(
                    control_title(node_type, str(descriptor.title or node_type))
                )
                action.setToolTip(plain_tooltip_html(str(node_type)))
                action.triggered.connect(
                    lambda _checked=False, value=node_type: self._add_node_type(value)
                )
        menu.exec(self.add_node_btn.mapToGlobal(self.add_node_btn.rect().bottomLeft()))


    def _add_node_type(self, node_type: str, *, position: tuple[float, float] | None = None) -> None:
        normalized_node_type = str(node_type or "").strip()
        if self._protect_required_nodes_enabled() and normalized_node_type in set(self._required_node_types()):
            existing_node = next(
                (
                    item
                    for item in (self._graph_spec.nodes or [])
                    if str(getattr(item, "node_type", "") or "") == normalized_node_type
                ),
                None,
            )
            if existing_node is not None:
                self.graph_view.select_node(str(existing_node.id or ""))
                self.set_status_message(
                    QCoreApplication.translate('MethodFlowGraphEditTools', "Обязательная нода уже присутствует в графе и защищена от удаления")
                )
                self.refresh_view()
                return
        if position is None:
            position = self._suggest_new_node_position()
        mode = graph_spec_cv_mode(self._graph_spec)
        method = get_method_by_step_type(normalized_node_type, cv_mode=mode)
        authored = method.get_authoring_defaults(self._panel, cv_mode=mode) if method is not None else {}
        result = add_graph_node(self._graph_spec, normalized_node_type, position=position)
        if result.ok and result.node is not None:
            result.node.params.update({key: value for key, value in authored.items()
                                       if key in result.node.params})
        if not result.ok:
            notifications.warning(self, QCoreApplication.translate('MethodFlowGraphEditTools', "Невозможно добавить узел"), result.message)
            return
        self._apply_node_layout_defaults_to_graph()
        self.graph_view.set_graph_spec(self._graph_spec)
        if result.node is not None:
            self.graph_view._settle_node_positions([result.node.id])
            self.graph_view.select_node(result.node.id)
        if not self._record_history("Add node"):
            return
        self._record_recent_node_type(normalized_node_type)
        self.set_status_message(result.message or QCoreApplication.translate('MethodFlowGraphEditTools', "Узел графа обработки добавлен"))
        self.refresh_view()
        self.changed.emit()


    def _on_delete_node_clicked(self) -> None:
        node = self.graph_view.get_selected_node()
        if node is None:
            if self.graph_view.get_selected_comment_frames() or self.graph_view.get_selected_edges():
                self._delete_selected_items()
                return
            notifications.information(
                self,
                QCoreApplication.translate('MethodFlowGraphEditTools', "Удалить узел"),
                QCoreApplication.translate('MethodFlowGraphEditTools', "Сначала выберите узел в графе обработки."),
            )
            return
        if is_graph_node_locked(node):
            self.set_status_message(QCoreApplication.translate('MethodFlowGraphEditTools', "Разблокируйте узел перед удалением"))
            return
        if self._is_required_graph_node(node):
            self.set_status_message(
                QCoreApplication.translate('MethodFlowGraphEditTools', "Обязательные узлы «Входное изображение» и «Выход результата» защищены и не удаляются")
            )
            return
        result = remove_graph_node(self._graph_spec, node.id)
        if not result.ok:
            notifications.warning(self, QCoreApplication.translate('MethodFlowGraphEditTools', "Невозможно удалить узел"), result.message)
            return
        self.graph_view.set_graph_spec(self._graph_spec)
        if not self._record_history("Delete node"):
            return
        self.set_status_message(result.message or QCoreApplication.translate('MethodFlowGraphEditTools', "Узел графа обработки удалён"))
        self.refresh_view()
        self.changed.emit()


    def _on_connect_nodes_clicked(self) -> None:
        base_spec, expectation = self._capture_graph_mutation_base()
        source_node = self._choose_node(
            title=QCoreApplication.translate('MethodFlowGraphEditTools', "Выберите исходный узел"),
            label=QCoreApplication.translate('MethodFlowGraphEditTools', "Выходной узел"),
            nodes=base_spec.nodes,
            require_outputs=True,
            selected_first=True,
        )
        if source_node is None:
            return
        if is_graph_node_locked(source_node):
            self.set_status_message(QCoreApplication.translate('MethodFlowGraphEditTools', "Разблокируйте исходный узел перед созданием связей"))
            return
        if not source_node.outputs:
            notifications.information(
                self,
                QCoreApplication.translate('MethodFlowGraphEditTools', "Соединить узлы"),
                QCoreApplication.translate('MethodFlowGraphEditTools', "У выбранного исходного узла нет выходов."),
            )
            return
        source_port = self._choose_port(
            title=QCoreApplication.translate('MethodFlowGraphEditTools', "Выберите исходный выход"),
            label=QCoreApplication.translate('MethodFlowGraphEditTools', "Выходной порт"),
            ports=source_node.outputs,
        )
        if source_port is None:
            return

        unavailable = unavailable_graph_inputs(base_spec, source_node.id, source_port.key)
        target_candidates = []
        ports_by_node = {}
        for node in base_spec.nodes:
            if node.id == source_node.id or is_graph_node_locked(node):
                continue
            matching_inputs = [
                port for port in node.inputs
                if port.kind == source_port.kind and (node.id, port.key) not in unavailable
            ]
            if matching_inputs:
                target_candidates.append(node)
                ports_by_node[node.id] = matching_inputs
        if not target_candidates:
            notifications.information(
                self,
                QCoreApplication.translate('MethodFlowGraphEditTools', "Соединить узлы"),
                QCoreApplication.translate('MethodFlowGraphEditTools', "Не найдено совместимых целевых узлов для этого типа выхода."),
            )
            return

        target_node = self._choose_node(
            title=QCoreApplication.translate('MethodFlowGraphEditTools', "Выберите целевой узел"),
            label=QCoreApplication.translate('MethodFlowGraphEditTools', "Входной узел"),
            nodes=target_candidates,
        )
        if target_node is None:
            return
        if is_graph_node_locked(target_node):
            self.set_status_message(QCoreApplication.translate('MethodFlowGraphEditTools', "Разблокируйте целевой узел перед созданием связей"))
            return
        target_port = self._choose_port(
            title=QCoreApplication.translate('MethodFlowGraphEditTools', "Выберите целевой вход"),
            label=QCoreApplication.translate('MethodFlowGraphEditTools', "Входной порт"),
            ports=ports_by_node[target_node.id],
        )
        if target_port is None:
            return
        impact = preview_graph_connection_impact(
            base_spec,
            source_node_id=source_node.id,
            source_port_key=source_port.key,
            target_node_id=target_node.id,
            target_port_key=target_port.key,
        )
        if not self._confirm_connection_impact(
            impact,
            action_label=QCoreApplication.translate('MethodFlowGraphEditTools', "Эта связь"),
            title="Confirm Connection",
            source_node_id=source_node.id,
            source_port_key=source_port.key,
            target_node_id=target_node.id,
            target_port_key=target_port.key,
            mutation_base_spec=base_spec,
            mutation_expectation=expectation,
        ):
            return
        result = connect_graph_nodes(
            base_spec,
            source_node_id=source_node.id,
            source_port_key=source_port.key,
            target_node_id=target_node.id,
            target_port_key=target_port.key,
        )
        if not result.ok:
            notifications.warning(self, QCoreApplication.translate('MethodFlowGraphEditTools', "Невозможно соединить узлы"), result.message)
            return
        try:
            prepared = self._commit_graph_candidate(
                base_spec,
                base_spec=self._committed_graph_spec,
                message="Connect nodes",
                origin="ui",
                operation="connect_nodes_dialog",
                identity_policy=GraphIdentityPolicy.PRESERVE,
                expectation=expectation,
                record_history=True,
            )
        except GraphMutationRejected:
            notifications.warning(
                self,
                QCoreApplication.translate('MethodFlowGraphEditTools', "Связь устарела"),
                QCoreApplication.translate('MethodFlowGraphEditTools',
                    "Граф изменился, пока выбирались узлы и порты. "
                    "Повторите соединение."
                ),
            )
            return
        if not prepared.changed:
            return
        self.graph_view.select_node(target_node.id)
        self.set_status_message(
            self._connection_success_message(
                result.message or QCoreApplication.translate('MethodFlowGraphEditTools', "Узлы графа обработки соединены"),
                impact,
            )
        )
        self.refresh_view()
        self.changed.emit()


    def _on_disconnect_edge_clicked(self) -> None:
        base_spec, expectation = self._capture_graph_mutation_base()
        edge = self._choose_edge(spec=base_spec)
        if edge is None:
            return
        result = disconnect_graph_edge(base_spec, edge.id)
        if not result.ok:
            notifications.warning(self, QCoreApplication.translate('MethodFlowGraphEditTools', "Невозможно разъединить"), result.message)
            return
        try:
            prepared = self._commit_graph_candidate(
                base_spec,
                base_spec=self._committed_graph_spec,
                message="Delete connection",
                origin="ui",
                operation="disconnect_edge_dialog",
                identity_policy=GraphIdentityPolicy.PRESERVE,
                expectation=expectation,
                record_history=True,
            )
        except GraphMutationRejected:
            notifications.warning(
                self,
                QCoreApplication.translate('MethodFlowGraphEditTools', "Связь была изменена"),
                QCoreApplication.translate('MethodFlowGraphEditTools',
                    "Граф изменился, пока выбиралась связь. "
                    "Повторите удаление."
                ),
            )
            return
        if not prepared.changed:
            return
        self.set_status_message(result.message or QCoreApplication.translate('MethodFlowGraphEditTools', "Связь графа обработки удалена"))
        self.refresh_view()
        self.changed.emit()


    def _choose_node(
        self,
        *,
        title: str,
        label: str,
        nodes=None,
        require_outputs: bool = False,
        selected_first: bool = False,
    ):
        available_nodes = list(self._graph_spec.nodes if nodes is None else nodes)
        if require_outputs:
            available_nodes = [node for node in available_nodes if (node.outputs or ())]
        if not available_nodes:
            return None
        labels = []
        label_to_node = {}
        selected_id = self.graph_view.get_selected_node_id()
        current_index = 0
        for idx, node in enumerate(available_nodes):
            display = f"{idx + 1}. {node.title} [{node.node_type}]"
            labels.append(display)
            label_to_node[display] = node
            if selected_first and str(node.id or "") == str(selected_id or ""):
                current_index = idx
        choice, ok = QInputDialog.getItem(
            self,
            title,
            label,
            labels,
            current_index,
            False,
        )
        if not ok or not choice:
            return None
        return label_to_node.get(choice)


    def _choose_port(self, *, title: str, label: str, ports):
        ports = list(ports or ())
        if not ports:
            return None
        labels = []
        label_to_port = {}
        for port in ports:
            display = f"{port.key} [{port.kind}]"
            if port.multi_input:
                display += " ×N"
            if port.optional:
                display += QCoreApplication.translate("MethodFlowGraphEditTools", " (необязательный)")
            labels.append(display)
            label_to_port[display] = port
        choice, ok = QInputDialog.getItem(
            self,
            title,
            label,
            labels,
            0,
            False,
        )
        if not ok or not choice:
            return None
        return label_to_port.get(choice)


    def _choose_edge(self, *, spec=None):
        graph_spec = spec if spec is not None else self._graph_spec
        edges = list(graph_spec.edges or [])
        if not edges:
            notifications.information(
                self,
                QCoreApplication.translate('MethodFlowGraphEditTools', "Разъединить"),
                QCoreApplication.translate('MethodFlowGraphEditTools', "Нет связей для удаления."),
            )
            return None
        node_by_id = {node.id: node for node in (graph_spec.nodes or [])}
        labels = []
        label_to_edge = {}
        for number, edge in enumerate(edges, 1):
            source = node_by_id.get(edge.source_node_id)
            target = node_by_id.get(edge.target_node_id)
            display = (
                f"{number}. {getattr(source, 'title', edge.source_node_id)}:{edge.source_port_key} -> "
                f"{getattr(target, 'title', edge.target_node_id)}:{edge.target_port_key}"
            )
            labels.append(display)
            label_to_edge[display] = edge
        choice, ok = QInputDialog.getItem(
            self,
            QCoreApplication.translate('MethodFlowGraphEditTools', "Разъединить"),
            QCoreApplication.translate('MethodFlowGraphEditTools', "Связь"),
            labels,
            0,
            False,
        )
        if not ok or not choice:
            return None
        return label_to_edge.get(choice)


    def _suggest_new_node_position(self, *, scene_pos=None) -> tuple[float, float]:
        if scene_pos is not None:
            try:
                return (float(scene_pos.x()), float(scene_pos.y()))
            except Exception:
                pass
        selected = self.graph_view.get_selected_node()
        if selected is not None:
            return (float(selected.position[0]) + 280.0, float(selected.position[1]))
        count = len(self._graph_spec.nodes or [])
        column = count % 3
        row = count // 3
        return (80.0 + column * 280.0, 80.0 + row * 180.0)


    def _suggest_new_group_position(self, *, scene_pos=None) -> tuple[float, float]:
        if scene_pos is not None:
            try:
                return (max(float(scene_pos.x()), 24.0), max(float(scene_pos.y()), 24.0))
            except Exception:
                pass
        frame_count = len(get_comment_frames(self._graph_spec))
        return (40.0 + (frame_count % 3) * 60.0, 40.0 + (frame_count // 3) * 48.0)


    def _format_category_title(self, category: str) -> str:
        if str(category or "") == "math":
            return QCoreApplication.translate('MethodFlowGraphEditTools', "Математика изображения")
        words = [chunk for chunk in str(category or "general").replace("_", " ").split() if chunk]
        if not words:
            return QCoreApplication.translate("CVMessages", "Общие")
        return " ".join(word[:1].upper() + word[1:] for word in words)
