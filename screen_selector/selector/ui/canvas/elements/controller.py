import logging
from PySide6.QtCore import QCoreApplication, QObject, QPointF, QRectF, QT_TRANSLATE_NOOP, Signal
from typing import Optional
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.selection_subject import SelectionSubjectKind
from screen_selector.shared.enums import ResizeHandleType
from screen_selector.selector.ui.canvas.interaction.frames import handles
from screen_selector.selector.ui.canvas.elements import interaction_flow
from screen_selector.selector.ui.canvas.elements import lifecycle_helpers
from screen_selector.selector.application.region_draft import RegionDraft
from screen_selector.selector.application.creation_tools import (
    SHAPE_MAGNETIC_PATH,
    creation_spec_for_mode,
)
from screen_selector.selector.ui.canvas.elements.settings_adapter import (
    GeometrySettingsAccessor,
)
from screen_selector.selector.application.element_resource_lifecycle import (
    cleanup_removed_element_resources,
)

logger = logging.getLogger(__name__)


class ElementController(QObject):
    element_created = Signal(str)
    # Special signal for launching the voice annotation widget
    voice_annotation_requested = Signal(str)
    element_selected = Signal(object)
    element_removed = Signal(str)  # <--- ADDED
    interaction_gesture_started = Signal(str)
    interaction_gesture_finished = Signal(str)
    creation_started = Signal(str)
    creation_finished = Signal(str)

    def __init__(
        self,
        view,
        graph_manager,
        selection_manager,
        elements_cache,
        main_window_logic,
        canvas_controller,
        parent=None,
    ):
        super().__init__(parent)
        self.view = view
        self.graph_manager = graph_manager
        self.selection_manager = selection_manager
        self.elements_cache = elements_cache
        self.main_window_logic = main_window_logic
        self.canvas_controller = canvas_controller
        # Creation states
        self.is_creating_element = False
        # Polygon
        self.is_creating_polygon = False
        # Lasso
        self.is_creating_lasso = False
        self.magnetic_lasso_session = None
        self._magnetic_lasso_creation_mode = None
        self.region_draft: RegionDraft | None = None
        self._creation_finished_emitted_for_gesture = False
        self._lasso_interaction_active = False

        self.settings_accessor = GeometrySettingsAccessor(
            main_window_logic.settings_manager
        )

    def _get_close_snap_radius(self) -> float:
        return self.settings_accessor.get_close_snap_radius()

    def _get_handle_size(self) -> float:
        try:
            return float(self.settings_accessor.get_handle_size())
        except Exception:
            return 8.0

    def handle_mouse_press(self, event, mode):
        from screen_selector.program_mode_runtime import program_mode_projection_error
        projection_error = program_mode_projection_error(self.main_window_logic)
        if projection_error:
            message = QCoreApplication.translate(
                "ElementController", "Создание заблокировано: режим программы не восстановлен. {reason}"
            ).format(reason=projection_error)
            status = getattr(self.main_window_logic, "update_status_bar", None)
            if callable(status):
                status(message)
            return
        polygon_was_active = self.is_creating_polygon
        lasso_was_active = self.is_creating_lasso
        creation_was_active = self._active_creation_gesture_kind()
        interaction_flow.handle_mouse_press(self, event, mode)
        if not polygon_was_active and self.is_creating_polygon:
            self.interaction_gesture_started.emit("region_draft")
        if not lasso_was_active and self.is_creating_lasso:
            self._lasso_interaction_active = True
            spec = creation_spec_for_mode(mode)
            self.interaction_gesture_started.emit(
                "magnetic_lasso"
                if spec is not None and spec.shape == SHAPE_MAGNETIC_PATH
                else "region_draft"
            )
        creation_kind = self._active_creation_gesture_kind()
        if creation_was_active is None and creation_kind is not None:
            self._creation_finished_emitted_for_gesture = False
            self.creation_started.emit(creation_kind)
        self.canvas_controller.update_view()

    def _active_creation_gesture_kind(self) -> str | None:
        if self.is_creating_polygon:
            return "element_polygon"
        if self.is_creating_lasso:
            return "element_lasso"
        if self.is_creating_element:
            shape_type = self.region_draft.shape
            return f"element_{shape_type}"
        return None

    def _emit_creation_finished(self, creation_kind: str) -> None:
        if self._creation_finished_emitted_for_gesture:
            return
        self._creation_finished_emitted_for_gesture = True
        self.creation_finished.emit(creation_kind)

    def handle_mouse_move(self, event, mode):
        interaction_flow.handle_mouse_move(self, event, mode)

    def handle_mouse_release(self, event, mode):
        creation_kind = self._active_creation_gesture_kind()
        lasso_was_active = self.is_creating_lasso
        interaction_flow.handle_mouse_release(self, event, mode)
        if lasso_was_active and not self.is_creating_lasso:
            self._finish_lasso_interaction()
        if creation_kind is not None and self._active_creation_gesture_kind() is None:
            self._emit_creation_finished(creation_kind)

    def reset_state(self):
        polygon_was_active = self.is_creating_polygon
        creation_kind = self._active_creation_gesture_kind()
        self.is_creating_element = False
        self.is_creating_polygon = False
        self.is_creating_lasso = False
        self.magnetic_lasso_session = None
        self._magnetic_lasso_creation_mode = None

        self.region_draft = None
        self.active_vertex_index = None
        clear_segment = getattr(self.view, "clear_active_segment_line", None)
        if (
            callable(clear_segment)
            and getattr(self.view, "active_segment_line", None) is not None
        ):
            clear_segment()
        if polygon_was_active:
            self.interaction_gesture_finished.emit("region_draft")
        self._finish_lasso_interaction()
        if creation_kind is not None:
            self._emit_creation_finished(creation_kind)

    def add_element_programmatically(
        self, element: ScreenElement, skip_signal: bool = False
    ) -> bool:
        """Publish a graph-owned element to the Canvas controller.

        The live Canvas deliberately shares ``GraphManager.elements`` with the
        controller cache.  A canonical creation therefore reaches this method
        after the graph has registered the exact same object.  That is not a
        duplicate; only a different object under the same id is a conflict.
        """
        if not element or not element.id:
            logger.error(
                "ElementController: Attempted to add an invalid or ID-less element programmatically."
            )
            return False

        existing = self.elements_cache.get(element.id)
        graph_elements = getattr(self.graph_manager, "elements", None)
        shared_graph_cache = self.elements_cache is graph_elements
        if existing is not None:
            if not (shared_graph_cache and existing is element):
                logger.error(
                    "ElementController: refusing to create duplicate element %s.",
                    element.id,
                )
                return False
        else:
            self.elements_cache[element.id] = element
        logger.debug(
            f"ElementController: Programmatically added element {element.id} to cache."
        )

        if not skip_signal:
            # On programmatic addition, especially during loading, elements_changed_signal of CanvasController may be more appropriate
            # than element_created, which is usually used for interactive creation.
            if self.canvas_controller and hasattr(
                self.canvas_controller, "elements_changed_signal"
            ):
                self.canvas_controller.elements_changed_signal.emit()
            else:
                self.element_created.emit(
                    element.id
                )  # Fallback if canvas_controller or the signal is missing

        self.canvas_controller.data_manager.trigger_auto_save()  # <--- AUTOSAVE
        # self.canvas_controller.update_view() # CanvasController will call update_view after this operation
        return True

    def update_element_programmatically(
        self,
        element: ScreenElement,
        *,
        skip_signal: bool = False,
    ) -> bool:
        """Replace an existing confirmed element through selector-owned mutation."""
        if not isinstance(element, ScreenElement) or not str(element.id or "").strip():
            logger.error("ElementController: invalid programmatic element update.")
            return False
        if element.id not in self.elements_cache:
            logger.error(
                "ElementController: update requested for missing element %s.",
                element.id,
            )
            return False
        if not self.canvas_controller.require_objects_unlocked(
            [("element", element.id)],
            operation="update_element_programmatically",
        ):
            logger.warning(
                "ElementController: canonical update blocked for locked element %s.",
                element.id,
            )
            return False
        graph_elements = getattr(self.graph_manager, "elements", None)
        if (
            isinstance(graph_elements, dict)
            and graph_elements is not self.elements_cache
        ):
            if element.id not in graph_elements:
                logger.error(
                    "ElementController: graph/cache ownership diverged for element %s.",
                    element.id,
                )
                return False
        graph = getattr(self.graph_manager, "graph", None)
        if graph is not None and not graph.has_node(element.id):
            logger.error(
                "ElementController: graph node is missing for programmatic update %s.",
                element.id,
            )
            return False
        self.elements_cache[element.id] = element
        if (
            isinstance(graph_elements, dict)
            and graph_elements is not self.elements_cache
        ):
            graph_elements[element.id] = element
        if graph is not None:
            graph.nodes[element.id]["data"] = element
            graph.nodes[element.id]["label"] = element.name
            graph.nodes[element.id]["uuid_val"] = element.uuid_val
        if not skip_signal:
            self.canvas_controller.elements_changed_signal.emit()
        self.canvas_controller.data_manager.trigger_auto_save()
        return True

    def _get_resize_handle_at_point(
        self, element: ScreenElement, point: QPointF
    ) -> ResizeHandleType | None:
        handle = handles.resize_handle_at_point(self, element, point)
        return None if isinstance(handle, tuple) else handle

    def get_resize_handles_rects(self, element_id: str) -> dict | None:
        return handles.resize_handle_rects(self, self.elements_cache.get(element_id))

    def _finish_creating_element(
        self, rect: QRectF, **kwargs
    ) -> Optional[ScreenElement]:
        return lifecycle_helpers.finish_creating_element(self, rect, **kwargs)

    def delete_selected_element(self) -> None:
        gateway = getattr(
            self.canvas_controller,
            "_project_mutation_gateway",
            lambda: None,
        )()
        if gateway is not None:
            selected_id = str(
                self.canvas_controller.selection_subject.id
                if self.canvas_controller.selection_subject.kind
                == SelectionSubjectKind.ELEMENT
                else ""
            )
            if not selected_id:
                return
            gateway.run_element_deletion(
                selected_id,
                self._delete_selected_element_without_history,
                label=QT_TRANSLATE_NOOP("HistoryEntry", "Удалить элемент"),
            )
            return
        self._delete_selected_element_without_history()

    def _delete_selected_element_without_history(self) -> None:
        selected_id = (
            self.canvas_controller.selection_subject.id
            if self.canvas_controller.selection_subject.kind
            == SelectionSubjectKind.ELEMENT
            else None
        )
        if selected_id:
            if not self.canvas_controller.require_element_delete_unlocked(selected_id):
                logger.warning(
                    "ElementController: delete blocked by a locked related object for %s",
                    selected_id,
                )
                return
            logger.info(
                f"ElementController: Request to delete the selected element with numeric ID: {selected_id}"
            )

            # Get the UUID before deletion for logging or other needs, if necessary
            element_to_delete_from_cache = self.elements_cache.get(selected_id)
            uuid_val_for_log = (
                element_to_delete_from_cache.uuid_val
                if element_to_delete_from_cache
                else "N/A"
            )

            removed_from_graph = self.graph_manager.remove_element(selected_id)

            # Remove from the local ElementController cache
            if selected_id in self.elements_cache:
                del self.elements_cache[selected_id]
                logger.debug(
                    f"ElementController: Element {selected_id} (UUID: {uuid_val_for_log}) removed from the local cache."
                )
            else:
                logger.warning(
                    f"ElementController: Element {selected_id} (UUID: {uuid_val_for_log}) not found in the local cache during deletion."
                )

            if removed_from_graph:
                cleanup_result = cleanup_removed_element_resources(
                    self.main_window_logic,
                    selected_id,
                )
                if not cleanup_result.success:
                    logger.error(
                        "ElementController: related resource cleanup incomplete element=%s errors=%s",
                        selected_id,
                        list(cleanup_result.errors),
                    )
                    show_status = getattr(
                        self.main_window_logic,
                        "update_status_bar",
                        None,
                    )
                    if callable(show_status):
                        show_status(
                            QCoreApplication.translate(
                                "ElementActionService",
                                "Рамка удалена, но часть связанных CV-ресурсов удалить не удалось. Подробности записаны в лог.",
                            )
                        )
                service = getattr(
                    self.canvas_controller,
                    "selection_area_service",
                    None,
                )
                if service is None:
                    logger.error(
                        "ElementController: selection area service missing while "
                        "deleting element %s.",
                        selected_id,
                    )
                else:
                    service.detach_features_from_removed_owner(
                        selected_id,
                        reason="element_controller_delete",
                    )
                logger.info(
                    f"ElementController: Element {selected_id} (UUID: {uuid_val_for_log}) successfully deleted from GraphManager."
                )
                # Update the view (CanvasView must react to the change in GraphManager or through a signal)
                self.element_removed.emit(
                    selected_id
                )  # Pass the numeric ID of the deleted element
                self.canvas_controller.update_view()
            else:
                logger.error(
                    f"ElementController: Failed to delete element {selected_id} (UUID: {uuid_val_for_log}) from GraphManager."
                )
        else:
            logger.info("ElementController: No selected element to delete.")

    def finish_polygon_creation(self, force_close: bool = False) -> bool:
        polygon_was_active = self.is_creating_polygon
        created = lifecycle_helpers.finish_polygon_creation(self, force_close)
        if (
            polygon_was_active
            and not self.is_creating_polygon
            and not self._creation_finished_emitted_for_gesture
        ):
            self.interaction_gesture_finished.emit("region_draft")
            self._emit_creation_finished("element_polygon")
        return created

    def finish_magnetic_lasso_creation(self, *, confirmed: bool = False) -> bool:
        was_active = self.is_creating_lasso
        handled = interaction_flow.finish_magnetic_lasso_creation(
            self,
            confirmed=confirmed,
        )
        if handled and was_active and not self.is_creating_lasso:
            self._finish_lasso_interaction()
            self._emit_creation_finished("element_lasso")
        return handled

    def cancel_magnetic_lasso_creation(self) -> bool:
        was_active = self.is_creating_lasso
        handled = interaction_flow.cancel_magnetic_lasso_creation(self)
        if handled and was_active:
            self._finish_lasso_interaction()
            self._emit_creation_finished("element_lasso")
        return handled

    def _finish_lasso_interaction(self) -> None:
        if not self._lasso_interaction_active:
            return
        self._lasso_interaction_active = False
        self.interaction_gesture_finished.emit("magnetic_lasso")
        self.interaction_gesture_finished.emit("region_draft")

    def undo_magnetic_lasso_anchor(self) -> bool:
        return interaction_flow.undo_magnetic_lasso_anchor(self)

    def widen_magnetic_lasso(self) -> bool:
        return interaction_flow.adjust_magnetic_lasso_width(self, 1)

    def narrow_magnetic_lasso(self) -> bool:
        return interaction_flow.adjust_magnetic_lasso_width(self, -1)

    def refresh_magnetic_lasso_preview(self) -> bool:
        return interaction_flow.refresh_magnetic_lasso_preview(self)
