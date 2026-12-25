from __future__ import annotations
import logging
from screen_selector.selector.application.annotation_requirement_policy import (
    ACTION_FEATURE_MATCH_CREATED,
    TARGET_KIND_FEATURE_MATCH,
)
from screen_selector.selector.application.feature_lifecycle_result import (
    FeatureLifecycleResult,
)
from screen_selector.selector.domain.features import (
    FeatureKind,
    FeatureMatch,
    FeaturePoint,
    ImagePrimitiveFeature,
)
from screen_selector.selector.domain.selection_subject import SelectionSubjectKind
from screph_process.messages import QT_TRANSLATE_NOOP

logger = logging.getLogger(__name__)

_UNSET = object()


class FeatureMatchCommands:
    def __init__(self, context, policy):
        self.context = context
        self.policy = policy

    def matches_for_feature(self, feature_id: str) -> list[FeatureMatch]:
        feature_matches = getattr(
            self.context.canvas_controller, "feature_matches_map", {}
        )
        resolved_feature_id = str(feature_id or "").strip()
        matches: list[FeatureMatch] = []
        if not isinstance(feature_matches, dict):
            return matches
        for match in feature_matches.values():
            if (
                isinstance(match, FeatureMatch)
                and str(match.feature_id or "").strip() == resolved_feature_id
            ):
                matches.append(match)
        return sorted(matches, key=lambda item: str(item.created_at or item.id))

    def create_match_from_feature(self, feature_id: str) -> str | None:
        feature = self.context.features_cache.get(str(feature_id or ""))
        if feature is None:
            return None
        if not self.policy._feature_mutation_allowed(
            feature, "create_match_from_feature"
        ):
            return None
        if not self.policy._feature_kind_allowed(
            feature.kind, "create_match_from_feature"
        ):
            return None
        bbox = self._match_bbox_from_feature(feature)
        if not bbox:
            return None
        target_point = self._match_target_from_feature(feature, bbox)
        kind = (
            "pattern_match" if feature.kind == FeatureKind.PATTERN else "manual_match"
        )
        match = FeatureMatch(
            feature_id=feature.id,
            kind=kind,
            bbox=bbox,
            target_point=target_point,
            source="feature_geometry",
        )
        return self._add_match(match)

    def create_match_from_selected_element(self, feature_id: str) -> str | None:
        feature = self.context.features_cache.get(str(feature_id or ""))
        subject = self.context.canvas_controller.selection_subject
        selected_element_id = str(
            subject.id if subject.kind == SelectionSubjectKind.ELEMENT else ""
        )
        elements_map = getattr(self.context.canvas_controller, "elements_map", {})
        element = (
            elements_map.get(selected_element_id)
            if isinstance(elements_map, dict)
            else None
        )
        if feature is None or element is None:
            return None
        if not self.policy._feature_mutation_allowed(
            feature, "create_match_from_selected_element"
        ):
            return None
        if not self.policy._feature_kind_allowed(
            feature.kind, "create_match_from_selected_element"
        ):
            return None
        bbox = {
            "x": int(getattr(element, "x1", 0) or 0),
            "y": int(getattr(element, "y1", 0) or 0),
            "w": int(getattr(element, "width", 0) or 0),
            "h": int(getattr(element, "height", 0) or 0),
        }
        if bbox["w"] <= 0 or bbox["h"] <= 0:
            return None
        match = FeatureMatch(
            feature_id=feature.id,
            kind="element_match",
            bbox=bbox,
            target_point=FeaturePoint(
                bbox["x"] + bbox["w"] // 2, bbox["y"] + bbox["h"] // 2
            ),
            source="selected_element",
        )
        return self._add_match(match)

    def update_match(self, match_id: str, **changes) -> bool:
        gateway = getattr(
            self.context.canvas_controller, "_project_mutation_gateway", lambda: None
        )()
        resolved_match_id = str(match_id or "").strip()
        matches = getattr(self.context.canvas_controller, "feature_matches_cache", {})
        if gateway is not None and resolved_match_id in matches:
            return bool(
                gateway.run_mapping_item_mutation(
                    "feature_matches_cache",
                    resolved_match_id,
                    lambda: self._update_match_without_history(match_id, **changes),
                    label=QT_TRANSLATE_NOOP("HistoryEntry", "Изменить совпадение признака"),
                )
            )
        return self._update_match_without_history(match_id, **changes)

    def _update_match_without_history(self, match_id: str, **changes) -> bool:
        feature_matches = getattr(
            self.context.canvas_controller, "feature_matches_map", {}
        )
        match = (
            feature_matches.get(str(match_id or ""))
            if isinstance(feature_matches, dict)
            else None
        )
        if not isinstance(match, FeatureMatch):
            return False
        feature = self.context.features_cache.get(str(match.feature_id or ""))
        if feature is None:
            logger.error(
                "FeatureController: match %s references missing feature %s.",
                match.id,
                match.feature_id,
            )
            return False
        if not self.policy._feature_mutation_allowed(feature, "update_match"):
            return False
        if not self.policy._feature_kind_allowed(feature.kind, "update_match"):
            return False
        if "kind" in changes:
            match.kind = (
                str(changes["kind"] or "manual_match").strip() or "manual_match"
            )
        if "score" in changes:
            match.score = max(0.0, min(1.0, float(changes["score"])))
        if "description_human" in changes:
            match.description_human = str(changes["description_human"] or "")
        match.touch()
        self.context._notify_changed()
        self.context.canvas_controller.update_view()
        return True

    def delete_match(self, match_id: str) -> FeatureLifecycleResult:
        gateway = getattr(
            self.context.canvas_controller, "_project_mutation_gateway", lambda: None
        )()
        resolved_match_id = str(match_id or "").strip()
        matches = getattr(self.context.canvas_controller, "feature_matches_cache", {})
        if gateway is None or resolved_match_id not in matches:
            result = self._delete_match(match_id)
            self.context._record_feature_lifecycle_result(result)
        else:

            def operation():
                resolved = self._delete_match(match_id)
                self.context._record_feature_lifecycle_result(resolved)
                return resolved

            result = gateway.run_mapping_item_mutation(
                "feature_matches_cache",
                resolved_match_id,
                operation,
                label=QT_TRANSLATE_NOOP("HistoryEntry", "Удалить совпадение признака"),
            )
            if result is False:
                result = self._delete_match(match_id)
        return result

    def _delete_match(self, match_id: str) -> FeatureLifecycleResult:
        feature_matches = getattr(
            self.context.canvas_controller, "feature_matches_map", {}
        )
        resolved_match_id = str(match_id or "").strip()
        if (
            not isinstance(feature_matches, dict)
            or resolved_match_id not in feature_matches
        ):
            logger.error(
                "FeatureController: delete requested for missing feature match %s.",
                resolved_match_id,
            )
            return FeatureLifecycleResult(
                operation="delete_feature_match",
                subject_kind="feature_match",
                subject_id=resolved_match_id,
                ok=False,
                status="failed",
                error="feature_match_not_found",
            )
        match = feature_matches[resolved_match_id]
        feature = self.context.features_cache.get(
            str(getattr(match, "feature_id", "") or "")
        )
        if feature is None or not self.policy._feature_kind_allowed(
            feature.kind, "delete_feature_match"
        ):
            return FeatureLifecycleResult(
                operation="delete_feature_match",
                subject_kind="feature_match",
                subject_id=resolved_match_id,
                ok=False,
                status="blocked",
                error="feature_match_authoring_unavailable",
            )
        if not self.context.canvas_controller.require_objects_unlocked(
            [("feature_match", resolved_match_id)], operation="delete_feature_match"
        ):
            return FeatureLifecycleResult(
                operation="delete_feature_match",
                subject_kind="feature_match",
                subject_id=resolved_match_id,
                ok=False,
                status="blocked",
                error="object_locked",
            )
        del feature_matches[resolved_match_id]
        if (
            getattr(self.context.canvas_controller, "selected_feature_match_id", None)
            == resolved_match_id
        ):
            self.context.canvas_controller.selected_feature_match_id = None
        self.context._notify_changed()
        self.context.canvas_controller.update_view()
        return FeatureLifecycleResult(
            operation="delete_feature_match",
            subject_kind="feature_match",
            subject_id=resolved_match_id,
            ok=True,
            status="ok",
            removed_match_ids=(resolved_match_id,),
        )

    def _add_match(self, match: FeatureMatch) -> str:
        gateway = getattr(
            self.context.canvas_controller, "_project_mutation_gateway", lambda: None
        )()
        if gateway is not None:
            result = gateway.run_mapping_item_mutation(
                "feature_matches_cache",
                str(getattr(match, "id", "") or ""),
                lambda: self._add_match_without_history(match),
                label=QT_TRANSLATE_NOOP("HistoryEntry", "Создать совпадение признака"),
            )
            return str(result or "")
        return self._add_match_without_history(match)

    def _add_match_without_history(self, match: FeatureMatch) -> str:
        feature_matches = getattr(
            self.context.canvas_controller, "feature_matches_map", None
        )
        if not isinstance(feature_matches, dict):
            raise RuntimeError("CanvasController.feature_matches_map is unavailable")
        feature_matches[match.id] = match
        setattr(self.context.canvas_controller, "selected_feature_match_id", match.id)
        self.context._notify_changed()
        self.context.canvas_controller.update_view()
        self.context._request_voice_annotation(
            match.id,
            target_kind=TARGET_KIND_FEATURE_MATCH,
            action=ACTION_FEATURE_MATCH_CREATED,
            has_existing_annotation=bool(
                str(getattr(match, "description_human", "") or "").strip()
            ),
        )
        return match.id

    @staticmethod
    def _match_bbox_from_feature(feature: ImagePrimitiveFeature) -> dict[str, int]:
        if feature.geometry is not None:
            bbox = {
                "x": int(feature.geometry.x),
                "y": int(feature.geometry.y),
                "w": int(feature.geometry.w),
                "h": int(feature.geometry.h),
            }
            if bbox["w"] > 0 and bbox["h"] > 0:
                return bbox
        if feature.point is not None:
            return {
                "x": int(feature.point.x),
                "y": int(feature.point.y),
                "w": 1,
                "h": 1,
            }
        return {}

    @staticmethod
    def _match_target_from_feature(
        feature: ImagePrimitiveFeature, bbox: dict[str, int]
    ) -> FeaturePoint | None:
        if feature.target_point is not None:
            return FeaturePoint(
                int(feature.target_point.x),
                int(feature.target_point.y),
                feature.target_point.space,
            )
        if feature.point is not None:
            return FeaturePoint(
                int(feature.point.x), int(feature.point.y), feature.point.space
            )
        if not bbox:
            return None
        return FeaturePoint(
            int(bbox["x"] + bbox["w"] // 2), int(bbox["y"] + bbox["h"] // 2)
        )
