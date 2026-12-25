from ui_common import notifications

import logging
from PySide6.QtCore import QCoreApplication, QObject, QPointF, QT_TRANSLATE_NOOP, Signal
from PySide6.QtWidgets import (
    QMenu,
    QDialog,
    QVBoxLayout,
    QTextEdit,
    QDialogButtonBox,
    QLabel,
)
from PySide6.QtGui import QAction
from typing import Dict
from ui_common.agent_ui_hooks import add_message_action
from ui_common.voice_input import VoiceInputRow

from screen_selector.selector.application.relation_service import RelationService
from screen_selector.selector.ui.canvas.interaction.frames.picking import (
    choose_at_point,
)
from screen_selector.selector.ui.canvas.interaction.frames.hover import (
    set_hover_subject,
)

# EdgeRendererView, GraphManager and so on are expected to be passed in or imported
# from ..views.edge_renderer_view import EdgeRendererView
# from ....core.selection_manager import GraphManager
from screen_selector.shared.enums import InteractionMode
from screen_selector.selector.domain.models import (
    EdgeEndpoint,
    ScreenElement,
    Edge,
    EdgeType,
)
from screen_selector.selector.domain.relation_types import (
    relation_type_specs_for_endpoints,
)
from screen_selector.selector.domain.selection_subject import (
    SelectionSubject,
    SelectionSubjectKind,
)
from screen_selector.selector.ui.relation_type_presenter import (
    relation_type_description,
    relation_type_label,
)
from screen_selector.selector.ui.dataset_area_relation_warning import (
    relation_for_dataset_choice,
)
from screen_selector.selector.ui.context_menu import (
    add_owned_submenu,
    popup_context_menu,
)

logger = logging.getLogger(__name__)


class EdgeController(QObject):
    interaction_gesture_started = Signal(str)
    interaction_gesture_finished = Signal(str)

    def __init__(
        self,
        view,
        graph_manager,
        selection_manager,
        elements_cache: Dict[str, ScreenElement],
        main_window_logic,
        canvas_controller,
        parent=None,
    ):
        """
        Initializes EdgeController with the components and states needed to manage edges.

        Args:
            view: CanvasWidgetView instance.
            graph_manager: Manages the graph data structure.
            selection_manager: Handles the selection logic on Canvas.
            elements_cache: Dictionary that stores cached elements by their identifiers.
            main_window_logic: Main window logic for handling the application state.
            canvas_controller: CanvasController for interacting with the main canvas.
            parent: Parent QObject, if any.
        """
        super().__init__(parent)
        self.view = view
        self.graph_manager = graph_manager
        self.selection_manager = selection_manager
        self.elements_cache = elements_cache
        self.main_window_logic = main_window_logic
        self.canvas_controller = canvas_controller
        self.relation_service = RelationService(
            graph_manager=self.graph_manager,
            elements_map=self.elements_cache,
            features_map=getattr(self.canvas_controller, "features_map", {}),
            mutation_guard=self.canvas_controller.require_objects_unlocked,
            feature_profile_owner=self.main_window_logic,
        )

        # States related to dragging edges
        self.dragging_marker_info = None
        self.drag_edge_start_pos = None
        self.drag_edge_current_pos = None
        self.drag_edge_start_subject: SelectionSubject | None = None
        self.drag_relation_revision = ""
        self._hover_preflight_key: tuple[str, str, str, str, str, str] | None = None
        self._hover_preflight_result = None
        self.is_dragging_edge = False
        self.relation_pending = False
        self.repeat_relation = False
        self.repoint_request = None
        self.temp_connection_possible = False  # For highlighting a possible connection
        self.relation_type = EdgeType.HIERARCHY

    def set_relation_type(self, edge_type: EdgeType | str) -> None:
        resolved = (
            edge_type
            if isinstance(edge_type, EdgeType)
            else EdgeType.from_string(str(edge_type))
        )
        if resolved == self.relation_type:
            return
        self.reset_state()
        self.relation_type = resolved

    def _notify_edges_changed(self) -> None:
        if self.canvas_controller:
            self.canvas_controller.update_view()
            self.canvas_controller.edges_changed_signal.emit()
            data_manager = getattr(self.canvas_controller, "data_manager", None)
            if data_manager and hasattr(data_manager, "trigger_auto_save"):
                data_manager.trigger_auto_save()
        main_window = getattr(self, "main_window_logic", None)
        mark_dirty = getattr(main_window, "mark_dirty", None)
        if (
            callable(mark_dirty)
            and getattr(main_window, "project_undo_service", None) is None
        ):
            mark_dirty()

    def handle_mouse_press(self, event, mode) -> bool:
        """Tries to start dragging a new edge if the press is on an element.
        Returns True if dragging started, otherwise False.
        """
        if mode != InteractionMode.RELATION:
            return False

        pos = self.view.map_widget_to_canvas(event.position())
        start_subject = self.find_subject_at_point(pos)
        if start_subject is None:
            self.reset_state()
            return False
        return self.begin_relation(start_subject)

    def begin_relation(self, start_subject, *, persistent=False) -> bool:
        self.reset_state()
        if not self._subject_layer_editable(start_subject):
            self._report_subject_layer_locked(start_subject)
            self.reset_state()
            return False
        anchor = self._subject_anchor(start_subject)
        if anchor is None:
            logger.error(
                "EdgeController: relation source has no anchor: %s",
                start_subject,
            )
            self.reset_state()
            return False

        self.is_dragging_edge = True
        self.relation_pending = persistent
        self.drag_edge_start_subject = start_subject
        self.drag_relation_revision = self.relation_service.revision
        self.drag_edge_start_pos = anchor
        self.drag_edge_current_pos = anchor
        if persistent:
            self.interaction_gesture_started.emit("relation")
            updater = getattr(self.main_window_logic, "update_status_bar", None)
            if callable(updater):
                updater(self.tr("Создать связь: кликните целевую область. Esc — отмена."))
        logger.debug(
            "EdgeController: relation drag started from %s at %s",
            start_subject,
            anchor,
        )
        if self.canvas_controller:
            self.canvas_controller.update_view()
        return True

    def handle_mouse_move(self, event, mode):
        # Logic for edge-related modes
        if mode not in {InteractionMode.RELATION, InteractionMode.UNIVERSAL}:
            if self.is_dragging_edge:
                self.reset_state()
            return

        if not self.is_dragging_edge:
            return

        self.drag_edge_current_pos = self.view.map_widget_to_canvas(
            event.position()
        )  # Use drag_edge_current_pos
        target_subject = self.find_subject_at_point(self.drag_edge_current_pos)
        set_hover_subject(self.canvas_controller, target_subject)
        if self.repoint_request is not None:
            request = self.repoint_request
            result = (
                self.relation_service.preflight_repoint_edge_endpoint(
                    request.edge_id,
                    request.role,
                    EdgeEndpoint(target_subject.kind, target_subject.id),
                    expected_revision=request.revision,
                )
                if target_subject is not None
                else None
            )
            self.temp_connection_possible = bool(result and result.ok)
            self.canvas_controller.update_view()
            return
        source_subject = self.drag_edge_start_subject
        if (
            source_subject is None
            or target_subject is None
            or source_subject == target_subject
        ):
            self.temp_connection_possible = False
        else:
            edge_type = self.relation_type
            key = (
                source_subject.kind.value,
                source_subject.id,
                target_subject.kind.value,
                target_subject.id,
                edge_type.value,
                self.relation_service.revision,
            )
            if key != self._hover_preflight_key:
                self._hover_preflight_key = key
                self._hover_preflight_result = (
                    self.relation_service.preflight_create_edge(
                        EdgeEndpoint(source_subject.kind, source_subject.id),
                        EdgeEndpoint(target_subject.kind, target_subject.id),
                        edge_type=edge_type,
                        expected_revision=self.drag_relation_revision,
                        operation="relation_hover",
                    )
                )
            self.temp_connection_possible = bool(
                getattr(self._hover_preflight_result, "ok", False)
            )
        # logger.debug(f"EdgeController: Dragging edge. Current Pos: {self.drag_edge_current_pos}")
        if self.canvas_controller:
            self.canvas_controller.update_view()

    def handle_mouse_release(self, event, mode):
        if mode != InteractionMode.RELATION or self.relation_pending:
            return False

        if not self.is_dragging_edge:
            return False

        pos = self.view.map_widget_to_canvas(event.position())
        return self.complete_relation_at(pos)

    def complete_relation_at(self, pos):
        target_subject = self.find_subject_at_point(pos)
        if self.repoint_request is not None:
            from screen_selector.selector.ui.authoring.frames.relations import (
                complete_repoint,
            )

            return complete_repoint(self, target_subject)
        repeat = self.repeat_relation
        source_subject = self.drag_edge_start_subject
        revision = self.drag_relation_revision
        # The dataset warning can move focus. End pointer ownership before
        # opening it, while keeping the captured endpoints/revision immutable.
        self.reset_state()
        created_edge = False

        logger.debug(
            "EdgeController: relation drag released: %s -> %s",
            source_subject,
            target_subject,
        )

        if source_subject is None or target_subject is None:
            logger.info("EdgeController: relation drag has no target subject.")
        elif source_subject == target_subject:
            logger.info("EdgeController: refusing relation to the same subject.")
        elif not self._subject_layer_editable(target_subject):
            self._report_subject_layer_locked(target_subject)
        else:
            edge_type = self.relation_type
            preflight = self.relation_service.preflight_create_edge(
                EdgeEndpoint(source_subject.kind, source_subject.id),
                EdgeEndpoint(target_subject.kind, target_subject.id),
                edge_type=edge_type,
                expected_revision=revision,
                operation="relation_commit",
            )
            created_edge = bool(
                preflight.ok
                and self.canvas_controller.create_subject_relation(
                    source_subject,
                    target_subject,
                    edge_type=edge_type,
                )
            )
            if not preflight.ok:
                self._report_relation_preflight_failed(preflight.code)
            elif not created_edge:
                self._report_relation_creation_failed()

        self.reset_state()
        if self.canvas_controller:
            self.canvas_controller.update_view()
        if (
            repeat
            and source_subject is not None
            and (created_edge or revision == self.relation_service.revision)
        ):
            if self.begin_relation(source_subject, persistent=True):
                self.repeat_relation = True
        return created_edge

    def reset_state(self):
        """Resets the controller's internal state related to the current operation."""
        was_pending = self.relation_pending
        self.repeat_relation = False
        self.repoint_request = None
        self.relation_pending = False
        if self.is_dragging_edge:
            set_hover_subject(self.canvas_controller, None)
        self.is_dragging_edge = False
        self.drag_edge_start_pos = None
        self.drag_edge_current_pos = None
        self.drag_edge_start_subject = None
        self.drag_relation_revision = ""
        self._hover_preflight_key = None
        self._hover_preflight_result = None
        self.temp_connection_possible = False
        self.dragging_marker_info = None
        if was_pending:
            self.interaction_gesture_finished.emit("relation")

    def find_subject_at_point(
        self,
        point: QPointF,
    ) -> SelectionSubject | None:
        return choose_at_point(
            self.canvas_controller, point, objects_only=True, remember=False
        )

    def _subject_anchor(
        self,
        subject: SelectionSubject,
    ) -> QPointF | None:
        if subject.kind == SelectionSubjectKind.ELEMENT:
            element = self.elements_cache.get(subject.id)
            if element is None:
                return None
            return QPointF(
                (float(element.x1) + float(element.x2)) / 2.0,
                (float(element.y1) + float(element.y2)) / 2.0,
            )
        if subject.kind != SelectionSubjectKind.FEATURE:
            return None
        feature = getattr(self.canvas_controller, "features_map", {}).get(subject.id)
        if feature is None:
            return None
        geometry = getattr(feature, "geometry", None)
        if geometry is not None:
            return QPointF(
                float(geometry.x) + float(geometry.w) / 2.0,
                float(geometry.y) + float(geometry.h) / 2.0,
            )
        point = getattr(feature, "point", None) or getattr(
            feature,
            "target_point",
            None,
        )
        if point is None:
            return None
        return QPointF(float(point.x), float(point.y))

    def _subject_layer_editable(
        self,
        subject: SelectionSubject,
    ) -> bool:
        layer_id = (
            "features"
            if subject.kind == SelectionSubjectKind.FEATURE
            else "annotations"
        )
        try:
            return bool(
                self.view.layer_visible(layer_id)
                and not self.view.layer_locked(layer_id)
            )
        except Exception:
            logger.exception(
                "EdgeController: failed to read layer state for %s.",
                layer_id,
            )
            return False

    def _report_subject_layer_locked(
        self,
        subject: SelectionSubject,
    ) -> None:
        message = QCoreApplication.translate(
            "EdgeController",
            "Нельзя создать связь: слой субъекта скрыт или заблокирован.",
        )
        logger.error(
            "EdgeController: subject layer unavailable: %s",
            subject,
        )
        main_window = self.main_window_logic
        if main_window is not None and hasattr(main_window, "update_status_bar"):
            main_window.update_status_bar(message)
        notifications.warning(
            self.view,
            QCoreApplication.translate(
                "EdgeController",
                "Связь недоступна",
            ),
            message,
        )

    def _report_relation_creation_failed(self) -> None:
        title = QCoreApplication.translate(
            "EdgeController",
            "Связь не создана",
        )
        message = QCoreApplication.translate(
            "EdgeController",
            "Проверьте конечные точки, блокировки и активный режим.",
        )
        logger.error("EdgeController: relation creation was rejected.")
        notifications.warning(self.view, title, message)

    def _report_relation_preflight_failed(self, code: str) -> None:
        messages = {
            "already_exists": QCoreApplication.translate(
                "EdgeController", "Такая связь уже существует."
            ),
            "cycle": QCoreApplication.translate(
                "EdgeController", "Связь создаст цикл иерархии."
            ),
            "stale_revision": QCoreApplication.translate(
                "EdgeController",
                "Проект изменился во время жеста; начните связь заново.",
            ),
            "mutation_blocked": QCoreApplication.translate(
                "EdgeController", "Один из объектов заблокирован."
            ),
        }
        message = messages.get(
            str(code or ""),
            QCoreApplication.translate(
                "EdgeController", "Связь недопустима для выбранных объектов."
            ),
        )
        notifications.warning(
            self.view,
            QCoreApplication.translate("EdgeController", "Связь не создана"),
            message,
        )

    def add_edge_programmatically(self, edge: Edge, skip_signal: bool = False):
        """Adds an edge programmatically (for example, when loading from a file)."""
        if not self.graph_manager:
            logger.error("GraphManager is not available.")
            return
        if self._edge_has_hidden_endpoint(edge):
            logger.error(
                "EdgeController: refusing to add edge %s with hidden endpoint: %s -> %s",
                getattr(edge, "id", ""),
                edge.source,
                edge.target,
            )
            return

        logger.debug(
            "EdgeController: Programmatically adding edge %s from %s to %s",
            edge.id,
            edge.source,
            edge.target,
        )
        self.relation_service.add_edge_object(edge)

        if (
            not skip_signal
            and self.canvas_controller
            and hasattr(self.canvas_controller, "elements_changed_signal")
        ):
            self.canvas_controller.elements_changed_signal.emit()
        # self.canvas_controller.update_view() # CanvasController will call update_view after this operation
        data_manager = getattr(self.canvas_controller, "data_manager", None)
        if data_manager and hasattr(data_manager, "trigger_auto_save"):
            data_manager.trigger_auto_save()

    def _element_hidden(self, element_id: str | None) -> bool:
        if not self.canvas_controller or not element_id:
            return False
        is_visible = getattr(self.canvas_controller, "is_element_visible", None)
        if not callable(is_visible):
            return False
        element_exists = str(element_id) in self.elements_cache
        return element_exists and not is_visible(str(element_id))

    def _edge_has_hidden_endpoint(self, edge: Edge) -> bool:
        return self._endpoint_hidden(edge.source) or self._endpoint_hidden(edge.target)

    def _endpoint_hidden(self, endpoint: EdgeEndpoint) -> bool:
        if endpoint.kind == "dataset_model":
            return False
        if endpoint.kind == "element":
            return self._element_hidden(endpoint.id)
        if endpoint.kind == "feature":
            is_visible = getattr(self.canvas_controller, "is_feature_visible", None)
            return callable(is_visible) and not is_visible(endpoint.id)
        logger.error("EdgeController: unsupported endpoint kind: %s", endpoint.kind)
        return True

    def show_edge_context_menu(self, edge_id: str | None, global_pos) -> None:
        """Shows the context menu for changing the edge type and description."""
        if not edge_id:
            return
        edge = self.graph_manager.edge_objects.get(edge_id)
        if not edge:
            logger.warning(f"Context menu: edge {edge_id} not found")
            return

        menu = QMenu(self.view)
        from screen_selector.selector.ui.canvas.interaction.quick_tools import add_quick_tool_action

        add_quick_tool_action(menu, self.canvas_controller)
        from screen_selector.selector.ui.authoring.frames.relations import (
            add_repoint_actions,
        )

        add_repoint_actions(menu, self.canvas_controller, edge_id)

        # Submenu for changing the edge type
        type_menu = add_owned_submenu(
            menu, QCoreApplication.translate("EdgeController", "Тип связи")
        )

        def set_type(new_type: EdgeType):
            if edge.edge_type == new_type:
                return
            choice = self.canvas_controller.choose_dataset_area_relation(
                (
                    endpoint.id
                    for endpoint in (edge.source, edge.target)
                    if endpoint.kind == SelectionSubjectKind.ELEMENT
                ),
                force_prompt=True,
            )
            if choice is None:
                return
            new_type, properties = relation_for_dataset_choice(
                choice,
                edge.source,
                edge.target,
                new_type,
                self.elements_cache,
                edge.properties,
            )

            def operation():
                self.relation_service.set_edge_type(
                    edge.id, new_type, properties=properties
                )
                self._notify_edges_changed()

            gateway = getattr(
                self.canvas_controller,
                "_project_mutation_gateway",
                lambda: None,
            )()
            if gateway is not None:
                if (
                    edge.edge_type != EdgeType.HIERARCHY
                    and new_type != EdgeType.HIERARCHY
                ):
                    gateway.run_mapping_item_mutation(
                        "edges_map",
                        edge.id,
                        operation,
                        label=QT_TRANSLATE_NOOP("HistoryEntry", "Изменить тип связи"),
                    )
                else:
                    gateway.run(operation, label=QT_TRANSLATE_NOOP(
                        "HistoryEntry",
                        "Изменить тип связи",
                    ))
            else:
                operation()

        for spec in relation_type_specs_for_endpoints(
            edge.source.kind,
            edge.target.kind,
            include_dataset_model=edge.edge_type == EdgeType.DATASET_MODEL,
        ):
            action = QAction(relation_type_label(spec.edge_type), type_menu)
            action.setToolTip(relation_type_description(spec.edge_type))
            action.setCheckable(True)
            action.setChecked(edge.edge_type == spec.edge_type)
            action.triggered.connect(
                lambda _checked=False, edge_type=spec.edge_type: set_type(edge_type)
            )
            type_menu.addAction(action)

        # Changing the edge description
        act_edit_desc = QAction(
            QCoreApplication.translate("EdgeController", "Описание"), menu
        )

        def edit_description():
            current_text = edge.description or ""

            # Create a custom dialog
            dialog = QDialog(self.view)
            dialog.setWindowTitle(
                QCoreApplication.translate("EdgeController", "Описание связи")
            )
            dialog.setMinimumSize(400, 300)

            layout = QVBoxLayout(dialog)

            layout.addWidget(
                QLabel(
                    QCoreApplication.translate("EdgeController", "Введите описание:")
                )
            )

            text_edit = QTextEdit(dialog)
            text_edit.setPlainText(current_text)
            voice_row = VoiceInputRow(
                text_edit,
                tooltip=QCoreApplication.translate(
                    "EdgeController", "Ввести описание связи голосом"
                ),
                accessible_name=QCoreApplication.translate(
                    "EdgeController", "Голосовой ввод описания связи"
                ),
                parent=dialog,
            )
            voice_row.requested.connect(
                self.main_window_logic.ui_manager.start_text_dictation_for_editor
            )
            layout.addWidget(voice_row)

            # OK/Cancel buttons
            button_box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
            button_box.accepted.connect(dialog.accept)
            button_box.rejected.connect(dialog.reject)
            layout.addWidget(button_box)

            if dialog.exec() == QDialog.Accepted:
                text = text_edit.toPlainText()

                def operation():
                    self.relation_service.update_edge_description(edge.id, text)
                    self._notify_edges_changed()

                gateway = getattr(
                    self.canvas_controller,
                    "_project_mutation_gateway",
                    lambda: None,
                )()
                if gateway is not None:
                    if edge.edge_type != EdgeType.HIERARCHY:
                        gateway.run_mapping_item_mutation(
                            "edges_map",
                            edge.id,
                            operation,
                            label=QT_TRANSLATE_NOOP("HistoryEntry", "Изменить описание связи"),
                        )
                    else:
                        gateway.run(operation, label=QT_TRANSLATE_NOOP(
                            "HistoryEntry",
                            "Изменить описание связи",
                        ))
                else:
                    operation()

        act_edit_desc.triggered.connect(edit_description)

        # Deleting a relation
        act_delete = QAction(
            QCoreApplication.translate("EdgeController", "Удалить связь"), menu
        )

        def delete_edge():
            try:

                def operation():
                    removed = self.relation_service.remove_edge(edge_id)
                    if not removed:
                        return None
                    self._notify_edges_changed()
                    return removed

                gateway = getattr(
                    self.canvas_controller,
                    "_project_mutation_gateway",
                    lambda: None,
                )()
                removed = (
                    (
                        gateway.run_mapping_item_mutation(
                            "edges_map",
                            edge_id,
                            operation,
                            label=QT_TRANSLATE_NOOP("HistoryEntry", "Удалить связь"),
                        )
                        if edge.edge_type != EdgeType.HIERARCHY
                        else gateway.run(operation, label=QT_TRANSLATE_NOOP(
                            "HistoryEntry",
                            "Удалить связь",
                        ))
                    )
                    if gateway is not None
                    else operation()
                )
                if not removed:
                    logger.warning(f"Deletion: edge {edge_id} not found")
                    return
                logger.info(f"Relation {removed.id} deleted")
            except Exception as e:
                logger.error(f"Error deleting relation {edge_id}: {e}")

        act_delete.triggered.connect(delete_edge)

        locked = self.canvas_controller.is_object_locked("edge", edge.id)
        type_menu.setEnabled(not locked)
        act_edit_desc.setEnabled(not locked)
        act_delete.setEnabled(not locked)
        if locked:
            logger.info(
                "EdgeController: edit actions disabled for locked edge %s",
                edge.id,
            )

        menu.addAction(act_edit_desc)
        add_message_action(menu, self.view, [{"object_kind": "edge", "id": edge.id}])
        menu.addAction(act_delete)

        popup_context_menu(menu, global_pos)
