from __future__ import annotations
import logging
from typing import Optional
from PySide6.QtCore import QObject, QPointF, Signal
from screen_selector.selector.ui.canvas.interaction.frames.geometry import (
    geometry_contains_point,
)
from screen_selector.selector.application.feature_lifecycle_result import (
    FeatureLifecycleResult,
)
from screen_selector.selector.domain.features import FeatureMatch, ImagePrimitiveFeature
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.ui.canvas.settings_access import (
    geometry_settings_for_controller,
)
from screen_selector.shared.enums import InteractionMode

logger = logging.getLogger(__name__)

from .context import FeatureContext
from .sampling import FeatureSampling
from .policy import FeaturePolicy
from .store import FeatureStoreCommands
from .edits import FeatureEditCommands
from .matches import FeatureMatchCommands
from .derivations import FeatureDerivations
from .creation import FeatureCreationTool
from .edits import _UNSET


class FeatureController(QObject):
    feature_created = Signal(str)
    feature_selected = Signal(object)
    feature_removed = Signal(str)
    interaction_gesture_started = Signal(str)
    interaction_gesture_finished = Signal(str)

    def __init__(
        self, *, view, features_cache, canvas_controller, main_window_logic, parent=None
    ):
        super().__init__(parent)
        self.context = FeatureContext(
            view=view,
            features_cache=features_cache,
            canvas_controller=canvas_controller,
            main_window_logic=main_window_logic,
            events=self,
            select_feature=self.select_feature,
        )
        self.policy = FeaturePolicy(self.context)
        self.sampling = FeatureSampling(self.context)
        self.store = FeatureStoreCommands(self.context, self.policy)
        self.edits = FeatureEditCommands(self.context, self.policy)
        self.matches = FeatureMatchCommands(self.context, self.policy)
        self.derivations = FeatureDerivations(self.context, self.policy, self.store)
        self.creation = FeatureCreationTool(
            self.context, self.edits, self.policy, self.store, self.sampling
        )
        self.active_vertex_index = None

    def select_feature(self, feature_id: Optional[str]) -> None:
        if feature_id and feature_id not in self.context.features_cache:
            feature_id = None
        if feature_id and (
            not self.context.canvas_controller.is_feature_visible(feature_id)
        ):
            logger.warning(
                "FeatureController: selection blocked for hidden feature %s", feature_id
            )
            feature_id = None
        if self.context.canvas_controller.selected_feature_id == feature_id:
            return
        self.context.canvas_controller.selected_feature_id = feature_id
        self.context.canvas_controller.selected_feature_match_id = None
        if feature_id:
            self.context.canvas_controller.set_selection_subject(
                SelectionSubject.feature(feature_id)
            )
        else:
            self.context.canvas_controller.set_selection_subject(
                SelectionSubject.none()
            )
        self.context.events.feature_selected.emit(feature_id)
        self.context.canvas_controller.update_view()

    def _get_resize_handle_at_point(
        self, feature: ImagePrimitiveFeature, point: QPointF
    ):
        from screen_selector.selector.ui.canvas.interaction.frames.handles import (
            resize_handle_at_point,
        )

        return resize_handle_at_point(self, feature, point)

    def get_resize_handles_rects(self, feature_id: str) -> dict | None:
        from screen_selector.selector.ui.canvas.interaction.frames.handles import (
            resize_handle_rects,
        )

        return resize_handle_rects(
            self, self.context.features_cache.get(str(feature_id or ""))
        )

    def _geometry_contains_point(self, geometry, pos: QPointF) -> bool:
        if geometry is None:
            return False
        return geometry_contains_point(
            geometry.geometry_v1,
            pos,
            stroke_width=geometry_settings_for_controller(
                self.context.canvas_controller
            ).get_path_hit_width() / self.context.view.scale_factor,
        )

    @property
    def _lasso_interaction_active(self):
        return self.creation._lasso_interaction_active

    @property
    def canvas_controller(self):
        return self.context.canvas_controller

    @property
    def creation_kind(self):
        return self.creation.creation_kind

    @property
    def features_cache(self):
        return self.context.features_cache

    @property
    def is_creating_feature(self):
        return self.creation.is_creating_feature

    @property
    def is_creating_lasso(self):
        return self.creation.is_creating_lasso

    @property
    def is_creating_polygon(self):
        return self.creation.is_creating_polygon

    @property
    def magnetic_lasso_session(self):
        return self.creation.magnetic_lasso_session

    @property
    def main_window_logic(self):
        return self.context.main_window_logic

    @property
    def region_draft(self):
        return self.creation.region_draft

    @property
    def view(self):
        return self.context.view

    @view.setter
    def view(self, value):
        self.context.view = value

    def delete_selected_feature(self) -> FeatureLifecycleResult:
        return self.store.delete_selected_feature()

    def delete_feature(self, feature_id: object) -> FeatureLifecycleResult:
        return self.store.delete_feature(feature_id)

    def remove_feature_programmatically(
        self, feature_id: object
    ) -> FeatureLifecycleResult:
        return self.store.remove_feature_programmatically(feature_id)

    def add_feature_programmatically(
        self, feature: ImagePrimitiveFeature, *, select: bool = True
    ) -> bool:
        return self.store.add_feature_programmatically(feature, select=select)

    def update_feature_programmatically(
        self, feature: ImagePrimitiveFeature, *, select: bool = True, touch: bool = True
    ) -> bool:
        return self.store.update_feature_programmatically(
            feature, select=select, touch=touch
        )

    def refresh_feature(self, feature_id: str) -> None:
        return self.edits.refresh_feature(feature_id)

    def update_feature_fields(
        self,
        feature_id: str,
        *,
        name: object = _UNSET,
        description_human: object = _UNSET,
        source: object = _UNSET,
        pattern: object = _UNSET,
        grid_rows: object = _UNSET,
        grid_cols: object = _UNSET,
        stale_reason: str = "",
    ) -> bool:
        return self.edits.update_feature_fields(
            feature_id,
            name=name,
            description_human=description_human,
            source=source,
            pattern=pattern,
            grid_rows=grid_rows,
            grid_cols=grid_cols,
            stale_reason=stale_reason,
        )

    def attach_feature_to_selected_element(self, feature_id: str) -> bool:
        return self.edits.attach_feature_to_selected_element(feature_id)

    def detach_feature_owner(self, feature_id: str) -> bool:
        return self.edits.detach_feature_owner(feature_id)

    def matches_for_feature(self, feature_id: str) -> list[FeatureMatch]:
        return self.matches.matches_for_feature(feature_id)

    def create_match_from_feature(self, feature_id: str) -> str | None:
        return self.matches.create_match_from_feature(feature_id)

    def create_match_from_selected_element(self, feature_id: str) -> str | None:
        return self.matches.create_match_from_selected_element(feature_id)

    def update_match(self, match_id: str, **changes) -> bool:
        return self.matches.update_match(match_id, **changes)

    def delete_match(self, match_id: str) -> FeatureLifecycleResult:
        return self.matches.delete_match(match_id)

    def create_static_diff_feature(
        self, base_feature_id: str, compare_feature_id: str, *, threshold: int = 16
    ) -> str | None:
        return self.derivations.create_static_diff_feature(
            base_feature_id, compare_feature_id, threshold=threshold
        )

    def duplicate_feature(self, feature_id: str) -> str | None:
        return self.derivations.duplicate_feature(feature_id)

    def convert_feature_to_pattern(self, feature_id: str) -> str | None:
        return self.derivations.convert_feature_to_pattern(feature_id)

    def create_grid_from_feature(
        self, feature_id: str, *, rows: int = 3, cols: int = 3
    ) -> str | None:
        return self.derivations.create_grid_from_feature(
            feature_id, rows=rows, cols=cols
        )

    def create_derived_region_feature(
        self, feature_id: str, *, operation: str, amount: int = 32
    ) -> str | None:
        return self.derivations.create_derived_region_feature(
            feature_id, operation=operation, amount=amount
        )

    def reset_state(self) -> None:
        return self.creation.reset_state()

    def handle_mouse_press(self, event, mode: InteractionMode) -> bool:
        return self.creation.handle_mouse_press(event, mode)

    def handle_mouse_move(self, event, mode: InteractionMode) -> bool:
        return self.creation.handle_mouse_move(event, mode)

    def handle_mouse_release(self, event, mode: InteractionMode) -> bool:
        return self.creation.handle_mouse_release(event, mode)

    def region_draft_payload(self):
        return self.creation.region_draft_payload()

    def finish_magnetic_lasso_creation(self, *, confirmed: bool = False) -> bool:
        return self.creation.finish_magnetic_lasso_creation(confirmed=confirmed)

    def cancel_magnetic_lasso_creation(self) -> bool:
        return self.creation.cancel_magnetic_lasso_creation()

    def undo_magnetic_lasso_anchor(self) -> bool:
        return self.creation.undo_magnetic_lasso_anchor()

    def widen_magnetic_lasso(self) -> bool:
        return self.creation.widen_magnetic_lasso()

    def narrow_magnetic_lasso(self) -> bool:
        return self.creation.narrow_magnetic_lasso()

    def refresh_magnetic_lasso_preview(self) -> bool:
        return self.creation.refresh_magnetic_lasso_preview()

    def finish_polygon_creation(self, force_close: bool = False) -> bool:
        return self.creation.finish_polygon_creation(force_close)

    def _get_handle_size(self):
        return self.policy._get_handle_size()
