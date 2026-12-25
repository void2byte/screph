"""
Module for the information panel controller.
"""

from __future__ import annotations

import logging
from typing import Optional

from PySide6.QtCore import QObject, QTimer, Signal, Slot
from PySide6.QtWidgets import QTextEdit, QWidget

from screen_selector.cv.markup_types import MarkupTypeRef
from screen_selector.selector.domain.features import FeatureMatch
from screen_selector.selector.domain.models import (
    Edge,
    EdgeType,
    ImageAnnotationEntry,
    ScreenElement,
)
from screen_selector.selector.domain.selection_subject import (
    SelectionSubject,
    SelectionSubjectKind,
)
from ui_common.voice_input import VoiceInputRow

from ..views import MainInfoPanelView
from ..graph_node_thumbnails import GraphNodeThumbnailProvider
from screen_selector.selector.ui.authoring.menu.presenter import SubjectMenuPresenter
from .inspector_actions import (
    area_basket,
    area_membership,
    element_annotations,
    features,
    history,
    relations,
    selection,
    semantic_commands,
    series_annotations,
    series_capture,
    series_outputs,
    signal_wiring,
    subject_data,
    tree,
)

# from ....core.selection_manager import SelectionManager # SelectionManager is passed to the constructor

# Logger, if not defined yet
logger = logging.getLogger(__name__)


class InfoPanelController(QObject):
    # Signal that will be re-emitted for MainWindow
    element_selected_in_panel = Signal(object)  # element_id (str) or None
    feature_selected_in_panel = Signal(object)  # feature_id (str) or None

    def __init__(self, main_window, selection_manager, parent=None):
        super().__init__(parent)
        self.main_window = main_window  # For access to ScreenshotManager and mark_dirty
        self.selection_manager = selection_manager
        self._current_selection_subject = SelectionSubject.none()
        self.current_selected_match_id: Optional[str] = None
        self._selection_area_basket_element_ids: list[str] = []
        self._selection_area_basket_feature_ids: list[str] = []

        # View initialization
        self.view = MainInfoPanelView(
            controller=self, parent=main_window
        )  # Pass controller and main_window as the parent
        self.element_context_menu_controller = SubjectMenuPresenter(self)
        self._connect_view_signals()
        self._object_projection_timer = QTimer(self)
        self._object_projection_timer.setSingleShot(True)
        self._object_projection_timer.setInterval(0)
        self._object_projection_timer.timeout.connect(self.refresh_element_tree)
        self._graph_thumbnails = GraphNodeThumbnailProvider(main_window, parent=self)
        self.view.element_graph.set_thumbnail_provider(self._graph_thumbnails)
        self._graph_thumbnails.thumbnail_nodes_ready.connect(
            self.view.element_graph.invalidate_thumbnail_nodes
        )
        self._graph_thumbnails.pending_retry_requested.connect(
            self.view.element_graph.invalidate_pending_thumbnails
        )
        self.view.element_graph.thumbnail_requests_cancelled.connect(
            self._graph_thumbnails.cancel_pending
        )

    def _invalidate_graph_thumbnails(self, *_args):
        self._graph_thumbnails.invalidate()
        self.view.element_graph.invalidate_thumbnails()

    @Slot(object)
    def on_canvas_object_state_changed(self, payload):
        if isinstance(payload, dict) and set(payload) == {"last_roi_element_id"}:
            return
        # A branch transaction restores element and feature flags separately.
        # Project both final sets once, after the owner finishes the Qt turn.
        self._object_projection_timer.start()

    def get_view_widget(self) -> MainInfoPanelView:
        return self.view

    def _run_canvas_project_mutation(self, operation, *, label: str):
        return history.run_canvas_project_mutation(self, operation, label=label)

    def _run_canvas_element_mutation(
        self,
        element_ids,
        operation,
        *,
        label: str,
    ):
        return history.run_canvas_element_mutation(
            self, element_ids, operation, label=label
        )

    def _run_canvas_edge_mutation(
        self,
        edge: Edge | None,
        operation,
        *,
        label: str,
        target_edge_type: EdgeType | None = None,
    ):
        return history.run_canvas_edge_mutation(
            self, edge, operation, label=label, target_edge_type=target_edge_type
        )

    def _mark_dirty_for_legacy_host(self) -> None:
        """Keep legacy hosts dirty without overriding project history clean state."""

        return history.mark_dirty_for_legacy_host(self)

    def _capture_canvas_project_history_boundary(self):
        """Return ``(gateway, before_state)`` for legacy inspector mutations.

        A few inspector actions also touch artifact metadata and therefore
        cannot be expressed as a small CanvasController operation.  Capturing
        the canonical state at their shared boundary still gives them one
        project command while keeping selection/focus in local history."""

        return history.capture_canvas_project_history_boundary(self)

    def _capture_selection_area_membership_history_boundary(self, preview):
        """Capture the bounded participants named by one frozen membership plan."""

        return history.capture_selection_area_membership_history_boundary(self, preview)

    @staticmethod
    def _record_canvas_project_history_boundary(gateway, canvas, before, *, label: str):
        return history.record_canvas_project_history_boundary(
            gateway, canvas, before, label=label
        )

    @staticmethod
    def _rollback_canvas_project_history_boundary(boundary) -> None:
        return history.rollback_canvas_project_history_boundary(boundary)

    @staticmethod
    def _rollback_selection_area_membership_history_boundary(boundary) -> None:
        return history.rollback_selection_area_membership_history_boundary(boundary)

    def _finalize_selection_area_project_mutation(
        self,
        boundary,
        *,
        element_id: str | None,
        label: str,
        membership_delta: bool = False,
    ) -> bool:
        return history.finalize_selection_area_project_mutation(
            self,
            boundary,
            element_id=element_id,
            label=label,
            membership_delta=membership_delta,
        )

    def update_project_diagnostics(
        self,
        text: str,
        *,
        status: str = "empty",
        issue_count: int = 0,
        show: bool = False,
    ) -> None:
        self.view.set_project_diagnostics_summary(status, issue_count)
        self.view.set_project_diagnostics_display(str(text or ""))
        if show:
            self.view.show_diagnostics_tab()

    @property
    def current_selection_subject(self) -> SelectionSubject:
        return self._current_selection_subject

    def _set_current_selection_subject(
        self,
        subject: SelectionSubject | None,
    ) -> None:
        self._current_selection_subject = subject or SelectionSubject.none()

    @property
    def current_selected_element_id(self) -> Optional[str]:
        if self._current_selection_subject.kind == SelectionSubjectKind.ELEMENT:
            return self._current_selection_subject.id or None
        return None

    def _canvas_selected_element_id(self) -> str | None:
        canvas = getattr(self.main_window, "canvas_controller", None)
        subject = getattr(canvas, "selection_subject", None)
        if getattr(subject, "kind", None) == SelectionSubjectKind.ELEMENT:
            return str(getattr(subject, "id", "") or "") or None
        return None

    @current_selected_element_id.setter
    def current_selected_element_id(self, value: Optional[str]) -> None:
        self._set_current_selection_subject(SelectionSubject.element(value))

    @property
    def current_selected_feature_id(self) -> Optional[str]:
        if self._current_selection_subject.kind == SelectionSubjectKind.FEATURE:
            return self._current_selection_subject.id or None
        return None

    @current_selected_feature_id.setter
    def current_selected_feature_id(self, value: Optional[str]) -> None:
        self._set_current_selection_subject(SelectionSubject.feature(value))

    @property
    def current_selected_edge_id(self) -> Optional[str]:
        if self._current_selection_subject.kind == SelectionSubjectKind.EDGE:
            return self._current_selection_subject.id or None
        return None

    @current_selected_edge_id.setter
    def current_selected_edge_id(self, value: Optional[str]) -> None:
        self._set_current_selection_subject(SelectionSubject.edge(value))

    def _connect_view_signals(self):
        return signal_wiring.connect_view_signals(self)

    # --- Handlers of signals from MainInfoPanelView ---
    def on_edge_selected_from_graph(self, edge_id: str) -> None:
        return selection.on_edge_selected_from_graph(self, edge_id)

    def on_element_selected_from_tree(
        self, element_id: Optional[str]
    ):  # element_id is now Optional[str]
        return selection.on_element_selected_from_tree(self, element_id)

    def on_tree_selection_set_requested(self, payload: object) -> None:
        return selection.on_tree_selection_set_requested(self, payload)

    def on_element_visibility_toggled_from_tree(
        self,
        element_id: str,
        visible: bool,
    ) -> None:
        return selection.on_element_visibility_toggled_from_tree(
            self, element_id, visible
        )

    def on_feature_visibility_toggled_from_graph(
        self,
        feature_id: str,
        visible: bool,
    ) -> None:
        return selection.on_feature_visibility_toggled_from_graph(
            self, feature_id, visible
        )

    def on_feature_selected_from_tree(self, feature_id: Optional[str]) -> None:
        return selection.on_feature_selected_from_tree(self, feature_id)

    def on_element_feature_clicked(self, feature_id: str) -> None:
        return selection.on_element_feature_clicked(self, feature_id)

    def on_feature_relation_selected(self, edge_id: str) -> None:
        return selection.on_feature_relation_selected(self, edge_id)

    def on_feature_relation_endpoint_selected(self, subject: object) -> None:
        return selection.on_feature_relation_endpoint_selected(self, subject)

    def on_show_all_features_from_element_requested(self) -> None:
        return selection.on_show_all_features_from_element_requested(self)

    def on_main_annotation_changed(self, new_text: str):
        return element_annotations.on_main_annotation_changed(self, new_text)

    def on_main_annotation_voice_requested(self) -> None:
        return element_annotations.on_main_annotation_voice_requested(self)

    def on_element_markup_type_changed(
        self,
        type_catalog_id: str,
        type_id: str,
    ) -> None:
        return element_annotations.on_element_markup_type_changed(
            self, type_catalog_id, type_id
        )

    def _confirm_markup_type_change(
        self,
        element: ScreenElement,
        *,
        type_catalog_id: str,
        type_id: str,
    ) -> bool:
        return element_annotations.confirm_markup_type_change(
            self, element, type_catalog_id=type_catalog_id, type_id=type_id
        )

    def _features_map(self) -> dict:
        return subject_data.features_map(self)

    def _features_for_subject_views(self) -> dict:
        return subject_data.features_for_subject_views(self)

    def _feature_statuses_for_subject_views(self, features: dict) -> dict:
        return subject_data.feature_statuses_for_subject_views(self, features)

    def _elements_map(self) -> dict:
        return subject_data.elements_map(self)

    def _edges_map(self) -> dict:
        return subject_data.edges_map(self)

    def _choose_dataset_area_relation(self, element_ids, *, force_prompt=False):
        return relations._choose_dataset_area_relation(
            self, element_ids, force_prompt=force_prompt
        )

    def _relation_service(self):
        return relations.relation_service(self)

    @staticmethod
    def _append_semantic_command_history(
        target: object,
        *,
        target_kind: str,
        action: str,
        source_text: str = "",
        reason: str = "",
        before: object | None = None,
        after: object | None = None,
        metadata: dict[str, object] | None = None,
    ) -> dict[str, object] | None:
        return semantic_commands.append_semantic_command_history(
            target,
            target_kind=target_kind,
            action=action,
            source_text=source_text,
            reason=reason,
            before=before,
            after=after,
            metadata=metadata,
        )

    @staticmethod
    def _semantic_element_state(element: ScreenElement) -> dict[str, object]:
        return semantic_commands.semantic_element_state(element)

    @staticmethod
    def _semantic_feature_state(feature: object) -> dict[str, object]:
        return semantic_commands.semantic_feature_state(feature)

    @staticmethod
    def _semantic_edge_state(edge: Edge) -> dict[str, object]:
        return semantic_commands.semantic_edge_state(edge)

    def _current_feature(self):
        return features.current_feature(self)

    def _feature_matches_map(self) -> dict:
        return features.feature_matches_map(self)

    def _matches_for_feature(self, feature_id: str | None) -> list[FeatureMatch]:
        return features.matches_for_feature(self, feature_id)

    def _relations_for_feature(self, feature_id: str | None) -> list[Edge]:
        return features.relations_for_feature(self, feature_id)

    def _issues_for_feature(self, feature_id: str | None) -> list:
        return features.issues_for_feature(self, feature_id)

    def _current_source_images(self) -> list[dict]:
        return features.current_source_images(self)

    def _current_source_image_hash(self) -> str:
        return features.current_source_image_hash(self)

    def _current_match(self) -> FeatureMatch | None:
        return features.current_match(self)

    def _feature_output_profile_payload(self) -> dict:
        return features.feature_output_profile_payload(self)

    def _feature_json_preview(self, feature) -> str:
        return features.feature_json_preview(self, feature)

    def _feature_asset_previews(self, feature) -> dict:
        return features.feature_asset_previews(self, feature)

    def _update_feature_fields(
        self,
        feature_id: str,
        *,
        refresh_tree: bool = True,
        refresh_details: bool = True,
        **changes,
    ) -> bool:
        return features.update_feature_fields(
            self,
            feature_id,
            refresh_tree=refresh_tree,
            refresh_details=refresh_details,
            **changes,
        )

    def on_feature_name_changed(self, new_text: str) -> None:
        return features.on_feature_name_changed(self, new_text)

    def on_feature_description_changed(self, new_text: str) -> None:
        return features.on_feature_description_changed(self, new_text)

    def on_feature_owner_attach_requested(self) -> None:
        return features.on_feature_owner_attach_requested(self)

    def on_feature_owner_detach_requested(self) -> None:
        return features.on_feature_owner_detach_requested(self)

    def _set_status(self, text: str) -> None:
        return features.set_status(self, text)

    def on_feature_source_attach_current_requested(self) -> None:
        return features.on_feature_source_attach_current_requested(self)

    def on_feature_source_clear_requested(self) -> None:
        return features.on_feature_source_clear_requested(self)

    def on_feature_issue_action_requested(self, issue_code: str) -> None:
        return features.on_feature_issue_action_requested(self, issue_code)

    @staticmethod
    def _asset_repair_issue_codes() -> set[str]:
        return features.asset_repair_issue_codes()

    @staticmethod
    def _source_repair_issue_codes() -> set[str]:
        return features.source_repair_issue_codes()

    def _select_next_asset_repair_issue(self) -> bool:
        return features.select_next_asset_repair_issue(self)

    def _set_feature_repair_result(self, result: object, feature_id: str) -> None:
        return features.set_feature_repair_result(self, result, feature_id)

    def _current_feature_source_payload(self) -> dict:
        return features.current_feature_source_payload(self)

    def _current_capture_context(self) -> dict:
        return features.current_capture_context(self)

    def on_feature_pattern_similarity_changed(self, value: float) -> None:
        return features.on_feature_pattern_similarity_changed(self, value)

    def on_feature_pattern_exact_changed(self, checked: bool) -> None:
        return features.on_feature_pattern_exact_changed(self, checked)

    def on_feature_pattern_resize_changed(self, value: float) -> None:
        return features.on_feature_pattern_resize_changed(self, value)

    def on_feature_grid_rows_changed(self, rows: int) -> None:
        return features.on_feature_grid_rows_changed(self, rows)

    def on_feature_grid_cols_changed(self, cols: int) -> None:
        return features.on_feature_grid_cols_changed(self, cols)

    def _update_grid_feature(
        self, *, rows: int | None = None, cols: int | None = None
    ) -> None:
        return features.update_grid_feature(self, rows=rows, cols=cols)

    def on_feature_match_selected(self, match_id: Optional[str]) -> None:
        return features.on_feature_match_selected(self, match_id)

    def on_feature_match_create_requested(self) -> None:
        return features.on_feature_match_create_requested(self)

    def on_feature_match_create_from_element_requested(self) -> None:
        return features.on_feature_match_create_from_element_requested(self)

    def on_feature_match_delete_requested(self, match_id: str) -> None:
        return features.on_feature_match_delete_requested(self, match_id)

    def on_feature_match_kind_changed(self, match_id: str, kind: str) -> None:
        return features.on_feature_match_kind_changed(self, match_id, kind)

    def on_feature_match_score_changed(self, match_id: str, score: float) -> None:
        return features.on_feature_match_score_changed(self, match_id, score)

    def on_feature_match_description_changed(self, match_id: str, text: str) -> None:
        return features.on_feature_match_description_changed(self, match_id, text)

    def _update_feature_match(self, match_id: str, **changes) -> None:
        return features.update_feature_match(self, match_id, **changes)

    def on_add_current_view_to_series(self):
        return series_capture.on_add_current_view_to_series(self)

    def _entry_resolved_path(self, entry: ImageAnnotationEntry) -> str:
        return series_capture.entry_resolved_path(self, entry)

    @staticmethod
    def _entry_artifact_refs(entry: ImageAnnotationEntry) -> set[str]:
        return series_capture.entry_artifact_refs(entry)

    def _all_elements(self) -> list[ScreenElement]:
        return series_capture.all_elements(self)

    def resolve_annotation_target(self, target_id: str | None):
        return series_annotations.resolve_annotation_target(self, target_id)

    def is_image_series_annotation_target_id(self, target_id: str | None) -> bool:
        return series_annotations.is_image_series_annotation_target_id(self, target_id)

    def update_annotation_target(self, target_id: str, new_text: str) -> bool:
        return series_annotations.update_annotation_target(self, target_id, new_text)

    def update_image_series_annotation_by_target_id(
        self,
        target_id: str,
        new_text: str,
    ) -> bool:
        return series_annotations.update_image_series_annotation_by_target_id(
            self, target_id, new_text
        )

    def _update_image_series_annotation_without_history(
        self,
        target_id: str,
        new_text: str,
    ) -> bool:
        return series_annotations.update_image_series_annotation_without_history(
            self, target_id, new_text
        )

    def _find_series_entry(
        self,
        element: ScreenElement,
        entry_ref,
    ) -> Optional[ImageAnnotationEntry]:
        return series_annotations.find_series_entry(self, element, entry_ref)

    def _build_output_tiles_for_entry(
        self,
        entry: ImageAnnotationEntry,
    ) -> list[dict]:
        return series_annotations._build_output_tiles_for_entry(self, entry)

    def _build_image_series_cards(self, element: ScreenElement) -> list[dict]:
        return series_annotations._build_image_series_cards(self, element)

    def on_edit_image_annotation(self, entry_ref):
        """Opens the image annotation editing dialog with VA support."""

        return series_annotations.on_edit_image_annotation(self, entry_ref)

    def on_edit_cv_run_note(self, entry_ref):
        return series_annotations.on_edit_cv_run_note(self, entry_ref)

    def _voice_text_input_row(
        self,
        editor: QTextEdit,
        *,
        tooltip: str,
        accessible_name: str,
        parent: QWidget,
    ) -> VoiceInputRow:
        return series_annotations.voice_text_input_row(
            self,
            editor,
            tooltip=tooltip,
            accessible_name=accessible_name,
            parent=parent,
        )

    def _entry_cv_run_human_note(self, entry: ImageAnnotationEntry) -> str:
        return series_annotations.entry_cv_run_human_note(self, entry)

    def _cv_run_human_note_by_run_id(self, run_id: str) -> str:
        return series_annotations.cv_run_human_note_by_run_id(self, run_id)

    def update_cv_run_human_note_by_run_id(self, run_id: str, text: str) -> bool:
        return series_annotations.update_cv_run_human_note_by_run_id(self, run_id, text)

    def _update_cv_run_human_note_by_run_id_without_history(
        self,
        run_id: str,
        text: str,
    ) -> bool:
        return series_annotations.update_cv_run_human_note_by_run_id_without_history(
            self, run_id, text
        )

    def _update_cv_run_human_note(
        self,
        element: ScreenElement,
        target_entry: ImageAnnotationEntry,
        text: str,
    ) -> bool:
        return series_annotations.update_cv_run_human_note(
            self, element, target_entry, text
        )

    def on_delete_image_entry(self, entry_ref):
        return series_outputs.on_delete_image_entry(self, entry_ref)

    def on_delete_image_output(self, run_id: str, output_kind: str):
        return series_outputs.on_delete_image_output(self, run_id, output_kind)

    def on_open_image_file(self, image_path: str):
        return series_outputs.on_open_image_file(self, image_path)

    def on_change_image_output_mode(self, entry_ref, mode: str):
        return series_outputs.on_change_image_output_mode(self, entry_ref, mode)

    # --- Methods for updating the views from outside (called by MainWindow or the controller itself) ---
    def update_for_new_selection(
        self, element_id: Optional[str]
    ):  # element_id is already Optional[str]
        """Called when an element is selected from outside the panel (for example, on Canvas)."""

        return selection.update_for_new_selection(self, element_id)

    def update_for_selection_subject(self, subject: object) -> None:
        return selection.update_for_selection_subject(self, subject)

    def update_for_new_edge_selection(self, edge_id: Optional[str]) -> None:
        return selection.update_for_new_edge_selection(self, edge_id)

    def on_edge_description_changed(self, new_text: str) -> None:
        return relations.on_edge_description_changed(self, new_text)

    def on_edge_type_changed(self, edge_type_value: str) -> None:
        return relations.on_edge_type_changed(self, edge_type_value)

    def on_edge_endpoint_repoint_requested(
        self,
        endpoint_role: str,
        subject_kind: str,
        subject_id: str,
    ) -> None:
        return relations.on_edge_endpoint_repoint_requested(
            self, endpoint_role, subject_kind, subject_id
        )

    def apply_element_type_from_semantic_command(
        self,
        element_id: str,
        element_type_value: str,
        *,
        type_catalog_id: str = "",
        type_id: str = "",
        source_text: str = "",
        reason: str = "",
    ) -> bool:
        return semantic_commands.apply_element_type_from_semantic_command(
            self,
            element_id,
            element_type_value,
            type_catalog_id=type_catalog_id,
            type_id=type_id,
            source_text=source_text,
            reason=reason,
        )

    def _resolve_semantic_markup_type_ref(
        self,
        element_type_value: str,
        *,
        type_catalog_id: str = "",
        type_id: str = "",
    ) -> MarkupTypeRef | None:
        return semantic_commands.resolve_semantic_markup_type_ref(
            self, element_type_value, type_catalog_id=type_catalog_id, type_id=type_id
        )

    @staticmethod
    def _apply_markup_type_ref_to_element(
        element: ScreenElement,
        markup_ref: MarkupTypeRef | None,
    ) -> None:
        return semantic_commands.apply_markup_type_ref_to_element(element, markup_ref)

    def apply_feature_kind_from_semantic_command(
        self,
        feature_id: str,
        feature_kind_value: str,
        *,
        source_text: str = "",
        reason: str = "",
    ) -> bool:
        return semantic_commands.apply_feature_kind_from_semantic_command(
            self, feature_id, feature_kind_value, source_text=source_text, reason=reason
        )

    def apply_edge_type_from_semantic_command(
        self,
        edge_id: str,
        edge_type_value: str,
        *,
        source_text: str = "",
        reason: str = "",
    ) -> bool:
        return semantic_commands.apply_edge_type_from_semantic_command(
            self, edge_id, edge_type_value, source_text=source_text, reason=reason
        )

    def apply_hierarchy_to_previous_from_semantic_command(
        self,
        child_element_id: str,
        parent_element_id: str,
        *,
        source_text: str = "",
        reason: str = "",
    ) -> bool:
        return semantic_commands.apply_hierarchy_to_previous_from_semantic_command(
            self,
            child_element_id,
            parent_element_id,
            source_text=source_text,
            reason=reason,
        )

    def update_edge_description(self, edge_id: str, new_text: str) -> None:
        return relations.update_edge_description(self, edge_id, new_text)

    def _update_edge_description_without_history(
        self,
        edge_id: str,
        new_text: str,
    ) -> None:
        return relations.update_edge_description_without_history(
            self, edge_id, new_text
        )

    def _format_edge_endpoint(self, endpoint) -> str:
        return relations.format_edge_endpoint(self, endpoint)

    def _edge_endpoint_options(self) -> list[tuple[str, str, str]]:
        return relations.edge_endpoint_options(self)

    def _require_object_unlocked(
        self,
        kind: str,
        object_id: str,
        operation: str,
    ) -> bool:
        return history.require_object_unlocked(self, kind, object_id, operation)

    def update_for_new_feature_selection(self, feature_id: Optional[str]) -> None:
        return selection.update_for_new_feature_selection(self, feature_id)

    def _refresh_feature_operation_result(self) -> None:
        return selection.refresh_feature_operation_result(self)

    def update_feature_description(self, feature_id: str, new_text: str) -> None:
        return selection.update_feature_description(self, feature_id, new_text)

    def _active_feature_selector_mode(self) -> str:
        return selection.active_feature_selector_mode(self)

    def update_feature_match_description(self, match_id: str, new_text: str) -> None:
        return selection.update_feature_match_description(self, match_id, new_text)

    def _update_view_for_selected_element(self, element_id: Optional[str]):
        """Updates the details panel (properties, image series) for the specified element."""

        return selection.update_view_for_selected_element(self, element_id)

    def on_selection_area_refresh_requested(self) -> None:
        return area_membership.on_selection_area_refresh_requested(self)

    def on_selection_area_detach_requested(self) -> None:
        return area_membership.on_selection_area_detach_requested(self)

    def on_selection_area_attach_requested(self) -> None:
        return area_membership.on_selection_area_attach_requested(self)

    def on_selection_area_attach_all_requested(self) -> None:
        return area_membership.on_selection_area_attach_all_requested(self)

    def on_selection_area_convert_to_element_requested(self) -> None:
        return area_membership.on_selection_area_convert_to_element_requested(self)

    def on_selection_area_convert_from_element_requested(self) -> None:
        return area_membership.on_selection_area_convert_from_element_requested(self)

    def on_selection_area_membership_lock_requested(self) -> None:
        return area_membership.on_selection_area_membership_lock_requested(self)

    def on_selection_area_create_around_requested(self) -> None:
        return area_basket.on_selection_area_create_around_requested(self)

    def on_selection_area_basket_add_requested(self) -> None:
        return area_basket.on_selection_area_basket_add_requested(self)

    def on_selection_area_basket_create_requested(self) -> None:
        return area_basket.on_selection_area_basket_create_requested(self)

    def semantic_selection_area_subjects(
        self,
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Read the complete subject set without pruning or changing selection."""

        return area_basket.semantic_selection_area_subjects(self)

    def create_selection_area_from_semantic_subjects(
        self,
        *,
        element_ids: tuple[str, ...] | None = None,
        feature_ids: tuple[str, ...] | None = None,
        reason: str = "",
        source_text: str = "",
        padding: int = 8,
    ) -> bool:
        return area_basket.create_selection_area_from_semantic_subjects(
            self,
            element_ids=element_ids,
            feature_ids=feature_ids,
            reason=reason,
            source_text=source_text,
            padding=padding,
        )

    def on_selection_area_basket_clear_requested(self) -> None:
        return area_basket.on_selection_area_basket_clear_requested(self)

    def on_canvas_selection_set_changed(self, payload: object) -> None:
        return selection.on_canvas_selection_set_changed(self, payload)

    def _sync_selection_set_to_tree(self) -> None:
        return selection.sync_selection_set_to_tree(self)

    def _select_created_selection_area(self, element_id: str) -> None:
        return area_basket.select_created_selection_area(self, element_id)

    def _resolve_selection_area_basket_subjects(
        self,
        *,
        prune_stale: bool = True,
    ) -> tuple[list[str], list[str], list[str]]:
        return area_basket.resolve_selection_area_basket_subjects(
            self, prune_stale=prune_stale
        )

    def _semantic_subjects_from_current_selection(self) -> tuple[list[str], list[str]]:
        return area_basket.semantic_subjects_from_current_selection(self)

    def _update_selection_area_basket_ui(self) -> None:
        return area_basket.update_selection_area_basket_ui(self)

    def _sync_selection_area_basket_to_canvas(self) -> None:
        return area_basket.sync_selection_area_basket_to_canvas(self)

    def _clear_canvas_selection_set(self, *, reason: str) -> None:
        return area_basket.clear_canvas_selection_set(self, reason=reason)

    def _selection_area_basket_current_subject_state(self) -> tuple[bool, bool]:
        return area_basket.selection_area_basket_current_subject_state(self)

    def _selection_area_service(self):
        return area_basket.selection_area_service(self)

    def _release_frame_capture_element(self, element_id: str, *, reason: str) -> bool:
        return series_capture.release_frame_capture_element(
            self, element_id, reason=reason
        )

    def _release_frame_bound_image_entry(
        self,
        element: ScreenElement,
        entry: ImageAnnotationEntry,
    ) -> bool:
        return series_capture.release_frame_bound_image_entry(self, element, entry)

    def _current_element_for_selection_area_action(self) -> ScreenElement | None:
        return area_membership.current_element_for_selection_area_action(self)

    def _selection_area_detach_candidates(
        self,
        area: ScreenElement,
    ) -> dict[str, tuple[str, str]]:
        return area_membership.selection_area_detach_candidates(self, area)

    def _selection_area_attach_candidate_labels(
        self,
        raw_candidates: list[dict],
    ) -> dict[str, tuple[str, str]]:
        return area_membership.selection_area_attach_candidate_labels(
            self, raw_candidates
        )

    def _selection_area_lock_candidate_labels(
        self,
        raw_candidates: list[dict],
    ) -> dict[str, tuple[str, str, bool]]:
        return area_membership.selection_area_lock_candidate_labels(
            self, raw_candidates
        )

    def _descendant_element_ids_for(self, element_id: str) -> list[str]:
        return area_membership.descendant_element_ids_for(self, element_id)

    def _show_selection_area_service_missing(self) -> None:
        return area_membership.show_selection_area_service_missing(self)

    def _mark_selection_area_changed(
        self,
        element_id: str | None,
        *,
        mark_project_dirty: bool = True,
    ) -> None:
        return area_membership.mark_selection_area_changed(
            self, element_id, mark_project_dirty=mark_project_dirty
        )

    def update_tree_display(self):
        return tree.update_tree_display(self)

    def refresh_dataset_areas(self):
        return tree.refresh_dataset_areas(self)

    def _hidden_element_ids_for_tree(self) -> set[str]:
        return tree.hidden_element_ids_for_tree(self)

    def _tree_module_statuses_for_tree(self) -> dict[str, dict]:
        return tree.tree_module_statuses_for_tree(self)

    def _resolve_image_series_path(self, image_path: str) -> str:
        return series_capture.resolve_image_series_path(self, image_path)

    def _initial_view_capture_source(self):
        """Resolve selection pixels according to the duplicate workspace setting."""

        return series_capture.initial_view_capture_source(self)

    def add_initial_view_for_element_if_needed(self, element_id: str):
        return series_capture.add_initial_view_for_element_if_needed(self, element_id)

    def update_element_main_annotation(self, element_id: str, new_text: str):
        return element_annotations.update_element_main_annotation(
            self, element_id, new_text
        )

    def _update_element_main_annotation_without_history(
        self,
        element_id: str,
        new_text: str,
    ):
        """Updates the main text annotation of an element and updates the UI."""

        return element_annotations.update_element_main_annotation_without_history(
            self, element_id, new_text
        )

    def clear_all_displays(self):
        """Clears all displays in the information panel (tree and details)."""

        return tree.clear_all_displays(self)

    def refresh_element_tree(self, select_element_id: Optional[str] = None):
        """Updates the element tree from the current GraphManager state."""

        return tree.refresh_element_tree(self, select_element_id)

    def _restore_persisted_element_focus(self, elements_data: dict) -> bool:
        return tree.restore_persisted_element_focus(self, elements_data)

    def _restore_persisted_subject_focus(self, elements_data: dict) -> bool:
        return tree.restore_persisted_subject_focus(self, elements_data)

    def _restore_persisted_element_subject_focus(self, elements_data: dict) -> bool:
        return tree.restore_persisted_element_subject_focus(self, elements_data)

    def _restore_persisted_feature_focus(self, feature_id: str) -> bool:
        return tree.restore_persisted_feature_focus(self, feature_id)

    def _restore_persisted_edge_focus(self, edge_id: str) -> bool:
        return tree.restore_persisted_edge_focus(self, edge_id)

    def expand_tree_item(self, element_id: str, expanded: bool) -> None:
        tree = getattr(self.view, "element_tree", None)
        item = (
            getattr(tree, "element_item_map", {}).get(str(element_id or ""))
            if tree
            else None
        )
        if item is None:
            logger.error(
                "ElementContextMenuController: cannot expand/collapse missing tree item: %s",
                element_id,
            )
            return
        stack = [item]
        while stack:
            current = stack.pop()
            current.setExpanded(bool(expanded))
            for index in range(current.childCount()):
                stack.append(current.child(index))


    @property
    def canvas(self):
        return getattr(self.main_window, "canvas_controller", None)

    def _on_canvas_membership_requested(self, element_id):
        self.on_element_selected_from_tree(element_id)
        self.on_selection_area_refresh_requested()
