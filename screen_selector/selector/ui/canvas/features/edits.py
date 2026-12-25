from __future__ import annotations
import copy
import logging
from PySide6.QtCore import QPointF, QT_TRANSLATE_NOOP
from screen_selector.selector.application.annotation_requirement_policy import (
    ACTION_FEATURE_TARGET_CHANGED,
    TARGET_KIND_FEATURE,
)
from screen_selector.selector.application.mode_feature_profiles import (
    manual_feature_owner_enabled_for_owner,
)
from screen_selector.selector.domain.feature_geometry import target_offset
from ..geometry_qt_adapter import point_from_qpoint
from screen_selector.selector.domain.feature_sampling import summarize_grid
from screen_selector.selector.domain.features import FeatureKind
from screen_selector.selector.domain.selection_subject import SelectionSubjectKind

logger = logging.getLogger(__name__)

_UNSET = object()


class FeatureEditCommands:
    def __init__(self, context, policy):
        self.context = context
        self.policy = policy

    def refresh_feature(self, feature_id: str) -> None:
        feature = self.context.features_cache.get(feature_id)
        if not feature:
            return
        if not self.policy._feature_mutation_allowed(feature, "refresh_feature"):
            return
        feature.touch()
        self.context._notify_changed()
        self.context.canvas_controller.update_view()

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
        gateway = getattr(
            self.context.canvas_controller, "_project_mutation_gateway", lambda: None
        )()
        if gateway is not None and str(feature_id or "") in self.context.features_cache:
            return bool(
                gateway.run_feature_mutation(
                    str(feature_id),
                    lambda: self._update_feature_fields_without_history(
                        feature_id,
                        name=name,
                        description_human=description_human,
                        source=source,
                        pattern=pattern,
                        grid_rows=grid_rows,
                        grid_cols=grid_cols,
                        stale_reason=stale_reason,
                    ),
                    label=QT_TRANSLATE_NOOP("HistoryEntry", "Изменить параметры признака"),
                )
            )
        return self._update_feature_fields_without_history(
            feature_id,
            name=name,
            description_human=description_human,
            source=source,
            pattern=pattern,
            grid_rows=grid_rows,
            grid_cols=grid_cols,
            stale_reason=stale_reason,
        )

    def _update_feature_fields_without_history(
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
        feature = self.context.features_cache.get(str(feature_id or ""))
        if feature is None:
            logger.error(
                "FeatureController: update requested for missing feature %s.",
                feature_id,
            )
            return False
        if not self.policy._feature_mutation_allowed(feature, "update_feature_fields"):
            return False
        if not self.context.canvas_controller.require_objects_unlocked(
            [("feature", feature.id)], operation="update_feature_fields"
        ):
            logger.warning(
                "FeatureController: field update blocked for locked feature %s.",
                feature.id,
            )
            return False
        changes: dict[str, object] = {}
        if name is not _UNSET:
            changes["name"] = str(name or "").strip()
        if description_human is not _UNSET:
            changes["description_human"] = str(description_human or "").strip()
        if source is not _UNSET:
            if not isinstance(source, dict):
                logger.error("FeatureController: feature source update must be a dict.")
                return False
            changes["source"] = copy.deepcopy(source)
        if pattern is not _UNSET:
            if feature.kind != FeatureKind.PATTERN or not isinstance(pattern, dict):
                logger.error(
                    "FeatureController: pattern update requires a pattern feature and dict payload."
                )
                return False
            changes["pattern"] = copy.deepcopy(pattern)
        if grid_rows is not _UNSET or grid_cols is not _UNSET:
            if feature.kind != FeatureKind.REGION_GRID or feature.geometry is None:
                logger.error(
                    "FeatureController: grid update requires a region_grid feature with geometry."
                )
                return False
            current = dict(feature.grid or {})
            rows = int(
                grid_rows if grid_rows is not _UNSET else current.get("rows", 3) or 3
            )
            cols = int(
                grid_cols if grid_cols is not _UNSET else current.get("cols", 3) or 3
            )
            if rows <= 0 or cols <= 0:
                logger.error(
                    "FeatureController: grid dimensions must be positive rows=%s cols=%s.",
                    rows,
                    cols,
                )
                return False
            changes["grid"] = summarize_grid(
                self.context._canonical_pixmap(), feature.geometry, rows=rows, cols=cols
            )
        changed = False
        for field_name, value in changes.items():
            if getattr(feature, field_name) != value:
                setattr(feature, field_name, value)
                changed = True
        if not changed:
            return True
        if stale_reason and hasattr(feature, "mark_assets_stale"):
            feature.mark_assets_stale(str(stale_reason))
        feature.touch()
        self.context.events.feature_selected.emit(feature.id)
        self.context._notify_changed()
        self.context.canvas_controller.update_view()
        return True

    def attach_feature_to_selected_element(self, feature_id: str) -> bool:
        gateway = getattr(
            self.context.canvas_controller, "_project_mutation_gateway", lambda: None
        )()
        if gateway is not None and str(feature_id or "") in self.context.features_cache:
            return bool(
                gateway.run_feature_mutation(
                    str(feature_id),
                    lambda: self._attach_feature_to_selected_element_without_history(
                        feature_id
                    ),
                    label=QT_TRANSLATE_NOOP("HistoryEntry", "Привязать признак к элементу"),
                )
            )
        return self._attach_feature_to_selected_element_without_history(feature_id)

    def _attach_feature_to_selected_element_without_history(
        self, feature_id: str
    ) -> bool:
        feature = self.context.features_cache.get(str(feature_id or ""))
        subject = self.context.canvas_controller.selection_subject
        selected_element_id = str(
            subject.id if subject.kind == SelectionSubjectKind.ELEMENT else ""
        )
        if not feature or not selected_element_id:
            return False
        if not self.policy._feature_mutation_allowed(feature, "attach_feature_owner"):
            return False
        if not manual_feature_owner_enabled_for_owner(
            self.context.main_window_logic,
            context="FeatureController.attach_feature_to_selected_element",
        ):
            logger.error("Feature owner assignment is disabled in the active app mode.")
            return False
        if not self.context.canvas_controller.require_objects_unlocked(
            [("feature", feature.id)], operation="attach_feature_to_element"
        ):
            return False
        feature.owner_element_id = selected_element_id
        feature.properties = dict(getattr(feature, "properties", {}) or {})
        feature.properties["owner_assignment"] = "manual"
        feature.touch()
        self.context.events.feature_selected.emit(feature.id)
        self.context._notify_changed()
        self.context.canvas_controller.update_view()
        return True

    def detach_feature_owner(self, feature_id: str) -> bool:
        gateway = getattr(
            self.context.canvas_controller, "_project_mutation_gateway", lambda: None
        )()
        if gateway is not None and str(feature_id or "") in self.context.features_cache:
            return bool(
                gateway.run_feature_mutation(
                    str(feature_id),
                    lambda: self._detach_feature_owner_without_history(feature_id),
                    label=QT_TRANSLATE_NOOP("HistoryEntry", "Отвязать владельца признака"),
                )
            )
        return self._detach_feature_owner_without_history(feature_id)

    def _detach_feature_owner_without_history(self, feature_id: str) -> bool:
        feature = self.context.features_cache.get(str(feature_id or ""))
        if not feature:
            return False
        if not str(getattr(feature, "owner_element_id", "") or ""):
            return False
        if not self.policy._feature_mutation_allowed(feature, "detach_feature_owner"):
            return False
        if not manual_feature_owner_enabled_for_owner(
            self.context.main_window_logic,
            context="FeatureController.detach_feature_owner",
        ):
            logger.error("Feature owner detaching is disabled in the active app mode.")
            return False
        if not self.context.canvas_controller.require_objects_unlocked(
            [("feature", feature.id)], operation="detach_feature_owner"
        ):
            return False
        feature.owner_element_id = ""
        feature.properties = dict(getattr(feature, "properties", {}) or {})
        feature.properties["owner_assignment"] = "detached"
        feature.touch()
        self.context.events.feature_selected.emit(feature.id)
        self.context._notify_changed()
        self.context.canvas_controller.update_view()
        return True

    def _set_target_for_selected(self, pos: QPointF) -> None:
        gateway = getattr(
            self.context.canvas_controller, "_project_mutation_gateway", lambda: None
        )()
        selected_id = str(self.context.canvas_controller.selected_feature_id or "")
        if gateway is not None and selected_id in self.context.features_cache:
            gateway.run_feature_mutation(
                selected_id,
                lambda: self._set_target_for_selected_without_history(pos),
                label=QT_TRANSLATE_NOOP("HistoryEntry", "Изменить целевую точку признака"),
            )
            return
        self._set_target_for_selected_without_history(pos)

    def _set_target_for_selected_without_history(self, pos: QPointF) -> None:
        selected_id = self.context.canvas_controller.selected_feature_id
        feature = self.context.features_cache.get(selected_id or "")
        if not feature or feature.geometry is None:
            return
        if not self.policy._feature_mutation_allowed(feature, "set_feature_target"):
            return
        if not self.context.canvas_controller.require_objects_unlocked(
            [("feature", feature.id)], operation="set_feature_target"
        ):
            return
        point = point_from_qpoint(pos)
        feature.target_point = point
        feature.target_offset = target_offset(feature.geometry, point)
        if hasattr(feature, "mark_assets_stale"):
            feature.mark_assets_stale("target_changed")
        feature.touch()
        self.context.events.feature_selected.emit(feature.id)
        self.context._notify_changed()
        self.context.canvas_controller.update_view()
        if not str(getattr(feature, "description_human", "") or "").strip():
            self.context._request_voice_annotation(
                feature.id,
                target_kind=TARGET_KIND_FEATURE,
                action=ACTION_FEATURE_TARGET_CHANGED,
                has_existing_annotation=bool(
                    str(getattr(feature, "description_human", "") or "").strip()
                ),
            )
