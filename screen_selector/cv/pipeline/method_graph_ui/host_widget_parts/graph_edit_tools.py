from __future__ import annotations

import logging
from collections import defaultdict

from PySide6.QtWidgets import QApplication, QInputDialog, QMenu, QMessageBox

from ..catalog import get_graph_node_catalog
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
    update_graph_node,
)
from ..lock_state import is_comment_frame_locked, is_graph_node_locked
from ..node_settings_dialog import AdvancedMethodNodeSettingsDialog
from .support import bind_methods

logger = logging.getLogger(__name__)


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
        reroute_action = menu.addAction(self.tr("Вставить reroute"))
        menu.addSeparator()
    delete_action = menu.addAction(self.tr("Удалить связь"))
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
            QMessageBox.warning(self, self.tr("Невозможно разъединить"), result.message)
            return
        self.graph_view.set_graph_spec(self._graph_spec)
        self._record_history("Delete connection")
        self.set_status_message(result.message or self.tr("Связь потока методов удалена"))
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
    edit_action = menu.addAction(self.tr("Редактировать группу/комментарий..."))
    lock_action = menu.addAction(
        self.tr("Разблокировать группу/комментарий") if locked else self.tr("Заблокировать группу/комментарий")
    )
    delete_action = menu.addAction(self.tr("Удалить группу/комментарий"))
    edit_action.setEnabled(not locked)
    delete_action.setEnabled(not locked)
    chosen = menu.exec(global_pos)
    if chosen == edit_action:
        self._edit_comment_frame(frame_id)
    elif chosen == lock_action:
        self._set_comment_frame_locked(frame_id, not locked)
        self.graph_view.set_graph_spec(self._graph_spec)
        self.graph_view.select_comment_frame(frame_id)
        self._record_history("Unlock group/comment" if locked else "Lock group/comment")
        self.set_status_message(
            self.tr("Группа/комментарий разблокированы")
            if locked
            else self.tr("Группа/комментарий заблокированы")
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
    quick_add_action = menu.addAction(self.tr("Быстро добавить..."))
    snippets_action = menu.addAction(self.tr("Вставить фрагмент..."))
    recent_snippet_actions = {}
    recent_snippets = self._recent_snippets(limit=5)
    if recent_snippets:
        recent_menu = menu.addMenu(self.tr("Вставить недавний фрагмент"))
        for snippet in recent_snippets:
            action = recent_menu.addAction(str(snippet.title or snippet.snippet_id or self.tr("Фрагмент")))
            action.setToolTip(str(snippet.description or "").strip() or self.tr("Недавний фрагмент"))
            recent_snippet_actions[action] = str(snippet.snippet_id or "")
    add_action = menu.addAction(self.tr("Добавить узел..."))
    paste_action = menu.addAction(self.tr("Вставить"))
    add_group_action = menu.addAction(self.tr("Добавить группу/комментарий..."))
    paste_action.setEnabled(
        clipboard_text_to_package(QApplication.clipboard().text()) is not None
    )
    selected_nodes = self.graph_view.get_selected_nodes()
    frame_selection_action = None
    if selected_nodes:
        frame_selection_action = menu.addAction(self.tr("Создать frame из выбора"))
    auto_layout_action = menu.addAction(self.tr("Автораскладка"))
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
        QMessageBox.warning(
            self,
            self.tr("Невозможно добавить группу"),
            result.message or self.tr("Не удалось добавить frame группы/комментария."),
        )
        return
    self.graph_view.set_graph_spec(self._graph_spec)
    self.graph_view.select_comment_frame(result.frame.id)
    self._record_history("Add group/comment")
    self.set_status_message(result.message or self.tr("Frame группы/комментария добавлен"))
    self.refresh_view()
    self.changed.emit()


def _create_frame_from_selection(self) -> None:
    selected_nodes = self.graph_view.get_selected_nodes()
    if not selected_nodes:
        QMessageBox.information(
            self,
            self.tr("Создать frame"),
            self.tr("Сначала выберите один или несколько узлов."),
        )
        return
    result = create_comment_frame_from_nodes(
        self._graph_spec,
        [str(node.id or "") for node in selected_nodes],
    )
    if not result.ok or result.frame is None:
        QMessageBox.warning(self, self.tr("Невозможно создать frame"), result.message)
        return
    self.graph_view.set_graph_spec(self._graph_spec)
    self.graph_view.select_comment_frame(result.frame.id)
    self._record_history("Create frame from selection")
    self.set_status_message(result.message or self.tr("Frame создан из выделения"))
    self.refresh_view()
    self.changed.emit()


def _edit_comment_frame(self, frame_id: str) -> None:
    frame = self._find_comment_frame_by_id(frame_id)
    if frame is None:
        return
    if is_comment_frame_locked(frame):
        self.set_status_message(self.tr("Разблокируйте группу/комментарий перед редактированием"))
        return
    dialog = CommentFrameDialog(
        self,
        title=str(frame.title or ""),
        comment=str(frame.comment or ""),
        width=int(frame.size[0]),
        height=int(frame.size[1]),
        color=str(frame.color or ""),
    )
    if dialog.exec() != dialog.DialogCode.Accepted:
        return
    title, comment, size, color = dialog.get_result()
    result = update_comment_frame(
        self._graph_spec,
        frame_id,
        title=title,
        comment=comment,
        size=size,
        color=color,
    )
    if not result.ok:
        QMessageBox.warning(self, self.tr("Невозможно обновить группу"), result.message)
        return
    self.graph_view.set_graph_spec(self._graph_spec)
    self.graph_view.select_comment_frame(frame_id)
    self._record_history("Update group/comment")
    self.set_status_message(result.message or self.tr("Группа/комментарий обновлены"))
    self.refresh_view()
    self.changed.emit()


def _delete_comment_frame(self, frame_id: str) -> None:
    if self._is_comment_frame_locked(frame_id):
        self.set_status_message(self.tr("Разблокируйте группу/комментарий перед удалением"))
        return
    result = remove_comment_frame(self._graph_spec, frame_id)
    if not result.ok:
        QMessageBox.warning(self, self.tr("Невозможно удалить группу"), result.message)
        return
    self.graph_view.set_graph_spec(self._graph_spec)
    self._record_history("Delete group/comment")
    self.set_status_message(result.message or self.tr("Группа/комментарий удалены"))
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
    create_new_action = menu.addAction(self.tr("Создать новую ветку"))
    create_new_action.setToolTip(
        self.tr("Сохранить все существующие downstream-связи и начать новую ветку от этого выхода.")
    )
    menu.addSeparator()

    action_to_edge_id: dict[object, str] = {}
    for edge in (edges or []):
        target_node = self._find_node_by_id(str(getattr(edge, "target_node_id", "") or ""))
        label = (
            f"{self.tr('Отсоединить/переподключить')} -> "
            f"{getattr(target_node, 'title', getattr(edge, 'target_node_id', ''))}:"
            f"{str(getattr(edge, 'target_port_key', '') or '')}"
        )
        action = menu.addAction(label)
        action.setToolTip(
            self.tr("Отсоединить или переподключить только эту downstream-связь от выбранного fan-out выхода.")
        )
        action_to_edge_id[action] = str(getattr(edge, "id", "") or "")

    if source_node is not None:
        menu.setToolTipsVisible(True)
        menu.setTitle(f"{source_node.title}:{port_key}")

    chosen = menu.exec(global_pos)
    if chosen == create_new_action:
        return "__new__"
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
        self.set_status_message(self.tr("Разблокируйте связанные узлы перед вставкой reroute"))
        return
    reroute_type_map = {
        "image": "reroute_image",
        "mask": "reroute_mask",
        "contours": "reroute_contours",
    }
    kind = self._edge_kind(edge)
    reroute_type = reroute_type_map.get(kind)
    if not reroute_type:
        QMessageBox.information(
            self,
            self.tr("Вставить reroute"),
            self.tr("Reroute сейчас доступен только для связей image, mask и contours."),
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

    disconnect_result = disconnect_graph_edge(self._graph_spec, edge.id)
    if not disconnect_result.ok:
        QMessageBox.warning(self, self.tr("Вставить reroute"), disconnect_result.message)
        return
    add_result = add_graph_node(self._graph_spec, reroute_type, position=position)
    reroute_node = add_result.node
    if not add_result.ok or reroute_node is None:
        connect_graph_nodes(
            self._graph_spec,
            source_node_id=edge.source_node_id,
            source_port_key=edge.source_port_key,
            target_node_id=edge.target_node_id,
            target_port_key=edge.target_port_key,
        )
        QMessageBox.warning(
            self,
            self.tr("Вставить reroute"),
            add_result.message or self.tr("Не удалось добавить узел reroute."),
        )
        return
    input_key = str(reroute_node.inputs[0].key or "") if reroute_node.inputs else ""
    output_key = str(reroute_node.outputs[0].key or "") if reroute_node.outputs else ""
    first_connect = connect_graph_nodes(
        self._graph_spec,
        source_node_id=edge.source_node_id,
        source_port_key=edge.source_port_key,
        target_node_id=reroute_node.id,
        target_port_key=input_key,
    )
    second_connect = connect_graph_nodes(
        self._graph_spec,
        source_node_id=reroute_node.id,
        source_port_key=output_key,
        target_node_id=edge.target_node_id,
        target_port_key=edge.target_port_key,
    )
    if not first_connect.ok or not second_connect.ok:
        remove_graph_node(self._graph_spec, reroute_node.id)
        connect_graph_nodes(
            self._graph_spec,
            source_node_id=edge.source_node_id,
            source_port_key=edge.source_port_key,
            target_node_id=edge.target_node_id,
            target_port_key=edge.target_port_key,
        )
        QMessageBox.warning(
            self,
            self.tr("Вставить reroute"),
            first_connect.message if not first_connect.ok else second_connect.message,
        )
        return
    self.graph_view.set_graph_spec(self._graph_spec)
    self.graph_view.select_node(reroute_node.id)
    self._record_history("Insert reroute")
    self.set_status_message(self.tr("Reroute вставлен"))
    self.refresh_view()
    self.changed.emit()


def _rename_graph_node(self, node_id: str) -> None:
    node = self._find_node_by_id(node_id)
    if node is None:
        return
    if is_graph_node_locked(node):
        self.set_status_message(self.tr("Разблокируйте узел перед переименованием"))
        return
    text, ok = QInputDialog.getText(
        self,
        self.tr("Переименовать узел"),
        self.tr("Отображаемое название"),
        text=str(node.title or node.node_type or ""),
    )
    if not ok:
        return
    result = update_graph_node(self._graph_spec, node_id, title=str(text or ""))
    if not result.ok:
        QMessageBox.warning(self, self.tr("Невозможно переименовать узел"), result.message)
        return
    self.graph_view.set_graph_spec(self._graph_spec)
    self.graph_view.select_node(node_id)
    self._record_history("Rename node")
    self.set_status_message(self.tr("Узел потока методов переименован"))
    self.refresh_view()
    self.changed.emit()


def _set_graph_node_enabled(self, node_id: str, enabled: bool) -> None:
    if self._is_graph_node_locked(node_id):
        self.set_status_message(self.tr("Разблокируйте узел перед изменением его состояния"))
        return
    if not enabled and self._is_required_graph_node(node_id):
        self.set_status_message(
            self.tr("Обязательные ноды Input Image и Result Output всегда остаются включёнными")
        )
        return
    result = update_graph_node(self._graph_spec, node_id, enabled=bool(enabled))
    if not result.ok:
        QMessageBox.warning(self, self.tr("Невозможно обновить узел"), result.message)
        return
    self.graph_view.set_graph_spec(self._graph_spec)
    self.graph_view.select_node(node_id)
    self._record_history("Enable node" if enabled else "Disable node")
    self.set_status_message(self.tr("Узел потока методов обновлён"))
    self.refresh_view()
    self.changed.emit()


def _open_node_settings_dialog(self, node_id: str) -> None:
    node = self._find_node_by_id(node_id)
    if node is None:
        return
    if is_graph_node_locked(node):
        self.set_status_message(self.tr("Разблокируйте узел перед редактированием настроек"))
        return
    dialog = AdvancedMethodNodeSettingsDialog(node, self)
    if dialog.exec() != dialog.DialogCode.Accepted:
        return
    try:
        title, enabled, params = dialog.get_result()
    except Exception as exc:
        QMessageBox.warning(self, self.tr("Некорректные настройки"), str(exc))
        return
    result = update_graph_node(
        self._graph_spec,
        node_id,
        title=title,
        enabled=enabled,
        params=params,
    )
    if not result.ok:
        QMessageBox.warning(self, self.tr("Невозможно обновить узел"), result.message)
        return
    self.graph_view.set_graph_spec(self._graph_spec)
    self.graph_view.select_node(node_id)
    self._record_history("Update node settings")
    self.set_status_message(self.tr("Настройки узла потока методов обновлены"))
    self.refresh_view()
    self.changed.emit()


def _on_add_node_clicked(self) -> None:
    menu = QMenu(self)
    categories = defaultdict(list)
    for node_type, descriptor in sorted(
        get_graph_node_catalog().items(),
        key=lambda item: (
            str(item[1].category or ""),
            str(item[1].title or item[0]),
        ),
    ):
        if self._protect_required_nodes_enabled() and str(node_type or "") in {"source_image", "result_output"}:
            continue
        categories[str(descriptor.category or "general")].append((node_type, descriptor))

    for category, entries in sorted(categories.items(), key=lambda item: item[0]):
        submenu = menu.addMenu(self._format_category_title(category))
        for node_type, descriptor in entries:
            action = submenu.addAction(str(descriptor.title or node_type))
            action.setToolTip(str(node_type))
            action.triggered.connect(
                lambda _checked=False, value=node_type: self._add_node_type(value)
            )
    menu.exec(self.add_node_btn.mapToGlobal(self.add_node_btn.rect().bottomLeft()))


def _add_node_type(self, node_type: str, *, position: tuple[float, float] | None = None) -> None:
    normalized_node_type = str(node_type or "").strip()
    if self._protect_required_nodes_enabled() and normalized_node_type in {"source_image", "result_output"}:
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
                self.tr("Обязательная нода уже присутствует в графе и защищена от удаления")
            )
            self.refresh_view()
            return
    if position is None:
        position = self._suggest_new_node_position()
    result = add_graph_node(self._graph_spec, normalized_node_type, position=position)
    if not result.ok:
        QMessageBox.warning(self, self.tr("Невозможно добавить узел"), result.message)
        return
    self._apply_node_layout_defaults_to_graph()
    self.graph_view.set_graph_spec(self._graph_spec)
    if result.node is not None:
        self.graph_view.select_node(result.node.id)
    self._record_recent_node_type(normalized_node_type)
    self._record_history("Add node")
    self.set_status_message(result.message or self.tr("Узел потока методов добавлен"))
    self.refresh_view()
    self.changed.emit()


def _on_delete_node_clicked(self) -> None:
    node = self.graph_view.get_selected_node()
    if node is None:
        if self.graph_view.get_selected_comment_frames() or self.graph_view.get_selected_edges():
            self._delete_selected_items()
            return
        QMessageBox.information(
            self,
            self.tr("Удалить узел"),
            self.tr("Сначала выберите узел в потоке методов."),
        )
        return
    if is_graph_node_locked(node):
        self.set_status_message(self.tr("Разблокируйте узел перед удалением"))
        return
    if self._is_required_graph_node(node):
        self.set_status_message(
            self.tr("Обязательные ноды Input Image и Result Output защищены и не удаляются")
        )
        return
    result = remove_graph_node(self._graph_spec, node.id)
    if not result.ok:
        QMessageBox.warning(self, self.tr("Невозможно удалить узел"), result.message)
        return
    self.graph_view.set_graph_spec(self._graph_spec)
    self._record_history("Delete node")
    self.set_status_message(result.message or self.tr("Узел потока методов удалён"))
    self.refresh_view()
    self.changed.emit()


def _on_connect_nodes_clicked(self) -> None:
    source_node = self._choose_node(
        title=self.tr("Выберите исходный узел"),
        label=self.tr("Выходной узел"),
        require_outputs=True,
        selected_first=True,
    )
    if source_node is None:
        return
    if is_graph_node_locked(source_node):
        self.set_status_message(self.tr("Разблокируйте исходный узел перед созданием связей"))
        return
    if not source_node.outputs:
        QMessageBox.information(
            self,
            self.tr("Соединить узлы"),
            self.tr("У выбранного исходного узла нет выходов."),
        )
        return
    source_port = self._choose_port(
        title=self.tr("Выберите исходный выход"),
        label=self.tr("Выходной порт"),
        ports=source_node.outputs,
    )
    if source_port is None:
        return

    target_candidates = []
    for node in (self._graph_spec.nodes or []):
        if str(node.id or "") == str(source_node.id or ""):
            continue
        if is_graph_node_locked(node):
            continue
        matching_inputs = [
            port
            for port in (node.inputs or ())
            if str(port.kind or "") == str(source_port.kind or "")
        ]
        if matching_inputs:
            target_candidates.append(node)
    if not target_candidates:
        QMessageBox.information(
            self,
            self.tr("Соединить узлы"),
            self.tr("Не найдено совместимых целевых узлов для этого типа выхода."),
        )
        return

    target_node = self._choose_node(
        title=self.tr("Выберите целевой узел"),
        label=self.tr("Входной узел"),
        nodes=target_candidates,
    )
    if target_node is None:
        return
    if is_graph_node_locked(target_node):
        self.set_status_message(self.tr("Разблокируйте целевой узел перед созданием связей"))
        return
    occupied_target_ports = {
        str(edge.target_port_key or "")
        for edge in (self._graph_spec.edges or [])
        if str(edge.target_node_id or "") == str(target_node.id or "")
        and bool(getattr(edge, "enabled", True))
    }
    target_port = self._choose_port(
        title=self.tr("Выберите целевой вход"),
        label=self.tr("Входной порт"),
        ports=[
            port
            for port in (target_node.inputs or ())
            if str(port.kind or "") == str(source_port.kind or "")
            and (
                bool(getattr(port, "multi_input", False))
                or str(port.key or "") not in occupied_target_ports
            )
        ],
    )
    if target_port is None:
        return
    impact = preview_graph_connection_impact(
        self._graph_spec,
        source_node_id=source_node.id,
        source_port_key=source_port.key,
        target_node_id=target_node.id,
        target_port_key=target_port.key,
    )
    if not self._confirm_connection_impact(
        impact,
        action_label=self.tr("Эта связь"),
        title="Confirm Connection",
        source_node_id=source_node.id,
        source_port_key=source_port.key,
        target_node_id=target_node.id,
        target_port_key=target_port.key,
    ):
        return
    result = connect_graph_nodes(
        self._graph_spec,
        source_node_id=source_node.id,
        source_port_key=source_port.key,
        target_node_id=target_node.id,
        target_port_key=target_port.key,
    )
    if not result.ok:
        QMessageBox.warning(self, self.tr("Невозможно соединить узлы"), result.message)
        return
    self.graph_view.set_graph_spec(self._graph_spec)
    self.graph_view.select_node(target_node.id)
    self._record_history("Connect nodes")
    self.set_status_message(
        self._connection_success_message(
            result.message or self.tr("Узлы потока методов соединены"),
            impact,
        )
    )
    self.refresh_view()
    self.changed.emit()


def _on_disconnect_edge_clicked(self) -> None:
    edge = self._choose_edge()
    if edge is None:
        return
    result = disconnect_graph_edge(self._graph_spec, edge.id)
    if not result.ok:
        QMessageBox.warning(self, self.tr("Невозможно разъединить"), result.message)
        return
    self.graph_view.set_graph_spec(self._graph_spec)
    self._record_history("Delete connection")
    self.set_status_message(result.message or self.tr("Связь потока методов удалена"))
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
    available_nodes = list(nodes or (self._graph_spec.nodes or []))
    if require_outputs:
        available_nodes = [node for node in available_nodes if (node.outputs or ())]
    if not available_nodes:
        return None
    labels = []
    label_to_node = {}
    selected_id = self.graph_view.get_selected_node_id()
    current_index = 0
    for idx, node in enumerate(available_nodes):
        display = f"{node.title} [{node.node_type}]"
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
        if bool(getattr(port, "optional", False)):
            display += " (optional)"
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


def _choose_edge(self):
    edges = list(self._graph_spec.edges or [])
    if not edges:
        QMessageBox.information(
            self,
            self.tr("Разъединить"),
            self.tr("Нет связей для удаления."),
        )
        return None
    node_by_id = {node.id: node for node in (self._graph_spec.nodes or [])}
    labels = []
    label_to_edge = {}
    for edge in edges:
        source = node_by_id.get(edge.source_node_id)
        target = node_by_id.get(edge.target_node_id)
        display = (
            f"{getattr(source, 'title', edge.source_node_id)}:{edge.source_port_key} -> "
            f"{getattr(target, 'title', edge.target_node_id)}:{edge.target_port_key}"
        )
        labels.append(display)
        label_to_edge[display] = edge
    choice, ok = QInputDialog.getItem(
        self,
        self.tr("Разъединить"),
        self.tr("Связь"),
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
    words = [chunk for chunk in str(category or "general").replace("_", " ").split() if chunk]
    if not words:
        return "Общие"
    return " ".join(word[:1].upper() + word[1:] for word in words)


GRAPH_EDIT_METHOD_NAMES = [
    "_on_graph_view_node_context_menu",
    "_on_graph_view_edge_context_menu",
    "_on_graph_view_comment_frame_context_menu",
    "_on_graph_view_canvas_context_menu",
    "_open_add_comment_frame_dialog",
    "_create_frame_from_selection",
    "_edit_comment_frame",
    "_delete_comment_frame",
    "_find_node_by_id",
    "_find_edge_by_id",
    "_find_comment_frame_by_id",
    "_choose_detach_edge_for_output",
    "_edge_kind",
    "_insert_reroute_for_edge",
    "_rename_graph_node",
    "_set_graph_node_enabled",
    "_open_node_settings_dialog",
    "_on_add_node_clicked",
    "_add_node_type",
    "_on_delete_node_clicked",
    "_on_connect_nodes_clicked",
    "_on_disconnect_edge_clicked",
    "_choose_node",
    "_choose_port",
    "_choose_edge",
    "_suggest_new_node_position",
    "_suggest_new_group_position",
    "_format_category_title",
]


def bind_graph_edit_methods(target_cls) -> None:
    bind_methods(target_cls, globals(), GRAPH_EDIT_METHOD_NAMES)
