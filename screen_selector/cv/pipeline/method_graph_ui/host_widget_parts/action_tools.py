from __future__ import annotations

from ui_common import notifications

import logging
from types import SimpleNamespace

from PySide6.QtCore import QCoreApplication, QPointF
from PySide6.QtWidgets import QApplication

from ....context_feedback.menu import add_step_message
from ..catalog import (
    build_graph_node,
    get_graph_node_authoring_catalog,
    graph_spec_cv_mode,
)
from ..clipboard import (
    build_selection_clipboard_package,
    clipboard_text_to_package,
    package_to_clipboard_text,
    paste_clipboard_package,
)
from ..comment_frames import remove_comment_frame
from ..edit_ops import (
    disconnect_graph_edge,
    move_graph_edge,
    ordered_input_edges,
    remove_graph_node,
    update_graph_node,
)
from ..lock_state import is_comment_frame_locked, is_graph_node_locked
from ..execution_scope import active_graph_edges
from ..models import UNIQUE_NODE_TYPES, GraphOutputBinding, resolve_graph_output_binding
from ..mutation_service import GraphIdentityPolicy, clone_graph_spec
from ..persistence import save_method_flow_module_settings
from ..quick_add_dialog import QuickAddNodeDialog
from ..snippet_dialog import MethodFlowSnippetDialog
from ..snippets import (
    build_method_flow_snippet_package,
    get_method_flow_snippet,
    get_method_flow_snippets,
)
from ..workspace_settings_dialog import MethodFlowModuleSettingsDialog

logger = logging.getLogger(__name__)


class MethodFlowActionMethods:
    """Methods composed explicitly into the method-flow host."""
    def _select_all_graph_items(self) -> None:
        from ..comment_frames import get_comment_frames
        self.graph_view.select_items(
            node_ids=[node.id for node in self._graph_spec.nodes],
            edge_ids=[edge.id for edge in self._graph_spec.edges],
            frame_ids=[frame.id for frame in get_comment_frames(self._graph_spec)],
        )

    def _refresh_selection_menu(self) -> None:
        selected_nodes = self.graph_view.get_selected_nodes()
        selected_edges = self.graph_view.get_selected_edges()
        selected_frames = self.graph_view.get_selected_comment_frames()
        unlocked_selected_nodes = [node for node in selected_nodes if not is_graph_node_locked(node)]
        editable_selected_nodes = [node for node in unlocked_selected_nodes if not self._is_required_graph_node(node)]
        unlocked_selected_frames = [frame for frame in selected_frames if not is_comment_frame_locked(frame)]
        self.selection_menu.clear()
        has_any = bool(selected_nodes or selected_edges or selected_frames)
        if not has_any:
            placeholder = self.selection_menu.addAction(QCoreApplication.translate('MethodFlowActionTools', "Нет выбора"))
            placeholder.setEnabled(False)
            return

        copy_action = self.selection_menu.addAction(QCoreApplication.translate('MethodFlowActionTools', "Копировать выбранное"))
        copy_action.setEnabled(bool(selected_nodes or selected_frames))
        copy_action.triggered.connect(self._copy_selected_items)
        if len(selected_nodes) == 1:
            target = selected_nodes[0]
        elif len(selected_edges) == 1:
            target = next((node for node in self._graph_spec.nodes if node.id == selected_edges[0].target_node_id), None)
        else:
            target = None
        if target is not None and not is_graph_node_locked(target):
            self._add_input_actions(target)
        from ....variant_lab.editor_scope import active_scope
        scope = active_scope(self._panel)
        if scope is not None:
            fragment_action = self.selection_menu.addAction(QCoreApplication.translate('MethodFlowActionTools', "Сохранить фрагмент в опыте"))
            fragment_action.triggered.connect(lambda: scope.lab._action(scope.lab.save_fragment))
        if selected_nodes:
            add_step_message(self.selection_menu, self._panel, self.result_previews,
                             "node_id", [node.id for node in selected_nodes])
        self.selection_menu.addSeparator()
        delete_action = self.selection_menu.addAction(QCoreApplication.translate('MethodFlowActionTools', "Удалить выбранное"))
        delete_action.setEnabled(bool(editable_selected_nodes or selected_edges or unlocked_selected_frames))
        delete_action.triggered.connect(self._delete_selected_items)
        if selected_nodes or selected_frames:
            has_unlockable = any(is_graph_node_locked(node) for node in selected_nodes) or any(
                is_comment_frame_locked(frame) for frame in selected_frames
            )
            has_lockable = any(not is_graph_node_locked(node) for node in selected_nodes) or any(
                not is_comment_frame_locked(frame) for frame in selected_frames
            )
            lock_action = self.selection_menu.addAction(QCoreApplication.translate('MethodFlowActionTools', "Заблокировать выбранное"))
            lock_action.setEnabled(has_lockable)
            lock_action.triggered.connect(lambda: self._set_selected_lock_state(True))
            unlock_action = self.selection_menu.addAction(QCoreApplication.translate('MethodFlowActionTools', "Разблокировать выбранное"))
            unlock_action.setEnabled(has_unlockable)
            unlock_action.triggered.connect(lambda: self._set_selected_lock_state(False))
            self.selection_menu.addSeparator()
        if len(selected_frames) == 1:
            edit_group_action = self.selection_menu.addAction(QCoreApplication.translate('MethodFlowActionTools', "Редактировать выбранную группу/комментарий"))
            edit_group_action.setEnabled(not is_comment_frame_locked(selected_frames[0]))
            edit_group_action.triggered.connect(
                lambda checked=False, frame_id=str(selected_frames[0].id or ""): self._edit_comment_frame(frame_id)
            )
            self.selection_menu.addSeparator()
        if selected_nodes:
            duplicate_action = self.selection_menu.addAction(QCoreApplication.translate('MethodFlowActionTools', "Дублировать выбранное"))
            duplicate_action.triggered.connect(self._duplicate_selected_nodes)
            self.selection_menu.addSeparator()
            group_action = self.selection_menu.addAction(QCoreApplication.translate('MethodFlowActionTools', "Создать frame из выбора"))
            group_action.triggered.connect(self._create_frame_from_selection)
            self.selection_menu.addSeparator()
            enable_action = self.selection_menu.addAction(QCoreApplication.translate('MethodFlowActionTools', "Включить выбранное"))
            enable_action.setEnabled(bool(unlocked_selected_nodes))
            enable_action.triggered.connect(lambda: self._set_selected_nodes_enabled(True))
            disable_action = self.selection_menu.addAction(QCoreApplication.translate('MethodFlowActionTools', "Выключить выбранное"))
            disable_action.setEnabled(bool(editable_selected_nodes))
            disable_action.triggered.connect(lambda: self._set_selected_nodes_enabled(False))
            self.selection_menu.addSeparator()
            align_left_action = self.selection_menu.addAction(QCoreApplication.translate('MethodFlowActionTools', "Выровнять по левому краю"))
            align_left_action.setEnabled(len(unlocked_selected_nodes) >= 2)
            align_left_action.triggered.connect(lambda: self._align_selected_nodes("left"))
            align_top_action = self.selection_menu.addAction(QCoreApplication.translate('MethodFlowActionTools', "Выровнять по верхнему краю"))
            align_top_action.setEnabled(len(unlocked_selected_nodes) >= 2)
            align_top_action.triggered.connect(lambda: self._align_selected_nodes("top"))
            align_center_x_action = self.selection_menu.addAction(QCoreApplication.translate('MethodFlowActionTools', "Выровнять по центру X"))
            align_center_x_action.setEnabled(len(unlocked_selected_nodes) >= 2)
            align_center_x_action.triggered.connect(lambda: self._align_selected_nodes("center_x"))
            align_center_y_action = self.selection_menu.addAction(QCoreApplication.translate('MethodFlowActionTools', "Выровнять по центру Y"))
            align_center_y_action.setEnabled(len(unlocked_selected_nodes) >= 2)
            align_center_y_action.triggered.connect(lambda: self._align_selected_nodes("center_y"))
            self.selection_menu.addSeparator()
            distribute_x_action = self.selection_menu.addAction(QCoreApplication.translate('MethodFlowActionTools', "Распределить по горизонтали"))
            distribute_x_action.setEnabled(len(unlocked_selected_nodes) >= 3)
            distribute_x_action.triggered.connect(lambda: self._distribute_selected_nodes("x"))
            distribute_y_action = self.selection_menu.addAction(QCoreApplication.translate('MethodFlowActionTools', "Распределить по вертикали"))
            distribute_y_action.setEnabled(len(unlocked_selected_nodes) >= 3)
            distribute_y_action.triggered.connect(lambda: self._distribute_selected_nodes("y"))


    def _show_selection_actions_menu(self, global_pos, *, focus_node_id: str | None = None) -> None:
        logger.debug(
            "selection menu requested focus_node_id=%s selected_nodes=%d selected_edges=%d selected_frames=%d",
            focus_node_id or "",
            len(self.graph_view.get_selected_nodes()),
            len(self.graph_view.get_selected_edges()),
            len(self.graph_view.get_selected_comment_frames()),
        )
        if focus_node_id is not None:
            selected_node_ids = set(self.graph_view.get_selected_node_ids())
            selected_edge_ids = set(self.graph_view.get_selected_edge_ids())
            selected_frame_ids = set(self.graph_view.get_selected_comment_frame_ids())
            has_multi_selection = (len(selected_node_ids) + len(selected_edge_ids) + len(selected_frame_ids)) > 1
            if not has_multi_selection:
                logger.debug("selection menu focusing node_id=%s", focus_node_id or "")
                self.graph_view.select_node(str(focus_node_id or ""))
            else:
                logger.debug("selection menu keeping multi-selection active")
        self._refresh_selection_menu()
        self.selection_menu.exec(global_pos)


    def _open_quick_add_dialog(self, scene_pos: QPointF | None = None) -> None:
        selected_node = self.graph_view.get_selected_node()
        preferred_node_types: list[str] = []
        context_note = ""
        if selected_node is not None:
            candidates = self._suggested_fix_candidates_for_node(str(selected_node.id or ""))
            if candidates:
                preferred_node_types = list(
                    dict.fromkeys(str(item.node_type or "").strip() for item in candidates if str(item.node_type or "").strip())
                )
                preferred_titles = [str(item.title or item.node_type) for item in candidates[:4]]
                context_note = (
                    QCoreApplication.translate('MethodFlowActionTools', "Подходящие исправления для {title}: ").format(title=selected_node.title)
                    + ", ".join(preferred_titles)
                )
                if len(candidates) > 4:
                    context_note += QCoreApplication.translate('MethodFlowActionTools', ", и ещё {count}").format(count=len(candidates) - 4)

        from screen_selector.cv.extension_policy import filter_graph_catalog
        catalog_entries = filter_graph_catalog(self._panel, get_graph_node_authoring_catalog(
            graph_spec_cv_mode(self._graph_spec),
            execution_family=self._graph_spec.execution_family,
        )).items()
        entries = sorted(
            catalog_entries,
            key=lambda item: (
                0 if str(item[0] or "").strip() in set(preferred_node_types) else 1,
                str(getattr(item[1], "category", "") or ""),
                str(getattr(item[1], "title", "") or item[0]),
            ),
        )
        dialog = QuickAddNodeDialog(
            entries,
            context_note=context_note,
            preferred_node_types=preferred_node_types,
            favorite_node_types=sorted(self._favorite_node_types),
            recent_node_types=list(self._recent_node_types),
            parent=self,
        )
        if dialog.exec() != dialog.DialogCode.Accepted:
            updated_favorites = set(dialog.favorite_node_types())
            if updated_favorites != self._favorite_node_types:
                self._favorite_node_types = updated_favorites
                self._persist_quick_add_preferences()
            return
        updated_favorites = set(dialog.favorite_node_types())
        if updated_favorites != self._favorite_node_types:
            self._favorite_node_types = updated_favorites
            self._persist_quick_add_preferences()
        node_type = dialog.selected_node_type()
        if not node_type:
            return
        position = self._suggest_new_node_position(scene_pos=scene_pos)
        self._add_node_type(node_type, position=position)


    def _on_graph_view_quick_add_requested(self, scene_pos) -> None:
        self._open_quick_add_dialog(scene_pos=scene_pos)


    def _open_snippet_dialog(self, scene_pos: QPointF | None = None) -> None:
        if self._graph_spec.execution_family != "frame":
            self.set_status_message(
                QCoreApplication.translate('MethodFlowActionTools', "Фрагменты доступны только для покадрового графа")
            )
            return
        dialog = MethodFlowSnippetDialog(
            get_method_flow_snippets().values(),
            recent_snippet_ids=list(self._recent_snippet_ids),
            parent=self,
        )
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        snippet_id = dialog.selected_snippet_id()
        if not snippet_id:
            return
        self._insert_snippet(snippet_id, scene_pos=scene_pos)


    def _delete_selected_items(self) -> None:
        selected_nodes = self.graph_view.get_selected_nodes()
        selected_edges = self.graph_view.get_selected_edges()
        selected_frames = self.graph_view.get_selected_comment_frames()
        if not selected_nodes and not selected_edges and not selected_frames:
            return
        locked_node_ids = {str(node.id or "") for node in selected_nodes if is_graph_node_locked(node)}
        locked_frame_ids = {str(frame.id or "") for frame in selected_frames if is_comment_frame_locked(frame)}
        required_node_ids = {str(node.id or "") for node in selected_nodes if self._is_required_graph_node(node)}
        selected_node_ids = {
            str(node.id or "")
            for node in selected_nodes
            if str(node.id or "") not in locked_node_ids
            and str(node.id or "") not in required_node_ids
        }
        selected_edge_ids = {
            str(edge.id or "")
            for edge in selected_edges
            if str(edge.source_node_id or "") not in selected_node_ids
            and str(edge.target_node_id or "") not in selected_node_ids
            and not self._is_graph_node_locked(str(edge.source_node_id or ""))
            and not self._is_graph_node_locked(str(edge.target_node_id or ""))
        }
        selected_frame_ids = {
            str(frame.id or "")
            for frame in selected_frames
            if str(frame.id or "") not in locked_frame_ids
        }
        changed = False
        for node_id in list(selected_node_ids):
            result = remove_graph_node(self._graph_spec, node_id)
            changed = changed or result.ok
        for edge_id in list(selected_edge_ids):
            result = disconnect_graph_edge(self._graph_spec, edge_id)
            changed = changed or result.ok
        for frame_id in list(selected_frame_ids):
            result = remove_comment_frame(self._graph_spec, frame_id)
            changed = changed or result.ok
        if not changed:
            if required_node_ids and not locked_node_ids and not locked_frame_ids:
                self.set_status_message(
                    QCoreApplication.translate('MethodFlowActionTools', "Обязательные узлы «Входное изображение» и «Выход результата» защищены и не удаляются")
                )
                return
            if locked_node_ids or locked_frame_ids:
                self.set_status_message(QCoreApplication.translate('MethodFlowActionTools', "Заблокированные элементы пропущены"))
            return
        self.graph_view.set_graph_spec(self._graph_spec)
        if not self._record_history("Delete selection"):
            return
        if locked_node_ids or locked_frame_ids or required_node_ids:
            self.set_status_message(QCoreApplication.translate('MethodFlowActionTools', "Выделение удалено (заблокированные элементы пропущены)"))
        else:
            self.set_status_message(QCoreApplication.translate('MethodFlowActionTools', "Выделение удалено"))
        self.refresh_view()
        self.changed.emit()


    def _set_selected_nodes_enabled(self, enabled: bool) -> None:
        selected_nodes = [
            node
            for node in self.graph_view.get_selected_nodes()
            if not is_graph_node_locked(node)
            and (bool(enabled) or not self._is_required_graph_node(node))
        ]
        if not enabled and not selected_nodes and any(
            self._is_required_graph_node(node) for node in self.graph_view.get_selected_nodes()
        ):
            self.set_status_message(
                QCoreApplication.translate('MethodFlowActionTools', "Обязательные узлы «Входное изображение» и «Выход результата» всегда остаются включёнными")
            )
            return
        if not selected_nodes:
            self.set_status_message(QCoreApplication.translate('MethodFlowActionTools', "Выделение заблокировано"))
            return
        changed = False
        for node in selected_nodes:
            result = update_graph_node(self._graph_spec, node.id, enabled=enabled)
            changed = changed or result.ok
        if not changed:
            return
        self._apply_node_layout_defaults_to_graph()
        self.graph_view.set_graph_spec(self._graph_spec)
        if not self._record_history(
            "Enable selection" if enabled else "Disable selection"
        ):
            return
        self.set_status_message(QCoreApplication.translate('MethodFlowActionTools', "Выделение обновлено"))
        self.refresh_view()
        self.changed.emit()


    def _add_input_actions(self, target) -> None:
        spec = self._graph_spec
        if target.node_type == "preview_output":
            action = self.selection_menu.addAction(QCoreApplication.translate('MethodFlowActionTools', "Сделать просмотром"))
            action.setCheckable(True)
            action.setChecked(resolve_graph_output_binding(spec).preview_node_id == target.id)
            action.setEnabled(target.enabled and not action.isChecked())
            action.triggered.connect(lambda: self._change_input_binding(preview_id=target.id))
        titles = {node.id: node.title for node in spec.nodes}
        active = {edge.id for edge in active_graph_edges(spec)}
        for port in target.inputs:
            if not port.multi_input:
                continue
            group = ordered_input_edges(spec, target.id, port.key)
            if not group:
                continue
            menu = self.selection_menu.addMenu(
                QCoreApplication.translate('MethodFlowActionTools', "Порядок входов · {port}").format(port=port.key)
            )
            for index, edge in enumerate(group):
                title = titles.get(edge.source_node_id, "").replace("&", "&&")
                state = "●" if edge.id in active else "○"
                row = menu.addMenu(f"{index + 1}. {state} {title} [{edge.source_node_id[:8]}] · {edge.source_port_key}")
                for position, label in (
                    (index - 1, QCoreApplication.translate('MethodFlowActionTools', "Поднять")),
                    (index + 1, QCoreApplication.translate('MethodFlowActionTools', "Опустить")),
                ):
                    action = row.addAction(label)
                    action.setEnabled(0 <= position < len(group))
                    action.triggered.connect(
                        lambda checked=False, key=edge.id, dest=position: self._change_input_binding(key, dest)
                    )

    def _change_input_binding(self, edge_id="", position=0, *, preview_id="") -> None:
        candidate = clone_graph_spec(self._committed_graph_spec)
        if preview_id:
            binding = resolve_graph_output_binding(candidate)
            candidate.output_binding = GraphOutputBinding(binding.result_node_id, preview_id)
        elif not move_graph_edge(candidate, edge_id, position).ok:
            return
        operation = "bind_preview" if preview_id else "move_edge"
        prepared = self._commit_graph_candidate(
            candidate, base_spec=self._committed_graph_spec,
            message="Select preview" if preview_id else "Move input",
            operation=operation, record_history=True,
        )
        if prepared.changed:
            self.refresh_view()
            self.changed.emit()

    def _duplicate_selected_nodes(self) -> None:
        selected_nodes = self.graph_view.get_selected_nodes()
        if not selected_nodes:
            return
        graph_candidate = clone_graph_spec(self._committed_graph_spec)
        ids = [node.id for node in selected_nodes if node.node_type not in UNIQUE_NODE_TYPES]
        skipped_nodes = len(selected_nodes) - len(ids)
        package = build_selection_clipboard_package(graph_candidate, node_ids=ids)
        if package is not None:
            for node in package.nodes:
                node.title = f"{node.title} Copy"
            result = paste_clipboard_package(graph_candidate, package)
            if not result.ok:
                self.set_status_message(result.message)
                return
            duplicated_nodes = result.nodes
        else:
            duplicated_nodes = []
        if not duplicated_nodes:
            self.set_status_message(
                QCoreApplication.translate('MethodFlowActionTools', "Уникальные/обязательные ноды нельзя дублировать")
            )
            return
        self._apply_node_layout_defaults_to_graph(graph_candidate)
        duplicated_ids = [str(node.id or "") for node in duplicated_nodes]
        self.graph_view.place_new_fragment(graph_candidate, duplicated_ids)
        prepared = self._commit_graph_candidate(
            graph_candidate, base_spec=self._committed_graph_spec,
            message="Duplicate selection", operation="duplicate_selection",
        )
        if not prepared.changed:
            return
        self.graph_view.select_nodes(duplicated_ids)
        self.set_status_message(
            QCoreApplication.translate('MethodFlowActionTools', "Выделение дублировано")
            if not skipped_nodes
            else QCoreApplication.translate('MethodFlowActionTools', "Выделение дублировано; уникальные ноды пропущены")
        )
        self.refresh_view()
        self.changed.emit()


    def _copy_selected_items(self) -> None:
        package = build_selection_clipboard_package(
            self._graph_spec,
            node_ids=self.graph_view.get_selected_node_ids(),
            frame_ids=self.graph_view.get_selected_comment_frame_ids(),
        )
        if package is None:
            self.set_status_message(QCoreApplication.translate('MethodFlowActionTools', "Нечего копировать"))
            return
        QApplication.clipboard().setText(package_to_clipboard_text(package))
        copied_chunks = []
        if package.nodes:
            copied_chunks.append(QCoreApplication.translate('MethodFlowActionTools', "узлы={count}").format(count=len(package.nodes)))
        if package.edges:
            copied_chunks.append(QCoreApplication.translate('MethodFlowActionTools', "связи={count}").format(count=len(package.edges)))
        if package.frames:
            copied_chunks.append(QCoreApplication.translate('MethodFlowActionTools', "группы={count}").format(count=len(package.frames)))
        suffix = " | ".join(copied_chunks) if copied_chunks else QCoreApplication.translate('MethodFlowActionTools', "выделение")
        self.set_status_message(QCoreApplication.translate('MethodFlowActionTools', "Скопировано: {suffix}").format(suffix=suffix))


    def _suggest_paste_anchor(self, *, scene_pos: QPointF | None = None) -> tuple[float, float]:
        if scene_pos is not None:
            try:
                return float(scene_pos.x()), float(scene_pos.y())
            except Exception as exc:
                logger.debug("Method-flow action tools: failed to map explicit scene_pos for paste anchor", exc_info=exc)
        selected_node = self.graph_view.get_selected_node()
        if selected_node is not None:
            return float(selected_node.position[0]) + 64.0, float(selected_node.position[1]) + 64.0
        selected_frame = self.graph_view.get_selected_comment_frame()
        if selected_frame is not None:
            return float(selected_frame.position[0]) + 48.0, float(selected_frame.position[1]) + 48.0
        try:
            visible_rect = self.graph_view.view.mapToScene(self.graph_view.view.viewport().rect()).boundingRect()
            return float(visible_rect.left()) + 64.0, float(visible_rect.top()) + 64.0
        except Exception as exc:
            logger.debug("Method-flow action tools: failed to derive paste anchor from visible rect", exc_info=exc)
            return self._suggest_new_node_position()


    def _apply_graph_package(
        self,
        package,
        *,
        scene_pos: QPointF | None = None,
        history_message: str,
        status_message: str,
    ) -> bool:
        graph_candidate = clone_graph_spec(self._committed_graph_spec)
        result = paste_clipboard_package(
            graph_candidate,
            package,
            target_anchor=self._suggest_paste_anchor(scene_pos=scene_pos),
        )
        if not result.ok:
            notifications.warning(self, QCoreApplication.translate('MethodFlowActionTools', "Невозможно вставить содержимое графа"), result.message)
            return False
        self._apply_node_layout_defaults_to_graph(graph_candidate)
        if result.nodes or result.frames:
            self.graph_view.place_new_fragment(
                graph_candidate, [node.id for node in result.nodes], [frame.id for frame in result.frames],
            )
        prepared = self._commit_graph_candidate(
            graph_candidate,
            base_spec=self._committed_graph_spec,
            message=history_message,
            origin="ui",
            operation="insert_snippet" if "snippet" in history_message.lower() else "paste_graph_package",
            identity_policy=GraphIdentityPolicy.PRESERVE,
            record_history=True,
        )
        if not prepared.changed:
            return False
        self.graph_view.select_items(
            node_ids=[str(node.id or "") for node in (result.nodes or [])],
            edge_ids=[str(edge.id or "") for edge in (result.edges or [])],
            frame_ids=[str(frame.id or "") for frame in (result.frames or [])],
        )
        if result.unresolved_inputs:
            ports = ", ".join(
                f"{edge.target_node_id[:8]}.{edge.target_port_key}[{edge.input_order + 1}]"
                for edge in result.unresolved_inputs
            )
            status_message = QCoreApplication.translate('MethodFlowActionTools', "Не подключены входы: {ports}").format(ports=ports)
        self.set_status_message(status_message or result.message or QCoreApplication.translate('MethodFlowActionTools', "Содержимое графа вставлено"))
        self.refresh_view()
        self.changed.emit()
        return True


    def _paste_clipboard_items(self, *, scene_pos: QPointF | None = None) -> None:
        package = clipboard_text_to_package(QApplication.clipboard().text())
        if package is None:
            self.set_status_message(QCoreApplication.translate('MethodFlowActionTools', "В буфере обмена нет данных графа обработки"))
            return
        self._apply_graph_package(
            package,
            scene_pos=scene_pos,
            history_message=QCoreApplication.translate('MethodFlowActionTools', "Вставить выбор"),
            status_message=QCoreApplication.translate('MethodFlowActionTools', "Выбор вставлен"),
        )


    def _insert_snippet(self, snippet_id: str, *, scene_pos: QPointF | None = None) -> None:
        if self._graph_spec.execution_family != "frame":
            self.set_status_message(
                QCoreApplication.translate('MethodFlowActionTools', "Фрагменты доступны только для покадрового графа")
            )
            return
        snippet = get_method_flow_snippet(snippet_id)
        package = build_method_flow_snippet_package(snippet_id)
        if snippet is None or package is None:
            notifications.warning(
                self,
                QCoreApplication.translate('MethodFlowActionTools', "Невозможно вставить фрагмент"),
                QCoreApplication.translate('MethodFlowActionTools', "Выбранный фрагмент недоступен."),
            )
            return
        inserted = self._apply_graph_package(
            package,
            scene_pos=scene_pos,
            history_message=f"Insert snippet ({snippet.title})",
            status_message=QCoreApplication.translate('MethodFlowActionTools', "Фрагмент вставлен: {title}").format(title=snippet.title),
        )
        if inserted:
            self._record_recent_snippet_id(snippet_id)


    def _align_selected_nodes(self, mode: str) -> None:
        selected_nodes = [node for node in self.graph_view.get_selected_nodes() if not is_graph_node_locked(node)]
        if len(selected_nodes) < 2:
            if self.graph_view.get_selected_nodes():
                self.set_status_message(QCoreApplication.translate('MethodFlowActionTools', "Нужно как минимум два незаблокированных узла для выравнивания"))
            return
        if mode not in {"left", "top", "center_x", "center_y"}:
            return
        candidate = clone_graph_spec(self._committed_graph_spec)
        self.graph_view.arrange_node_positions(candidate, [node.id for node in selected_nodes], alignment=mode)
        prepared = self._commit_graph_candidate(
            candidate, base_spec=self._committed_graph_spec,
            message=f"Align selection ({mode})", operation="align_selection",
        )
        if not prepared.changed:
            return
        self.set_status_message(QCoreApplication.translate('MethodFlowActionTools', "Выделение выровнено"))
        self.refresh_view()
        self.layoutChanged.emit()


    def _distribute_selected_nodes(self, axis: str) -> None:
        selected_nodes = [node for node in self.graph_view.get_selected_nodes() if not is_graph_node_locked(node)]
        if len(selected_nodes) < 3:
            if self.graph_view.get_selected_nodes():
                self.set_status_message(QCoreApplication.translate('MethodFlowActionTools', "Нужно как минимум три незаблокированных узла для распределения"))
            return
        if axis not in {"x", "y"}:
            return
        candidate = clone_graph_spec(self._committed_graph_spec)
        self.graph_view.arrange_node_positions(candidate, [node.id for node in selected_nodes], distribution=axis)
        prepared = self._commit_graph_candidate(
            candidate, base_spec=self._committed_graph_spec,
            message=f"Distribute selection ({axis})", operation="distribute_selection",
        )
        if not prepared.changed:
            return
        self.set_status_message(QCoreApplication.translate('MethodFlowActionTools', "Выделение распределено"))
        self.refresh_view()
        self.layoutChanged.emit()


    def _undo_history(self) -> None:
        adapter = getattr(self, "_unified_history_adapter", None)
        router = getattr(getattr(getattr(self, "_panel", None), "mw", None), "undo_router", None)
        if adapter is not None and router is not None:
            router.move_previous(key=adapter.key)
            return
        target = self._history.previous_target()
        if target is not None:
            self._restore_history_entry(target.entry_id, status_message="Undo")


    def _redo_history(self) -> None:
        adapter = getattr(self, "_unified_history_adapter", None)
        router = getattr(getattr(getattr(self, "_panel", None), "mw", None), "undo_router", None)
        if adapter is not None and router is not None:
            router.move_next(key=adapter.key)
            return
        target = self._history.next_target()
        if target is not None:
            self._restore_history_entry(target.entry_id, status_message="Redo")


    def _on_zoom_fit_clicked(self) -> None:
        self.graph_view.fit_to_graph()
        self.set_status_message(QCoreApplication.translate('MethodFlowActionTools', "Масштаб подогнан"))


    def _open_workspace_settings_dialog(self) -> None:
        current = self.graph_view.get_module_settings()
        dialog = MethodFlowModuleSettingsDialog(
            workspace_width=int(current.get("workspace_width", 960) or 960),
            workspace_height=int(current.get("workspace_height", 540) or 540),
            snap_to_grid=bool(current.get("snap_to_grid", False)),
            grid_size=int(current.get("grid_size", 20) or 20),
            show_minimap=bool(current.get("show_minimap", True)),
            minimap_width=int(current.get("minimap_width", 220) or 220),
            minimap_height=int(current.get("minimap_height", 150) or 150),
            show_edge_labels=bool(current.get("show_edge_labels", True)),
            show_runtime_badges=bool(current.get("show_runtime_badges", True)),
            show_validation_badges=bool(current.get("show_validation_badges", True)),
            auto_layout_horizontal_spacing=int(current.get("auto_layout_horizontal_spacing", 280) or 280),
            auto_layout_vertical_spacing=int(current.get("auto_layout_vertical_spacing", 180) or 180),
            protect_required_nodes=bool(getattr(self, "_protect_required_nodes", current.get("protect_required_nodes", True))),
            parent=self,
        )
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        settings = dialog.get_result()
        self._protect_required_nodes = bool(settings.get("protect_required_nodes", True))
        self.graph_view.apply_module_settings(SimpleNamespace(**settings))
        candidate = clone_graph_spec(self._graph_spec)
        graph_changed = self._apply_node_layout_defaults_to_graph(candidate)
        graph_changed = self._ensure_required_nodes(candidate) or graph_changed
        if graph_changed:
            self._commit_graph_candidate(
                candidate,
                base_spec=self._graph_spec,
                message="Reconcile graph workspace settings",
                origin="ui",
                operation="reconcile_workspace_settings",
                identity_policy=GraphIdentityPolicy.PRESERVE,
                record_history=True,
            )
        save_method_flow_module_settings(self._settings_context, **settings)
        self._refresh_info_label()
        self.set_status_message(
            QCoreApplication.translate('MethodFlowActionTools', "Рабочая область установлена в {width}x{height}").format(
                width=settings["workspace_width"],
                height=settings["workspace_height"],
            )
        )
        self.refresh_view()
        if graph_changed:
            self.changed.emit()


    def _rename_selected_node(self) -> None:
        selected_nodes = self.graph_view.get_selected_nodes()
        if len(selected_nodes) != 1:
            return
        self._rename_graph_node(str(selected_nodes[0].id or ""))
