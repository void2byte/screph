"""Main controller of the canvas selector UI.

The controller keeps the runtime state of Canvas, delegates operations to elements,
relations and features, and also owns the transient visibility filter of elements.
Hiding does not change the project domain model: `hidden_element_ids` is used
for hit-testing, drawing and forbidding new relations with hidden elements.
"""

from __future__ import annotations

from screen_selector.selector.ui.canvas.adapters import visibility as object_visibility

import logging
import os
from pathlib import Path
from typing import Callable, Dict, Iterable, Optional

from PySide6.QtCore import QObject, QPointF, Qt, Signal, Slot
from PySide6.QtGui import QPixmap

from project_core.paths import ProjectPathService
from screen_selector.selector.application.annotation_requirement_policy import (
    annotation_requirement_for_action,
)
from screen_selector.selector.application.annotation_targets import (
    encode_annotation_target_ref,
)
from screen_selector.selector.application.creation_tools import CreationIntent, creation_spec
from screen_selector.selector.application.bulk_mutation_planner import (
    BulkMutationPlan,
    BulkMutationPlanner,
)
from screen_selector.selector.application.canvas.projection.hub import (
    CanvasProjectionHub,
)
from screen_selector.selector.application.canvas.projection.render_metrics import (
    CanvasRenderMetrics,
)
from screen_selector.selector.application.feature_operation_history import (
    FEATURE_OPERATION_HISTORY_LIMIT,
    compact_feature_operation_history,
)
from screen_selector.selector.application.geometry_edit_session import (
    GeometryEditSessionManager,
)
from screen_selector.selector.application.markup_group_service import MarkupGroupService
from screen_selector.selector.application.object_marquee import (
    ObjectMarqueeContextToken,
    ObjectMarqueePreview,
    ObjectMarqueeSession,
    SelectionBounds,
    SelectionCandidate,
)
from screen_selector.selector.application.relation_service import RelationService
from screen_selector.selector.application.selection_area_service import (
    SelectionAreaService,
)
from screen_selector.selector.application.selection_state import SelectorSelectionState
from screen_selector.selector.application.undo.canvas_project_participants import (
    install_canvas_project_participant_registry,
)
from screen_selector.selector.domain.features import FeatureMatch, ImagePrimitiveFeature
from screen_selector.selector.domain.canvas_object_display import (
    CanvasObjectDisplayMode,
)
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.markup_groups import MarkupGroup
from screen_selector.selector.domain.models import Edge, EdgeType, ScreenElement
from screen_selector.selector.domain.selection_subject import (
    SelectionSubject,
    SelectionSubjectKind,
)
from screen_selector.selector.persistence.data_manager import DataManager
from screen_selector.shared.enums import InteractionMode
from screen_selector.shared.selection_context import SelectionContextToken
from utils.app_paths import get_runtime_file

from screen_selector.selector.ui.canvas.interaction import (
    cursor as canvas_cursor,
    events as canvas_events,
)
from screen_selector.selector.ui.canvas.adapters import project_io as canvas_project_io
from screen_selector.selector.ui.canvas.rendering import (
    projection_builder as canvas_rendering,
)
from screen_selector.selector.ui.canvas.actions import (
    bulk_actions,
    creation_mode,
    geometry_edit,
    image_context,
    markup_groups,
    marquee,
    navigation,
    object_mutations,
    object_display,
    object_state,
    relations,
    selection,
)
from screen_selector.selector.ui.canvas.relations.controller import EdgeController
from screen_selector.selector.ui.canvas.rendering.edge_layout import EdgeLayoutEngine
from screen_selector.selector.ui.canvas.elements.controller import ElementController
from screen_selector.selector.ui.canvas.features.controller import FeatureController
from screen_selector.selector.ui.canvas.interaction.magnetic_lasso import (
    MagneticLassoOptions,
)
from screen_selector.selector.ui.canvas.interaction.auto_pan import (
    SelectionAutoPanController,
)
from screen_selector.selector.ui.canvas.interaction.navigation import (
    SelectionNavigationAnimator,
)

from .interaction.binding import CanvasInputBinding, CanvasInputCallbacks

logger = logging.getLogger(__name__)


class CanvasController(QObject):
    area_membership_requested = Signal(str)
    tree_expansion_requested = Signal(str, bool)

    element_selected_on_canvas = Signal(
        object
    )  # New signal (object may be str or None)
    mode_changed = Signal(str)  # Signal about a mode change
    elements_changed_signal = (
        Signal()
    )  # Signal about element changes (for example, after loading)
    # Special signal: a request to launch the voice annotation widget for a new target.
    voice_annotation_requested_on_canvas = Signal(str)
    element_creation_started = Signal(str)
    element_creation_finished = Signal(str)
    project_data_loaded = (
        Signal()
    )  # For MainWindow, so it knows when to update the UI after loading
    feature_selected_on_canvas = Signal(object)
    selection_subject_changed = Signal(object)
    selection_set_changed = Signal(object)
    features_changed_signal = Signal()
    edges_changed_signal = Signal()
    markup_groups_changed_signal = Signal()
    element_visibility_changed = Signal(object)
    canvas_object_state_changed = Signal(object)
    source_image_changed = Signal(object)
    object_display_mode_changed = Signal(str)
    dataset_object_display_mode_changed = Signal(str)
    selected_images_changed = Signal()
    element_geometry_edit_pending = Signal(object)
    element_geometry_committed = Signal(object)
    document_tool_handler_changed = Signal(object)
    document_gesture_started = Signal(object)

    def __init__(
        self,
        view,
        graph_manager,
        selection_manager,
        elements_cache,
        main_window_logic,
        auto_save_base_dir: Optional[str] = None,
        default_projects_dir: Optional[str] = None,
        parent=None,
    ):
        super().__init__(parent)
        # Persistence always addresses the primary pane; pointer input follows
        # the active pane through one explicit binding.
        self.primary_view = view
        self.input_binding = CanvasInputBinding(
            primary_view=view,
            callbacks=CanvasInputCallbacks(
                press=self.handle_mouse_press,
                move=self.handle_mouse_move,
                release=self.handle_mouse_release,
                wheel=self.handle_mouse_wheel,
                double_click=self.handle_mouse_double_click,
                key=self.handle_frame_key_event,
                focus_lost=self._cancel_translation_on_focus_loss,
                leave=self.clear_pointer_hover,
            ),
            activate_children=self._bind_child_interaction_views,
            finalize_authoring=self._cancel_authoring_interaction,
            session=lambda: self.interaction_session,
            tool_changed=self.document_tool_handler_changed.emit,
            gesture_started=self.document_gesture_started.emit,
        )
        self.graph_manager = graph_manager
        self.selection_manager = selection_manager
        self.elements_cache: Dict[str, ScreenElement] = elements_cache
        self.features_cache: Dict[str, ImagePrimitiveFeature] = {}
        self.feature_matches_cache: Dict[str, FeatureMatch] = {}
        self.markup_groups_cache: Dict[str, MarkupGroup] = {}
        self.main_window_logic = main_window_logic
        self.auto_save_base_dir = (
            auto_save_base_dir  # Saved for possible use
        )
        self.default_projects_dir = os.fspath(
            Path(default_projects_dir).expanduser().resolve(strict=False)
            if default_projects_dir
            else ProjectPathService(get_runtime_file()).managed_projects_root
        )

        self.current_project_file_path: Optional[str] = None
        self.current_project_name: Optional[str] = None

        self.base_pixmap: QPixmap | None = None
        self.image_source: CanvasImageSource | None = None
        self.image_context = CanvasImageContext.empty()
        self._object_display_mode = CanvasObjectDisplayMode.CURRENT_IMAGE
        self._dataset_object_display_mode = CanvasObjectDisplayMode.CURRENT_IMAGE
        self.current_mouse_pos = QPointF()
        self._magnetic_lasso_options = MagneticLassoOptions()
        # ID of the element under the cursor, for hover highlighting
        self.hover_element_id: Optional[str] = None
        self.selected_feature_id: Optional[str] = None
        self.selected_feature_match_id: Optional[str] = None
        self.selected_edge_id: Optional[str] = None
        self.hover_feature_id: Optional[str] = None
        self._selection_state = SelectorSelectionState()
        self._selection_translation = None
        self._selection_drag = None
        self._universal_creation_spec = creation_spec(CreationIntent.ELEMENT)
        self._universal_creation_mode = None
        self._universal_create_over = False
        self._universal_resize_hover = None
        self._universal_resize_target = None
        from .interaction.gesture_policy import CanvasInteractionPolicy

        self.interaction_policy = CanvasInteractionPolicy(self)
        self._subject_pick_cycle = None
        self.select_region_outlines = False
        from screen_selector.selector.ui.authoring.frames.context import (
            FrameActionState,
        )

        self.frame_action_state = FrameActionState()
        self.move_selection_contents = False
        self.last_authoring_block_reason = ""
        self._bulk_mutation_planner = BulkMutationPlanner()
        self._object_marquee_session: ObjectMarqueeSession | None = None
        self._object_marquee_view = None
        self._source_revision = 0
        self._context_revision = 0
        self._mode_revision = 0
        self._magnetic_lasso_options_revision = 0
        self.interaction_session = None
        self._render_revision = 0
        self._project_generation = 0
        self._selected_image_generation = -1
        self.project_data_loaded.connect(self.selected_images_changed.emit)
        self._selected_image_ranges_by_source: dict[str, tuple[tuple[int, int], ...]] = {}
        self._geometry_edit_manager = GeometryEditSessionManager()
        self._geometry_project_history_before = None
        self._finalizing_geometry_edit = False
        self.hidden_element_ids: set[str] = set()
        self.hidden_feature_ids: set[str] = set()
        self.hidden_edge_ids: set[str] = set()
        self.last_roi_element_id: Optional[str] = None
        self.locked_canvas_objects: set[tuple[SelectionSubjectKind, str]] = set()
        self.tree_modules_registry: list[dict] = []
        self.feature_operation_history: list[dict] = []
        install_canvas_project_participant_registry(self)
        from screen_selector.selector.application.camera_calibration_project_service import (
            install_camera_calibration_project_service,
        )
        install_camera_calibration_project_service(self)
        self.selection_navigation = SelectionNavigationAnimator(parent=self)
        self.selection_auto_pan = SelectionAutoPanController(self, parent=self)
        self.render_metrics = CanvasRenderMetrics()
        self.projection_hub = CanvasProjectionHub(
            parent=self,
            render_metrics=self.render_metrics,
        )
        self.projection_hub.register_pane(
            "primary",
            self.view,
            read_only=False,
        )
        self.projection_hub.publish_source(
            None,
            self.image_context,
            source_revision=self._source_revision,
            context_revision=self._context_revision,
        )

        # DataManager initialization
        self.data_manager = DataManager(
            canvas_controller=self, auto_save_base_dir=auto_save_base_dir
        )
        self.edge_layout_engine = EdgeLayoutEngine()

        # Initialization of the sub-controllers
        self.element_controller = ElementController(
            view=self.view,
            graph_manager=self.graph_manager,
            selection_manager=self.selection_manager,
            elements_cache=self.elements_cache,
            main_window_logic=self.main_window_logic,
            canvas_controller=self,
            parent=self,
        )
        self.edge_controller = EdgeController(
            view=self.view,
            graph_manager=self.graph_manager,
            selection_manager=self.selection_manager,
            elements_cache=self.elements_cache,
            main_window_logic=self.main_window_logic,
            canvas_controller=self,
            parent=self,
        )
        self.feature_controller = FeatureController(
            view=self.view,
            features_cache=self.features_cache,
            canvas_controller=self,
            main_window_logic=self.main_window_logic,
            parent=self,
        )
        self.selection_area_service = SelectionAreaService(
            graph_manager=self.graph_manager,
            elements_map=self.elements_cache,
            features_map=self.features_cache,
            markup_catalog_owner=self.main_window_logic,
            feature_profile_owner=self.main_window_logic,
            mutation_guard=self.require_objects_unlocked,
        )
        from screen_selector.selector.ui.canvas.adapters.frame_document import (
            CanvasFrameDocument,
        )

        self.frame_document = CanvasFrameDocument(self)
        self.feature_controller.feature_selected.connect(
            self.feature_selected_on_canvas.emit
        )

        # Connect the signals from ElementController to the CanvasController signal
        # Keep only the reaction to an explicit element selection, to avoid duplicate on_element_selected calls.
        logger.debug(
            "CanvasController: element_created is no longer relayed to element_selected_on_canvas (fewer duplicate selections)."
        )

        if hasattr(self.element_controller, "element_selected") and hasattr(
            self.element_controller.element_selected, "connect"
        ):
            self.element_controller.element_selected.connect(
                self._on_element_selected_from_controller
            )
            logger.debug(
                "CanvasController: Connected element_controller.element_selected to self.element_selected_on_canvas.emit"
            )
        else:
            logger.warning(
                "CanvasController: ElementController.element_selected signal not found or not connectable."
            )

        # Forward the special voice annotation signal upwards.
        if hasattr(self.element_controller, "voice_annotation_requested") and hasattr(
            self.element_controller.voice_annotation_requested, "connect"
        ):
            self.element_controller.voice_annotation_requested.connect(
                self.voice_annotation_requested_on_canvas.emit
            )
            logger.debug(
                "CanvasController: Connected element_controller.voice_annotation_requested to self.voice_annotation_requested_on_canvas.emit"
            )
        else:
            logger.warning(
                "CanvasController: ElementController.voice_annotation_requested signal not found or not connectable."
            )

        self.element_controller.creation_started.connect(
            self.element_creation_started.emit
        )
        self.element_controller.creation_finished.connect(
            self.element_creation_finished.emit
        )

        # Single-pane compatibility path.  CanvasInteractionRouter explicitly
        # disables it once a workspace is available, so an event is never
        # delivered both directly and through the router.
        self.input_binding.connect()

        self.mode = InteractionMode.SELECT
        from screen_selector.selector.ui.canvas.adapters.frame_status import (
            CanvasFrameStatus,
        )

        self.frame_status = CanvasFrameStatus(self)
        self.frame_status.changed.connect(self.update_view)
        from screen_selector.selector.ui.canvas.adapters.mutation_scope import (
            CanvasMutationScope,
        )

        self.mutation_scope = CanvasMutationScope(self)
        from screen_selector.selector.ui.authoring.menu.presenter import (
            SubjectMenuPresenter,
        )
        from .adapters.authoring_menu import CanvasAuthoringMenuContext

        self.subject_menu = SubjectMenuPresenter(CanvasAuthoringMenuContext(self))

    @property
    def view(self):
        return self.input_binding.view

    @property
    def interaction_context(self):
        return self.input_binding.context

    # --- Properties for DataManager ---
    @property
    def canvas_view(
        self,
    ):  # DataManager accesses self.canvas_controller.canvas_view
        return self.primary_view

    def set_external_interaction_routing(self, enabled: bool) -> None:
        self.input_binding.set_external_routing(enabled)

    def activate_interaction_view(self, context: object) -> bool:
        return self.input_binding.activate(context)

    def _bind_child_interaction_views(self, view):
        for child in (
            self.element_controller,
            self.edge_controller,
            self.feature_controller,
        ):
            child.view = view

    def finalize_interaction_for_view_switch(
        self, *, trigger="active_canvas_pane_changed"
    ) -> bool:
        return self.input_binding.finalize(trigger)

    def _cancel_authoring_interaction(self, trigger: str) -> bool:
        try:
            self.interaction_policy.reset()
            from screen_selector.selector.ui.canvas.interaction.frames.translation import (
                cancel_selection_translation,
            )

            cancel_selection_translation(self)
            from screen_selector.selector.ui.canvas.interaction.frames.universal import (
                cancel_gesture,
            )

            cancel_gesture(self)
            self.clear_pointer_hover()
            self.finalize_pending_geometry_edit(trigger=trigger)
            self.cancel_object_marquee(reason=trigger)
            self.selection_auto_pan.stop()
            for child_name in (
                "element_controller",
                "edge_controller",
                "feature_controller",
            ):
                resetter = getattr(getattr(self, child_name, None), "reset_state", None)
                if callable(resetter):
                    resetter()
            self._universal_creation_mode = None
            self._universal_create_over = False
            self.update_view()
        except Exception:
            logger.exception("CanvasController: failed to finalize pane interaction")
            return False
        return True

    def clear_pointer_hover(self) -> None:
        from screen_selector.selector.ui.canvas.interaction.frames.hover import (
            set_hover_subject,
        )

        self.view.cursor_action_hint.dismiss()
        # Hover may already be empty (pointer over a selected frame's
        # surroundings), so the hover change below would not refresh it.
        self.view.frame_action_hint.hide()
        self._subject_pick_cycle = None
        self._hover_pick_pin = None
        self._universal_resize_hover = None
        set_hover_subject(self, None)

    def _cancel_translation_on_focus_loss(self) -> None:
        self.interaction_policy.reset()
        from screen_selector.selector.ui.canvas.interaction.frames.translation import (
            cancel_selection_translation,
        )
        from screen_selector.selector.ui.canvas.interaction.frames.universal import (
            cancel_gesture,
        )

        cancel_gesture(self)
        if cancel_selection_translation(self, publish=False):
            self.view.update()
        if self.mode == InteractionMode.UNIVERSAL or self._universal_creation_mode is not None:
            self.cancel_region_draft()
            self._universal_creation_mode = None
            self._universal_create_over = False
        self.clear_pointer_hover()

    @property
    def elements_map(self) -> Dict[str, ScreenElement]:
        return self.elements_cache

    @property
    def document_tool_handler(self):
        return self.input_binding.tool

    def set_document_tool_handler(self, handler: object | None) -> None:
        self.input_binding.set_tool(handler)

    def begin_document_gesture(self, recipient: object | None) -> None:
        self.input_binding.begin_gesture(recipient)

    def end_document_gesture(self) -> None:
        self.input_binding.end_gesture()

    @property
    def markup_groups_map(self) -> Dict[str, MarkupGroup]:
        return self.markup_groups_cache

    def hidden_element_ids_for_tree(self) -> set[str]:
        return object_state.hidden_element_ids_for_tree(self)

    def tree_modules_for_project(self) -> list[dict]:
        return object_state.tree_modules_for_project(self)

    def set_tree_modules_for_project(self, entries: object) -> None:
        return object_state.set_tree_modules_for_project(self, entries)

    def project_canvas_object_state(self) -> dict[str, object]:
        return object_state.project_canvas_object_state(self)

    def restore_project_canvas_object_state(self, payload: object) -> None:
        return object_state.restore_project_canvas_object_state(self, payload)

    def remember_roi_element(self, element_id: str) -> bool:
        return object_state.remember_roi_element(self, element_id)

    def project_canvas_layer_state(self) -> dict[str, object]:
        return object_state.project_canvas_layer_state(self)

    def restore_project_canvas_layer_state(self, payload: object) -> None:
        return object_state.restore_project_canvas_layer_state(self, payload)

    def _prune_hidden_element_ids(self) -> None:
        return object_state.prune_hidden_element_ids(self)

    def is_element_visible(self, element_id: str | None) -> bool:
        return object_visibility.is_element_visible(self, element_id)

    def visible_elements_map(self) -> Dict[str, ScreenElement]:
        return object_visibility.visible_elements_map(self)

    def visible_frame_maps(
        self, *, prune: bool = True, candidate_filter=None,
    ) -> object_visibility.VisibleFrameMaps:
        return object_visibility.visible_frame_maps(
            self, prune=prune, candidate_filter=candidate_filter,
        )

    def _selector_object_matches_current_source(
        self, item: object, *, related: frozenset[tuple[str, str]] | None = None
    ) -> bool:
        return object_display.matches_current_source(self, item, related=related)

    def _selector_pass_matcher(self, related: frozenset[tuple[str, str]] | None):
        return object_display.pass_source_matcher(self, related)

    @property
    def object_display_mode(self) -> CanvasObjectDisplayMode:
        return self._object_display_mode

    def set_object_display_mode(self, mode: CanvasObjectDisplayMode | str) -> bool:
        return object_display.set_object_display_mode(self, mode)

    @property
    def dataset_object_display_mode(self) -> CanvasObjectDisplayMode:
        return self._dataset_object_display_mode

    def set_dataset_object_display_mode(
        self, mode: CanvasObjectDisplayMode | str
    ) -> bool:
        return object_display.set_object_display_mode(self, mode, dataset=True)

    @property
    def selected_image_ranges_by_source(self) -> dict[str, tuple[tuple[int, int], ...]]:
        if self._selected_image_generation != self._project_generation:
            return {}
        return self._selected_image_ranges_by_source

    def set_selected_image_ranges(self, ranges) -> bool:
        return object_display.set_selected_image_ranges(self, ranges)

    def visible_edges_list(self) -> list[Edge]:
        return object_visibility.visible_edges_list(self)

    def set_element_visibility(
        self,
        element_ids: list[str] | tuple[str, ...] | set[str],
        visible: bool,
    ) -> bool:
        return object_state.set_element_visibility(self, element_ids, visible)

    def set_element_branch_visibility(self, root_ids, visible: bool) -> bool:
        return object_state.set_element_branch_visibility(self, root_ids, visible)

    def _set_element_visibility_without_history(
        self,
        element_ids: list[str] | tuple[str, ...] | set[str],
        visible: bool,
    ) -> bool:
        return object_state.set_element_visibility_without_history(
            self, element_ids, visible
        )

    @property
    def features_map(self) -> Dict[str, ImagePrimitiveFeature]:
        return self.features_cache

    def _prune_canvas_object_state(self) -> None:
        return object_state.prune_canvas_object_state(self)

    def is_feature_visible(self, feature_id: str | None) -> bool:
        return object_visibility.is_feature_visible(self, feature_id)

    def visible_features_map(self) -> Dict[str, ImagePrimitiveFeature]:
        return object_visibility.visible_features_map(self)

    def visible_feature_matches_map(self) -> Dict[str, FeatureMatch]:
        return object_visibility.visible_feature_matches_map(self)

    def is_edge_visible(self, edge_id: str | None) -> bool:
        return object_state.is_edge_visible(self, edge_id)

    def set_feature_visibility(
        self,
        feature_ids: list[str] | tuple[str, ...] | set[str],
        visible: bool,
    ) -> bool:
        return object_state.set_feature_visibility(self, feature_ids, visible)

    def set_edge_visibility(
        self,
        edge_ids: list[str] | tuple[str, ...] | set[str],
        visible: bool,
    ) -> bool:
        return object_state.set_edge_visibility(self, edge_ids, visible)

    def _set_canvas_object_visibility(
        self,
        kind: SelectionSubjectKind,
        object_ids: list[str] | tuple[str, ...] | set[str],
        visible: bool,
    ) -> bool:
        return object_state.set_canvas_object_visibility(
            self, kind, object_ids, visible
        )

    def is_object_locked(
        self,
        kind: SelectionSubjectKind | str,
        object_id: str | None,
    ) -> bool:
        return object_state.is_object_locked(self, kind, object_id)

    def require_objects_unlocked(
        self,
        object_refs: list[tuple[SelectionSubjectKind | str, str]],
        *,
        operation: str,
    ) -> bool:
        return object_state.require_objects_unlocked(
            self, object_refs, operation=operation
        )

    def require_element_delete_unlocked(self, element_id: str) -> bool:
        return object_state.require_element_delete_unlocked(self, element_id)

    def require_feature_delete_unlocked(self, feature_id: str) -> bool:
        return object_state.require_feature_delete_unlocked(self, feature_id)

    def require_group_member_delete_allowed(
        self,
        target_kind: SelectionSubjectKind | str,
        target_ref: str,
    ) -> bool:
        return object_state.require_group_member_delete_allowed(
            self, target_kind, target_ref
        )

    def set_object_locked(
        self,
        kind: SelectionSubjectKind | str,
        object_id: str,
        locked: bool,
    ) -> bool:
        return object_state.set_object_locked(self, kind, object_id, locked)

    def set_objects_locked(
        self,
        kind: SelectionSubjectKind | str,
        object_ids: list[str] | tuple[str, ...] | set[str],
        locked: bool,
    ) -> bool:
        return object_state.set_objects_locked(self, kind, object_ids, locked)

    def _set_objects_locked_without_history(
        self,
        kind: SelectionSubjectKind | str,
        object_ids: list[str] | tuple[str, ...] | set[str],
        locked: bool,
    ) -> bool:
        return object_state.set_objects_locked_without_history(
            self, kind, object_ids, locked
        )

    def _mark_canvas_object_state_changed(self) -> None:
        return object_state.mark_canvas_object_state_changed(self)

    def mark_canvas_layer_state_changed(self, _payload: object) -> None:
        return object_state.mark_canvas_layer_state_changed(self, _payload)

    @property
    def feature_matches_map(self) -> Dict[str, FeatureMatch]:
        return self.feature_matches_cache

    @property
    def selection_subject(self) -> SelectionSubject:
        return self._selection_state.active

    @property
    def selection_set(self) -> tuple[SelectionSubject, ...]:
        return self._selection_state.selection_set

    @property
    def selection_set_anchor(self) -> SelectionSubject:
        return self._selection_state.anchor

    def set_selection_subject(self, subject: SelectionSubject | None) -> None:
        normalized = subject or SelectionSubject.none()
        if normalized == self._selection_state.active:
            return
        pending = self._geometry_edit_manager.session
        if (
            pending is not None
            and normalized.id != pending.primary_element_id
            and not self._finalizing_geometry_edit
        ):
            self.finalize_pending_geometry_edit(trigger="selection_changed")
        self._selection_state.set_active(normalized)
        if normalized.kind != SelectionSubjectKind.FEATURE:
            self.selected_feature_id = None
        elif not normalized.id:
            self.selected_feature_id = None
        self.selected_edge_id = (
            normalized.id if normalized.kind == SelectionSubjectKind.EDGE else None
        )
        self.selection_subject_changed.emit(normalized)

    def _restore_selection_subject_state(
        self,
        subject: SelectionSubject | None,
    ) -> None:
        """Restore active selection without starting another UI transition."""

        normalized = subject or SelectionSubject.none()
        self._selection_state.set_active(normalized)

    @property
    def edges_map(self) -> Dict[str, Edge]:
        # Option 1: GraphManager has a dedicated method
        if self.graph_manager and hasattr(
            self.graph_manager, "get_all_edge_objects_map"
        ):  # This method doesn't exist based on current view of GraphManager
            return self.graph_manager.get_all_edge_objects_map()
        # Option 2: GraphManager has a direct attribute 'edge_objects' which is a Dict[str, Edge]
        elif self.graph_manager and hasattr(self.graph_manager, "edge_objects"):
            # Ensure it's the correct type (dictionary of Edge objects)
            potential_edges = self.graph_manager.edge_objects
            if isinstance(potential_edges, dict):
                # The type hint in GraphManager for edge_objects is Dict[str, Edge],
                # so we assume the values are Edge instances.
                return potential_edges
            # else:
            #    logger.warning(f"CanvasController: graph_manager.edge_objects is not a dict.")

        logger.warning(
            "CanvasController: Could not retrieve edges_map from graph_manager. Checked for 'get_all_edge_objects_map' and 'edge_objects'."
        )
        return {}

    # --- Methods for DataManager integration ---
    def require_project_load_admission(self, filepath: str) -> None:
        from .adapters.project_load_state import require_project_load_admission
        require_project_load_admission(self, filepath)

    def capture_project_load_checkpoint(self):
        from .adapters.project_load_state import capture_project_load_checkpoint
        return capture_project_load_checkpoint(self)

    def apply_prepared_project_load(self, prepared) -> None:
        from .adapters.project_load_state import apply_prepared_project_load
        apply_prepared_project_load(self, prepared)

    def restore_project_load_checkpoint(self, checkpoint) -> None:
        from .adapters.project_load_state import restore_project_load_checkpoint
        restore_project_load_checkpoint(self, checkpoint)

    def verify_prepared_project_load(self, prepared) -> None:
        from .adapters.project_load_state import verify_prepared_project_load
        verify_prepared_project_load(self, prepared)

    def accept_project_load(self, prepared) -> None:
        from .adapters.project_load_state import accept_project_load
        accept_project_load(self, prepared)

    def publish_project_load(self, prepared) -> tuple[dict, ...]:
        from .adapters.project_load_state import publish_project_load
        return publish_project_load(self, prepared)

    def quarantine_project_load(self, reason: str) -> None:
        from .adapters.project_load_state import quarantine_project_load
        quarantine_project_load(self, reason)

    def clear_all_data(self):
        from screen_selector.selector.ui.canvas.interaction.frames.translation import (
            cancel_selection_translation,
        )

        cancel_selection_translation(self)
        logger.info("CanvasController: Clearing all data.")
        graph_clear = getattr(self.graph_manager, "clear_all_data", None)
        if not callable(graph_clear):
            logger.error(
                "CanvasController: GraphManager.clear_all_data is required "
                "for full canvas reset."
            )
            raise RuntimeError("graph_manager_clear_all_data_api_missing")

        self.cancel_object_marquee(reason="clear_all_data")
        self._geometry_edit_manager.clear()
        self._project_generation += 1
        self.selected_images_changed.emit()
        self.frame_action_state.isolated = frozenset()
        self.frame_action_state.clipboard = None
        self.elements_cache.clear()
        self.tree_modules_registry = []
        self.feature_operation_history = []
        self.features_cache.clear()
        self.feature_matches_cache.clear()
        self.markup_groups_cache.clear()
        self.selected_feature_id = None
        self.selected_feature_match_id = None
        self.selected_edge_id = None
        self.hover_feature_id = None
        self.hidden_element_ids.clear()
        self.hidden_feature_ids.clear()
        self.hidden_edge_ids.clear()
        self.last_roi_element_id = None
        self.locked_canvas_objects.clear()
        self.clear_selection_set(reason="clear_all_data")
        self.set_selection_subject(SelectionSubject.none())

        # A full GraphManager cleanup is mandatory: it resets elements,
        # relations and the shared numeric counter of subject IDs.
        graph_clear()

        self.element_controller.reset_state()
        self.edge_controller.reset_state()
        self.feature_controller.reset_state()

        self.set_base_image(None)
        self.elements_changed_signal.emit()
        self.features_changed_signal.emit()
        self.markup_groups_changed_signal.emit()
        self.update_view()

    def selection_set_payload(self) -> dict[str, list[str]]:
        return marquee.selection_set_payload(self)

    @property
    def object_marquee_active(self) -> bool:
        return self._object_marquee_session is not None

    def begin_object_marquee(self, point: QPointF, modifiers: object) -> bool:
        return marquee.begin_object_marquee(self, point, modifiers)

    def update_object_marquee(self, point: QPointF) -> bool:
        return marquee.update_object_marquee(self, point)

    def finish_object_marquee(self, point: QPointF) -> bool:
        return marquee.finish_object_marquee(self, point)

    def cancel_object_marquee(self, *, reason: str = "") -> bool:
        return marquee.cancel_object_marquee(self, reason=reason)

    def handle_object_marquee_key_event(self, event) -> bool:
        return marquee.handle_object_marquee_key_event(self, event)

    def select_all_objects(self) -> bool:
        return marquee.select_all_objects(self)

    def has_selectable_objects(self) -> bool:
        return bool(self._object_marquee_candidates())

    def _object_marquee_candidates(self) -> tuple[SelectionCandidate, ...]:
        return marquee.object_marquee_candidates(self)

    def _object_marquee_context_token(self) -> ObjectMarqueeContextToken:
        return marquee.object_marquee_context_token(self)

    def _object_marquee_session_is_current(
        self,
        session: ObjectMarqueeSession,
    ) -> bool:
        return marquee.object_marquee_session_is_current(self, session)

    def _reject_stale_object_marquee(self) -> bool:
        return marquee.reject_stale_object_marquee(self)

    def _object_marquee_layer_selectable(self, layer_id: str) -> bool:
        return marquee.object_marquee_layer_selectable(self, layer_id)

    @staticmethod
    def _feature_selection_bounds(
        feature: ImagePrimitiveFeature,
    ) -> SelectionBounds | None:
        return marquee.feature_selection_bounds(feature)

    def _publish_object_marquee_preview(
        self,
        preview: ObjectMarqueePreview,
    ) -> None:
        return marquee.publish_object_marquee_preview(self, preview)

    def _clear_object_marquee_session(self) -> None:
        return marquee.clear_object_marquee_session(self)

    def _report_object_marquee_status(
        self,
        preview: ObjectMarqueePreview,
        *,
        finished: bool = False,
    ) -> None:
        return marquee.report_object_marquee_status(self, preview, finished=finished)

    def selection_set_action_state(self) -> dict[str, int]:
        return bulk_actions.selection_set_action_state(self)

    def delete_selection_set(self) -> bool:
        """Delete a mixed SelectionSet as one rollback-safe project mutation."""

        return bulk_actions.delete_selection_set(self)

    def delete_subjects(self, subjects: tuple[SelectionSubject, ...]) -> bool:
        """Delete explicit subjects without replacing the user's SelectionSet."""

        return bulk_actions.delete_subjects(self, subjects)

    def _delete_subject_plan(self, plan: BulkMutationPlan) -> bool:
        return bulk_actions.delete_subject_plan(self, plan)

    def selection_set_parent_candidates(self) -> tuple[tuple[str, str], ...]:
        return bulk_actions.selection_set_parent_candidates(self)

    def set_selection_set_parent(self, parent_id: str) -> bool:
        return bulk_actions.set_selection_set_parent(self, parent_id)

    def create_structural_area_from_selection_set(
        self,
        *,
        padding: int = 8,
    ) -> ScreenElement | None:
        return bulk_actions.create_structural_area_from_selection_set(
            self, padding=padding
        )

    def create_structural_area_from_subjects(
        self,
        subjects: tuple[SelectionSubject, ...],
        *,
        padding: int = 8,
    ) -> ScreenElement | None:
        return bulk_actions.create_structural_area_from_subjects(
            self, subjects, padding=padding
        )

    def set_selection_set_visibility(self, visible: bool) -> bool:
        return bulk_actions.set_selection_set_visibility(self, visible)

    def set_selection_set_locked(self, locked: bool) -> bool:
        return bulk_actions.set_selection_set_locked(self, locked)

    def _selection_set_bulk_plan(self) -> BulkMutationPlan:
        return bulk_actions.selection_set_bulk_plan(self)

    def _selection_set_delete_plan(self) -> BulkMutationPlan:
        return bulk_actions.selection_set_delete_plan(self)

    def subject_delete_plan(
        self, subjects: tuple[SelectionSubject, ...]
    ) -> BulkMutationPlan:
        """Validate the complete explicit set, including locks and group ownership."""

        return bulk_actions.subject_delete_plan(self, subjects)

    def _selection_set_parent_plan(self, parent_id: str) -> BulkMutationPlan:
        return bulk_actions.selection_set_parent_plan(self, parent_id)

    def _element_is_ancestor(self, ancestor_id: str, element_id: str) -> bool:
        return bulk_actions.element_is_ancestor(self, ancestor_id, element_id)

    @staticmethod
    def _bulk_plan_can_apply(plan: BulkMutationPlan, *, operation: str) -> bool:
        return bulk_actions.bulk_plan_can_apply(plan, operation=operation)

    def set_selection_set(
        self,
        *,
        subjects: object = None,
        element_ids: list[str] | tuple[str, ...] | None = None,
        feature_ids: list[str] | tuple[str, ...] | None = None,
        anchor: SelectionSubject | None = None,
        reason: str = "",
    ) -> bool:
        return selection.set_selection_set(
            self,
            subjects=subjects,
            element_ids=element_ids,
            feature_ids=feature_ids,
            anchor=anchor,
            reason=reason,
        )

    def clear_selection_set(self, *, reason: str = "") -> bool:
        return selection.clear_selection_set(self, reason=reason)

    def toggle_selection_set_subject(
        self,
        *,
        subject_kind: str,
        subject_id: str,
        reason: str = "",
    ) -> bool:
        return selection.toggle_selection_set_subject(
            self, subject_kind=subject_kind, subject_id=subject_id, reason=reason
        )

    def add_selection_set_subject(
        self,
        *,
        subject_kind: str,
        subject_id: str,
        reason: str = "",
    ) -> bool:
        return selection.add_selection_set_subject(
            self, subject_kind=subject_kind, subject_id=subject_id, reason=reason
        )

    def _selection_set_subject(
        self,
        subject_kind: object,
        subject_id: object,
    ) -> SelectionSubject | None:
        return selection.selection_set_subject(self, subject_kind, subject_id)

    def _emit_selection_set_changed(self) -> None:
        return selection.emit_selection_set_changed(self)

    def _prune_selection_set(
        self,
        *,
        reason: str,
        exclude_hidden: bool = False,
    ) -> bool:
        return selection.prune_selection_set(
            self, reason=reason, exclude_hidden=exclude_hidden
        )

    @staticmethod
    def _clean_selection_set_ids(
        raw_ids,
        source_map: dict,
        subject_kind: str,
    ) -> list[str]:
        return selection.clean_selection_set_ids(raw_ids, source_map, subject_kind)

    def _on_element_selected_from_controller(self, element_id_obj) -> None:
        if element_id_obj is not None:
            self.selected_feature_id = None
            self.hover_feature_id = None
            self.feature_selected_on_canvas.emit(None)
            self.set_selection_subject(SelectionSubject.element(str(element_id_obj)))
        else:
            self.set_selection_subject(SelectionSubject.none())
        self.element_selected_on_canvas.emit(element_id_obj)

    def refresh_elements_from_graph_manager(self):
        """Updates elements_cache and the UI from the current GraphManager state."""
        logger.debug("CanvasController: Updating elements_cache from GraphManager.")
        if not self.graph_manager:
            logger.error(
                "CanvasController: GraphManager is not initialized. Cannot update elements."
            )
            return

        if hasattr(self.graph_manager, "elements") and self.elements_cache is getattr(
            self.graph_manager, "elements", None
        ):
            logger.info(
                f"CanvasController: elements_cache already refers to GraphManager.elements, contains {len(self.elements_cache)} elements."
            )
            self.elements_changed_signal.emit()
            self.update_view()
            return

        all_gm_elements = []
        if hasattr(self.graph_manager, "get_all_elements_flat"):
            all_gm_elements = self.graph_manager.get_all_elements_flat()
        elif hasattr(self.graph_manager, "elements"):
            all_gm_elements = list(self.graph_manager.elements.values())
        else:
            logger.warning(
                "CanvasController: Failed to get elements from GraphManager."
            )

        self.elements_cache.clear()
        for element in all_gm_elements:
            if element and element.id:
                self.elements_cache[element.id] = element
            else:
                logger.warning(
                    f"CanvasController: Element skipped during update from GraphManager (missing or has no ID): {element}"
                )

        logger.info(
            f"CanvasController: elements_cache updated, contains {len(self.elements_cache)} elements."
        )
        self.elements_changed_signal.emit()
        self.update_view()

    def _project_mutation_gateway(self):
        """Return the project-history gateway when this is a user mutation.

        Loaders, history restores and explicit bulk operations set one of the
        suspension flags and continue through the legacy implementation.  This
        keeps the canonical mutation methods usable before MainWindow has
        finished wiring the project history service."""

        return object_mutations.project_mutation_gateway(self)

    def _run_project_mutation(self, operation, *, label: str):
        return object_mutations.run_project_mutation(self, operation, label=label)

    def create_element(self, element: ScreenElement, *, skip_signal: bool = False):
        """Create an element through the canonical canvas mutation boundary.

        CV and other producers must not call ``GraphManager.add_element`` and
        then try to attach the result to the canvas: the project-history
        snapshot would start *after* the graph mutation.  This entry point
        owns both graph registration and cache registration, so the complete
        creation is one reversible project operation."""

        return object_mutations.create_element(self, element, skip_signal=skip_signal)

    def add_element(self, element: ScreenElement, skip_signal: bool = False) -> None:
        return object_mutations.add_element(self, element, skip_signal)

    def _add_element_without_history(
        self,
        element: ScreenElement,
        skip_signal: bool = False,
    ) -> None:
        return object_mutations.add_element_without_history(self, element, skip_signal)

    def remove_element(self, element_id: str) -> None:
        return object_mutations.remove_element(self, element_id)

    def _remove_element_without_history(self, element_id: str) -> None:
        return object_mutations.remove_element_without_history(self, element_id)

    def update_element(
        self, element: ScreenElement, *, skip_signal: bool = False
    ) -> None:
        return object_mutations.update_element(self, element, skip_signal=skip_signal)

    def _update_element_without_history(
        self,
        element: ScreenElement,
        *,
        skip_signal: bool = False,
    ) -> None:
        return object_mutations.update_element_without_history(
            self, element, skip_signal=skip_signal
        )

    def add_feature(
        self, feature: ImagePrimitiveFeature, *, select: bool = True
    ) -> None:
        return object_mutations.add_feature(self, feature, select=select)

    def _add_feature_without_history(
        self,
        feature: ImagePrimitiveFeature,
        *,
        select: bool = True,
    ) -> None:
        return object_mutations.add_feature_without_history(
            self, feature, select=select
        )

    def update_feature(
        self,
        feature: ImagePrimitiveFeature,
        *,
        select: bool = True,
        touch: bool = True,
    ) -> None:
        return object_mutations.update_feature(
            self, feature, select=select, touch=touch
        )

    def _update_feature_without_history(
        self,
        feature: ImagePrimitiveFeature,
        *,
        select: bool = True,
        touch: bool = True,
    ) -> None:
        return object_mutations.update_feature_without_history(
            self, feature, select=select, touch=touch
        )

    def remove_feature(self, feature_id: str) -> None:
        return object_mutations.remove_feature(self, feature_id)

    def _remove_feature_without_history(self, feature_id: str) -> None:
        return object_mutations.remove_feature_without_history(self, feature_id)

    def canonical_markup_apply_transaction(self, *, label=None):
        if label is None:
            label = self.tr("Добавить результаты в разметку")
        return self.mutation_scope.transaction(label=label)

    def mark_canonical_markup_dirty(self) -> None:
        self.mutation_scope.mark_dirty()

    def _markup_group_service(self) -> MarkupGroupService:
        return markup_groups.markup_group_service(self)

    def add_group(self, group: MarkupGroup) -> None:
        return markup_groups.add_group(self, group)

    def _add_group_without_history(self, group: MarkupGroup) -> None:
        return markup_groups.add_group_without_history(self, group)

    def update_group(self, group: MarkupGroup) -> None:
        return markup_groups.update_group(self, group)

    def _update_group_without_history(self, group: MarkupGroup) -> None:
        return markup_groups.update_group_without_history(self, group)

    def remove_group(self, group_id: str) -> MarkupGroup:
        return markup_groups.remove_group(self, group_id)

    def _clean_selection_set_subjects(
        self,
        raw_subjects: object,
    ) -> list[SelectionSubject]:
        return markup_groups.clean_selection_set_subjects(self, raw_subjects)

    def _remove_group_without_history(self, group_id: str) -> MarkupGroup:
        return markup_groups.remove_group_without_history(self, group_id)

    def _prepare_markup_group_change(
        self,
    ) -> tuple[Callable[[], None], Callable[[], None]]:
        return markup_groups.prepare_markup_group_change(self)

    def _refresh_after_markup_group_rollback(self) -> None:
        return markup_groups.refresh_after_markup_group_rollback(self)

    def _relation_service(self) -> RelationService | None:
        return relations.relation_service(self)

    def add_edge_object(self, edge: Edge, skip_signal: bool = False):
        return relations.add_edge_object(self, edge, skip_signal)

    def _add_edge_object_without_history(
        self,
        edge: Edge,
        skip_signal: bool = False,
    ):
        return relations.add_edge_object_without_history(self, edge, skip_signal)

    # --- Public API for Save/Load ---
    def save_project(
        self, filepath: Optional[str] = None, project_name: Optional[str] = None
    ) -> bool:
        return canvas_project_io.save_project(
            self,
            self.default_projects_dir,
            filepath=filepath,
            project_name=project_name,
        )

    def load_project(self, filepath: Optional[str] = None) -> bool:
        return canvas_project_io.load_project(
            self,
            self.default_projects_dir,
            filepath=filepath,
        )

    def get_mode(self) -> InteractionMode:
        """Returns the current interaction mode."""
        return self.mode

    def set_relation_type(self, edge_type: EdgeType | str) -> None:
        """Set the canonical type used by the next relation gesture."""

        self.edge_controller.set_relation_type(edge_type)

    def relation_type(self) -> EdgeType:
        return self.edge_controller.relation_type

    def set_magnetic_lasso_options(
        self,
        width: int,
        contrast: int,
        frequency: int,
    ) -> None:
        return creation_mode.set_magnetic_lasso_options(
            self, width, contrast, frequency
        )
        # Tool options are frozen into a RegionDraft at gesture start.  Updating
        # settings here intentionally affects only the next magnetic gesture.

    def magnetic_lasso_options(self) -> MagneticLassoOptions:
        return creation_mode.magnetic_lasso_options(self)

    @property
    def magnetic_lasso_options_revision(self) -> int:
        return int(self._magnetic_lasso_options_revision)

    def magnetic_lasso_active(self) -> bool:
        return creation_mode.magnetic_lasso_active(self)

    def region_draft_state(self) -> dict[str, object]:
        """Return the pane-local Apply/Cancel contract for the active draft."""

        return creation_mode.region_draft_state(self)

    def apply_region_draft(self) -> bool:
        """Apply an explicitly confirmable region through its owning controller."""

        return creation_mode.apply_region_draft(self)

    def cancel_region_draft(self) -> bool:
        """Cancel the active pane-owned draft without mutating project state."""

        return creation_mode.cancel_region_draft(self)

    def handle_region_draft_command(self, command: str) -> bool:
        """Keep editing commands with the active draft until it is finished."""

        return creation_mode.handle_region_draft_command(self, command)

    def handle_region_draft_key_event(self, event) -> bool:
        return creation_mode.handle_region_draft_key_event(self, event)

    def handle_magnetic_lasso_command(self, command: str) -> bool:
        return creation_mode.handle_magnetic_lasso_command(self, command)

    def handle_magnetic_lasso_key_event(self, event) -> bool:
        return creation_mode.handle_magnetic_lasso_key_event(self, event)

    def _active_magnetic_lasso_controller(self):
        return creation_mode.active_magnetic_lasso_controller(self)

    def program_mode_transition_blocker(self) -> str | None:
        return creation_mode.program_mode_transition_blocker(self)

    def set_mode(self, new_mode_str: str):
        return creation_mode.set_mode(self, new_mode_str)

    def has_source_image(self) -> bool:
        return bool(self.base_pixmap is not None and not self.base_pixmap.isNull())

    def set_base_image(self, pixmap: QPixmap | None):
        return image_context.set_base_image(self, pixmap)

    def set_image_source(self, source: CanvasImageSource) -> None:
        """Publish an explicit source/context on the existing Canvas instance.

        Capture callers may keep using ``set_base_image``. Learning and other
        managed sources use this method so an old Capture context cannot leak
        into the newly selected image."""

        return image_context.set_image_source(self, source)

    def _publish_current_image_source(self) -> None:
        return image_context.publish_current_image_source(self)

    def _drop_incompatible_selection_for_source(self) -> bool:
        return object_display.drop_incompatible_selection(self)

    @property
    def source_revision(self) -> int:
        return int(self._source_revision)

    @property
    def mode_revision(self) -> int:
        return int(self._mode_revision)

    def geometry_source_revision_token(self) -> str:
        return image_context.geometry_source_revision_token(self)

    @property
    def context_revision(self) -> int:
        return int(self._context_revision)

    def build_selection_context_token(
        self,
        element_id: str | None = None,
    ) -> SelectionContextToken:
        return image_context.build_selection_context_token(self, element_id)

    def begin_geometry_edit(
        self,
        element_id: str,
        *,
        related_element_ids: Iterable[str] = (),
    ) -> bool:
        return geometry_edit.begin_geometry_edit(
            self, element_id, related_element_ids=related_element_ids
        )

    def mark_geometry_edit_draft(self, element_id: str) -> None:
        return geometry_edit.mark_geometry_edit_draft(self, element_id)

    def finalize_pending_geometry_edit(
        self,
        *,
        trigger: str,
        decision: object | None = None,
    ) -> bool:
        return geometry_edit.finalize_pending_geometry_edit(
            self, trigger=trigger, decision=decision
        )

    def _resolve_geometry_edit_decision(self, pending):
        return geometry_edit.resolve_geometry_edit_decision(self, pending)

    def _current_geometry_context_impacts(self, element_id: str) -> dict[str, bool]:
        return geometry_edit.current_geometry_context_impacts(self, element_id)

    def _current_geometry_context_impacts_for_elements(
        self,
        element_ids: Iterable[str],
    ) -> dict[str, bool]:
        return geometry_edit.current_geometry_context_impacts_for_elements(
            self, element_ids
        )

    def _mark_selection_area_membership_stale_for_geometry_commit(
        self,
        element_id: str,
        *,
        reason: str,
    ) -> None:
        return geometry_edit.mark_selection_area_membership_stale_for_geometry_commit(
            self, element_id, reason=reason
        )

    def choose_dataset_area_relation(
        self, element_ids: Iterable[str], *, force_prompt=False
    ):
        return relations.prompt_choose_dataset_area_relation(
            self, element_ids, force_prompt=force_prompt
        )

    def create_subject_relation(
        self,
        source: SelectionSubject,
        target: SelectionSubject,
        *,
        edge_type: EdgeType = EdgeType.ASSOCIATION,
    ) -> Edge | None:
        return relations.create_subject_relation(
            self, source, target, edge_type=edge_type
        )

    def _create_subject_relation_without_history(
        self,
        source: SelectionSubject,
        target: SelectionSubject,
        *,
        edge_type: EdgeType = EdgeType.ASSOCIATION,
        edge_id: str | None = None,
        properties: dict | None = None,
    ) -> Edge | None:
        return relations.create_subject_relation_without_history(
            self,
            source,
            target,
            edge_type=edge_type,
            edge_id=edge_id,
            properties=properties,
        )

    def set_image_context_from_capture_context(
        self, capture_context: dict | None
    ) -> None:
        return image_context.set_image_context_from_capture_context(
            self, capture_context
        )

    def _sync_image_context_from_base_pixmap(self) -> None:
        return image_context.sync_image_context_from_base_pixmap(self)

    def _refresh_image_source_from_base_pixmap(self) -> None:
        return image_context.refresh_image_source_from_base_pixmap(self)

    def handle_frame_key_event(self, event):
        if self.data_manager.project_load_blocked:
            event.accept()
            return
        if self.interaction_policy.handle_key(event):
            return
        from PySide6.QtCore import QEvent

        if event.type() == QEvent.Type.ShortcutOverride:
            panel = getattr(self.main_window_logic, "tools_panel", None)
            if panel is not None and self.view.hasFocus():
                from ..tools.panel_components.shortcuts import matching_command
                if matching_command(panel, event):
                    event.accept()
            return
        if event.type() != QEvent.Type.KeyPress:
            return
        from .interaction.quick_tools import handle_key as handle_quick_tool_key

        if handle_quick_tool_key(self, event):
            return
        if self.handle_object_marquee_key_event(
            event
        ) or self.handle_region_draft_key_event(event):
            self.interaction_policy.settle()
            return
        if self._universal_create_over and event.key() == Qt.Key.Key_Escape:
            self._universal_create_over = False
            event.accept()
            self.update_view()
            return
        from screen_selector.selector.ui.authoring.frames.keyboard import handle_key

        handle_key(self, event)

    def can_switch_tool(self) -> bool:
        from .interaction.quick_tools import can_switch_tool

        return can_switch_tool(self)

    def set_universal_creation_spec(self, spec) -> None:
        from .interaction.universal_creation import set_spec

        set_spec(self, spec)

    def set_universal_create_over(self, armed: bool) -> None:
        from .interaction.universal_creation import set_create_over

        set_create_over(self, armed)

    @property
    def click_create(self) -> bool:
        """Whether a click with the universal tool starts a shape (experimental)."""
        return self.interaction_policy.click_create

    def set_click_create(self, enabled: bool) -> bool:
        return self.interaction_policy.set_click_create(enabled)

    def handle_mouse_press(self, event):
        if self.data_manager.project_load_blocked:
            event.accept()
            return
        from screen_selector.selector.ui.canvas.interaction.frames.picking import (
            pointer_hit_scope,
        )

        self.view.cursor_action_hint.pointer_active = True
        with pointer_hit_scope(self):
            self.interaction_policy.mouse_press(event)
            self.view.cursor_action_hint.refresh(self)

    def handle_mouse_move(self, event):
        if self.data_manager.project_load_blocked:
            event.accept()
            return
        from screen_selector.selector.ui.canvas.interaction.frames.picking import (
            pointer_hit_scope,
        )

        entering = not self.view.cursor_action_hint.pointer_active
        self.view.cursor_action_hint.pointer_active = True
        with pointer_hit_scope(self):
            self.interaction_policy.mouse_move(event)
            if entering:
                # The frame hint was hidden when the pointer left this pane.
                self.view.frame_action_hint.refresh(self)
            self.view.cursor_action_hint.refresh(self)

    def handle_mouse_release(self, event):
        if self.data_manager.project_load_blocked:
            event.accept()
            return
        from screen_selector.selector.ui.canvas.interaction.frames.picking import (
            pointer_hit_scope,
        )

        with pointer_hit_scope(self):
            self.interaction_policy.mouse_release(event)
            self.view.cursor_action_hint.refresh(self)

    def _get_edge_hit_width_canvas(self) -> float:
        return canvas_rendering.get_edge_hit_width_canvas(self)

    def _edge_focus_enabled(self) -> bool:
        return canvas_rendering.edge_focus_enabled(self)

    def _edge_focus_id(self, selected_id: str | None) -> str | None:
        return canvas_rendering.edge_focus_id(self, selected_id)

    def update_view(self):
        canvas_rendering.update_view(self)
        self.view.frame_action_hint.refresh(self)
        self.view.frame_relation_handle.refresh(self)
        self.view.cursor_action_hint.refresh(self)

    def update_view_for_selection(self, element_id_obj: Optional[str]):
        """Refresh canvas after selection from an external panel and show locator."""

        return navigation.update_view_for_selection(self, element_id_obj)

    @Slot(object)  # Accepts str (element_id) or None
    def select_element_on_canvas(self, element_id_obj: Optional[str]):
        """Slot for handling element selection requests coming from outside Canvas,
        for example from the InfoPanel tree view."""

        return navigation.select_element_on_canvas(self, element_id_obj)

    def _navigate_selection_locator_into_view(self, element_id: str) -> bool:
        return navigation.navigate_selection_locator_into_view(self, element_id)

    def _start_selection_locator_pulse(self, element_id: str) -> None:
        return navigation.start_selection_locator_pulse(self, element_id)

    def _clear_selection_locator(self) -> None:
        return navigation.clear_selection_locator(self)

    def select_feature_on_canvas(self, feature_id_obj: Optional[str]):
        return navigation.select_feature_on_canvas(self, feature_id_obj)

    def delete_selected_feature(self):
        if self.feature_controller:
            return self.feature_controller.delete_selected_feature()
        return False

    def delete_feature(self, feature_id: str):
        if self.feature_controller:
            return self.feature_controller.delete_feature(feature_id)
        logger.error(
            "CanvasController: feature deletion API is unavailable feature=%s",
            feature_id,
        )
        return False

    def record_feature_operation_result(self, result: object) -> None:
        serializer = getattr(result, "as_dict", None)
        if not callable(serializer):
            logger.error(
                "CanvasController: invalid feature lifecycle result: %r",
                result,
            )
            return
        payload = serializer()
        if not isinstance(payload, dict):
            logger.error(
                "CanvasController: feature lifecycle serializer returned %r",
                payload,
            )
            return
        self.feature_operation_history.append(dict(payload))
        self.feature_operation_history = compact_feature_operation_history(
            self.feature_operation_history,
            limit=FEATURE_OPERATION_HISTORY_LIMIT,
        )

    def feature_operation_history_for_project(self) -> list[dict]:
        return compact_feature_operation_history(
            self.feature_operation_history,
            limit=FEATURE_OPERATION_HISTORY_LIMIT,
        )

    def set_feature_operation_history_for_project(self, entries: object) -> None:
        if not isinstance(entries, list):
            logger.error("CanvasController: feature operation history must be a list.")
            self.feature_operation_history = []
            return
        self.feature_operation_history = compact_feature_operation_history(
            entries,
            limit=FEATURE_OPERATION_HISTORY_LIMIT,
        )

    def handle_mouse_double_click(self, event):
        if self.data_manager.project_load_blocked:
            event.accept()
            return
        self.interaction_policy.mouse_double_click(event)

    def _update_cursor_shape(self, mouse_pos: QPointF):
        canvas_cursor.update_cursor_shape(self, mouse_pos)

    def get_current_elements(self) -> dict:
        return self.elements_cache

    def request_repaint(self):
        self.update_view()

    def request_voice_annotation_for_action(
        self,
        *,
        target_id: str | None,
        target_kind: str,
        action: str,
        has_existing_annotation: bool = False,
        creates_codegen_context: bool = True,
        metadata: dict | None = None,
    ) -> bool:
        requirement = annotation_requirement_for_action(
            target_id=target_id,
            target_kind=target_kind,
            action=action,
            has_existing_annotation=has_existing_annotation,
            creates_codegen_context=creates_codegen_context,
            metadata=metadata,
        )
        if not requirement.required:
            logger.debug(
                "CanvasController: Voice annotation skipped for %s %s (%s)",
                requirement.target_kind,
                requirement.target_id,
                requirement.reason,
            )
            return False
        self.voice_annotation_requested_on_canvas.emit(
            encode_annotation_target_ref(
                requirement.target_kind,
                requirement.target_id,
            )
        )
        logger.debug(
            "CanvasController: Voice annotation requested for %s %s via %s (%s)",
            requirement.target_kind,
            requirement.target_id,
            requirement.action,
            requirement.reason,
        )
        return True

    def clear_all_elements_and_edges(self):
        """Clears all elements and edges from GraphManager and updates the view."""
        if self.graph_manager:
            self.graph_manager.clear_all_data()
        self.update_view()
        logger.info("All elements and edges cleared.")

    def trigger_auto_save(self):
        """Initiates autosave."""
        self.data_manager.trigger_auto_save()

    def handle_mouse_wheel(self, event):
        """Handles wheel scrolling for zooming anchored under the cursor."""
        canvas_events.handle_mouse_wheel(self, event)
