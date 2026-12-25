from __future__ import annotations
import logging
from screen_selector.selector.application.annotation_requirement_policy import (
    ACTION_FEATURE_CREATED,
    TARGET_KIND_FEATURE,
)
from screen_selector.selector.application.feature_lifecycle_result import (
    FeatureLifecycleResult,
)
from screen_selector.selector.application.mode_feature_profiles import (
    feature_profile_for_owner,
    selector_mode_for_owner,
)
from screen_selector.selector.domain.features import (
    FeatureKind,
    FeatureMatch,
    ImagePrimitiveFeature,
)
from screen_selector.selector.domain.selection_subject import SelectionSubject
from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP

logger = logging.getLogger(__name__)

_UNSET = object()


class FeatureStoreCommands:
    def __init__(self, context, policy):
        self.context = context
        self.policy = policy

    def delete_selected_feature(self) -> FeatureLifecycleResult:
        return self.delete_feature(self.context.canvas_controller.selected_feature_id)

    def delete_feature(self, feature_id: object) -> FeatureLifecycleResult:
        gateway = getattr(
            self.context.canvas_controller, "_project_mutation_gateway", lambda: None
        )()
        resolved_feature_id = str(feature_id or "").strip()
        if gateway is None or resolved_feature_id not in self.context.features_cache:
            result = self._delete_feature(feature_id)
            self.context._record_feature_lifecycle_result(result)
        else:

            def operation():
                resolved = self._delete_feature_without_history(feature_id)
                self.context._record_feature_lifecycle_result(resolved)
                return resolved

            result = gateway.run_feature_presence_mutation(
                str(feature_id or "").strip(), operation, label=QT_TRANSLATE_NOOP(
                    "HistoryEntry",
                    "Удалить признак",
                )
            )
            if result is False:
                result = self._delete_feature_without_history(feature_id)
        if result.ok:
            self.context.events.feature_removed.emit(result.subject_id)
        return result

    def remove_feature_programmatically(
        self, feature_id: object
    ) -> FeatureLifecycleResult:
        """Remove a just-applied feature during transaction rollback.

        Rollback is observable through normal change signals/autosave, but it is
        not a user-authored feature lifecycle operation and therefore must not
        append project history.
        """
        result = self._delete_feature_without_history(feature_id)
        if result.ok:
            self.context.events.feature_removed.emit(result.subject_id)
        return result

    def _delete_feature(self, feature_id: object) -> FeatureLifecycleResult:
        gateway = getattr(
            self.context.canvas_controller, "_project_mutation_gateway", lambda: None
        )()
        resolved_feature_id = str(feature_id or "").strip()
        if gateway is None or resolved_feature_id not in self.context.features_cache:
            return self._delete_feature_without_history(feature_id)
        result = gateway.run_feature_presence_mutation(
            str(feature_id or "").strip(),
            lambda: self._delete_feature_without_history(feature_id),
            label=QT_TRANSLATE_NOOP("HistoryEntry", "Удалить признак"),
        )
        return (
            result
            if isinstance(result, FeatureLifecycleResult)
            else self._delete_feature_without_history(feature_id)
        )

    def _delete_feature_without_history(
        self, feature_id: object
    ) -> FeatureLifecycleResult:
        selected_id = str(feature_id or "").strip()
        if not selected_id or selected_id not in self.context.features_cache:
            logger.error(
                "FeatureController: delete requested for missing feature %s.",
                selected_id,
            )
            return FeatureLifecycleResult(
                operation="delete_feature",
                subject_kind="feature",
                subject_id=selected_id,
                ok=False,
                status="failed",
                error="feature_not_found",
            )
        related_edges = [
            edge
            for edge in self.context.canvas_controller.edges_map.values()
            if any(
                (
                    endpoint.kind.value == "feature" and endpoint.id == selected_id
                    for endpoint in (edge.source, edge.target)
                )
            )
        ]
        group_guard = getattr(
            self.context.canvas_controller, "require_group_member_delete_allowed", None
        )
        if callable(group_guard) and (not group_guard("feature", selected_id)):
            return FeatureLifecycleResult(
                operation="delete_feature",
                subject_kind="feature",
                subject_id=selected_id,
                ok=False,
                status="blocked",
                error="markup_group_member",
            )
        feature_matches = getattr(
            self.context.canvas_controller, "feature_matches_map", {}
        )
        orphan_ids = [
            match_id
            for match_id, match in (
                feature_matches.items() if isinstance(feature_matches, dict) else ()
            )
            if isinstance(match, FeatureMatch)
            and str(match.feature_id or "") == selected_id
        ]
        refs = (
            [("feature", selected_id)]
            + [("edge", edge.id) for edge in related_edges]
            + [("feature_match", match_id) for match_id in orphan_ids]
        )
        if not self.context.canvas_controller.require_objects_unlocked(
            refs, operation="delete_feature"
        ):
            logger.warning(
                "FeatureController: delete blocked for feature %s or its relations",
                selected_id,
            )
            return FeatureLifecycleResult(
                operation="delete_feature",
                subject_kind="feature",
                subject_id=selected_id,
                ok=False,
                status="blocked",
                error="object_locked",
            )
        removed_edge_ids: list[str] = []
        if related_edges:
            logger.info(
                "FeatureController: deleting feature %s with related edges: %s",
                selected_id,
                [edge.id for edge in related_edges],
            )
            relation_service = self.context.canvas_controller._relation_service()
            if relation_service is None:
                logger.error(
                    "FeatureController: relation service missing during feature delete."
                )
                return FeatureLifecycleResult(
                    operation="delete_feature",
                    subject_kind="feature",
                    subject_id=selected_id,
                    ok=False,
                    status="failed",
                    error="relation_service_unavailable",
                )
            for edge in related_edges:
                if relation_service.remove_edge(edge.id) is None:
                    logger.error(
                        "FeatureController: failed to remove relation %s for feature %s.",
                        edge.id,
                        selected_id,
                    )
                    return FeatureLifecycleResult(
                        operation="delete_feature",
                        subject_kind="feature",
                        subject_id=selected_id,
                        ok=False,
                        status="partial" if removed_edge_ids else "failed",
                        removed_relation_ids=tuple(removed_edge_ids),
                        error=f"relation_remove_failed:{edge.id}",
                    )
                removed_edge_ids.append(edge.id)
        if related_edges and hasattr(
            self.context.canvas_controller, "edges_changed_signal"
        ):
            self.context.canvas_controller.edges_changed_signal.emit()
        if isinstance(feature_matches, dict):
            for match_id in orphan_ids:
                del feature_matches[match_id]
        del self.context.features_cache[selected_id]
        self.context.canvas_controller.selected_feature_id = None
        self.context.canvas_controller.selected_feature_match_id = None
        self.context.canvas_controller.set_selection_subject(SelectionSubject.none())
        self.context._notify_changed()
        logger.info(
            "FeatureController: feature deletion completed feature=%s relations=%s matches=%s",
            selected_id,
            removed_edge_ids,
            orphan_ids,
        )
        return FeatureLifecycleResult(
            operation="delete_feature",
            subject_kind="feature",
            subject_id=selected_id,
            ok=True,
            status="ok",
            removed_relation_ids=tuple(removed_edge_ids),
            removed_match_ids=tuple(orphan_ids),
        )

    def _add_feature(
        self, feature: ImagePrimitiveFeature, *, action: str = ACTION_FEATURE_CREATED
    ) -> bool:
        gateway = getattr(
            self.context.canvas_controller, "_project_mutation_gateway", lambda: None
        )()
        if gateway is not None:
            return bool(
                gateway.run_feature_presence_mutation(
                    str(getattr(feature, "id", "") or ""),
                    lambda: self._add_feature_without_history(feature, action=action),
                    label=QT_TRANSLATE_NOOP("HistoryEntry", "Создать признак"),
                )
            )
        return self._add_feature_without_history(feature, action=action)

    def _add_feature_without_history(
        self, feature: ImagePrimitiveFeature, *, action: str = ACTION_FEATURE_CREATED
    ) -> bool:
        kind = (
            feature.kind.value
            if isinstance(feature.kind, FeatureKind)
            else str(feature.kind)
        )
        if not self.policy._feature_kind_allowed(kind, "add_feature"):
            return False
        allocator = getattr(
            getattr(self.context.canvas_controller, "graph_manager", None),
            "allocate_subject_numeric_id",
            None,
        )
        if not callable(allocator):
            logger.error(
                "FeatureController: shared subject numeric id allocator is unavailable."
            )
            return False
        occupied_display_ids = {
            str(item.display_id)
            for item in self.context.features_cache.values()
            if str(getattr(item, "display_id", "") or "").isdigit()
        }
        feature.display_id = allocator(occupied_display_ids)
        if not str(feature.display_id or "").isdigit():
            logger.error(
                "FeatureController: allocator returned invalid display id: %r",
                feature.display_id,
            )
            return False
        feature.authoring_selector_mode = selector_mode_for_owner(
            self.context.main_window_logic,
            context="FeatureController.add_feature.authoring_mode",
        ).value
        source_token = self.context.canvas_controller.geometry_source_revision_token()
        if not source_token:
            logger.error("FeatureController: geometry source revision is unavailable.")
            return False
        feature.properties = dict(getattr(feature, "properties", {}) or {})
        from screen_selector.selector.application.canvas.source_identity import (
            source_properties,
        )

        feature.properties.update(source_properties(self.context.canvas_controller))
        feature.properties["geometry_source_revision"] = source_token
        feature.properties.setdefault("geometry_coordinate_space", "screenshot_raw_px")
        geometry = getattr(feature, "geometry", None)
        if geometry is not None:
            geometry.source_revision = source_token
            geometry.coordinate_space = "screenshot_raw_px"
            raw_size = dict(
                getattr(self.context.canvas_controller.image_context, "raw_size_px", {})
                or {}
            )
            if (
                int(raw_size.get("w", 0) or 0) > 0
                and int(raw_size.get("h", 0) or 0) > 0
            ):
                geometry.source_size = (int(raw_size["w"]), int(raw_size["h"]))
        self.context.features_cache[feature.id] = feature
        if not self.context._mark_selection_area_membership_stale(
            feature.id, reason=action
        ):
            self.context.features_cache.pop(feature.id, None)
            message = QCoreApplication.translate(
                "FeatureController",
                "Признак не создан: не удалось обновить состояние состава области.",
            )
            logger.error(
                "FeatureController: feature creation rolled back because selection-area stale marker failed feature=%s action=%s",
                feature.id,
                action,
            )
            status_updater = getattr(
                self.context.main_window_logic, "update_status_bar", None
            )
            if callable(status_updater):
                status_updater(message)
            return False
        self.context._notify_changed()
        self.context.select_feature(feature.id)
        self.context.events.feature_created.emit(feature.id)
        self.context._request_voice_annotation(
            feature.id,
            target_kind=TARGET_KIND_FEATURE,
            action=action,
            has_existing_annotation=bool(
                str(getattr(feature, "description_human", "") or "").strip()
            ),
        )
        return True

    def add_feature_programmatically(
        self, feature: ImagePrimitiveFeature, *, select: bool = True
    ) -> bool:
        """Add an already-confirmed canonical feature without interactive ownership."""
        if (
            not isinstance(feature, ImagePrimitiveFeature)
            or not str(feature.id or "").strip()
        ):
            logger.error("FeatureController: invalid programmatic feature payload.")
            return False
        if feature.id in self.context.features_cache:
            logger.error(
                "FeatureController: programmatic feature id already exists: %s",
                feature.id,
            )
            return False
        kind = (
            feature.kind.value
            if isinstance(feature.kind, FeatureKind)
            else str(feature.kind)
        )
        profile = feature_profile_for_owner(
            self.context.main_window_logic,
            context="FeatureController.add_feature_programmatically",
        )
        if not profile.allows_applied_feature_kind(kind):
            logger.error(
                "FeatureController: canonical feature apply is unavailable mode=%s kind=%s.",
                profile.mode.value,
                kind,
            )
            return False
        allocator = getattr(
            getattr(self.context.canvas_controller, "graph_manager", None),
            "allocate_subject_numeric_id",
            None,
        )
        if not callable(allocator):
            logger.error(
                "FeatureController: shared subject numeric id allocator is unavailable."
            )
            return False
        occupied_display_ids = {
            str(item.display_id)
            for item in self.context.features_cache.values()
            if str(getattr(item, "display_id", "") or "").isdigit()
        }
        feature.display_id = allocator(occupied_display_ids)
        if not str(feature.display_id or "").isdigit():
            logger.error(
                "FeatureController: allocator returned invalid display id: %r",
                feature.display_id,
            )
            return False
        feature.authoring_selector_mode = selector_mode_for_owner(
            self.context.main_window_logic,
            context="FeatureController.add_feature_programmatically.authoring_mode",
        ).value
        self.context.features_cache[feature.id] = feature
        self.context._notify_changed()
        if select:
            self.context.select_feature(feature.id)
        self.context.events.feature_created.emit(feature.id)
        return True

    def update_feature_programmatically(
        self, feature: ImagePrimitiveFeature, *, select: bool = True, touch: bool = True
    ) -> bool:
        """Replace an existing confirmed feature through selector-owned mutation."""
        if (
            not isinstance(feature, ImagePrimitiveFeature)
            or not str(feature.id or "").strip()
        ):
            logger.error("FeatureController: invalid programmatic feature update.")
            return False
        current = self.context.features_cache.get(feature.id)
        if current is None:
            logger.error(
                "FeatureController: update requested for missing feature %s.",
                feature.id,
            )
            return False
        if not self.policy._feature_mutation_allowed(
            current, "update_feature_programmatically"
        ):
            return False
        kind = (
            feature.kind.value
            if isinstance(feature.kind, FeatureKind)
            else str(feature.kind)
        )
        profile = feature_profile_for_owner(
            self.context.main_window_logic,
            context="FeatureController.update_feature_programmatically",
        )
        if not profile.allows_applied_feature_kind(kind):
            logger.error(
                "FeatureController: canonical feature update is unavailable mode=%s kind=%s.",
                profile.mode.value,
                kind,
            )
            return False
        if current.kind != feature.kind:
            logger.error(
                "FeatureController: canonical update must not change feature kind id=%s current=%s proposed=%s.",
                feature.id,
                current.kind.value,
                kind,
            )
            return False
        if not self.context.canvas_controller.require_objects_unlocked(
            [("feature", feature.id)], operation="update_feature_programmatically"
        ):
            logger.warning(
                "FeatureController: canonical update blocked for locked feature %s.",
                feature.id,
            )
            return False
        if touch:
            feature.touch()
        self.context.features_cache[feature.id] = feature
        self.context._notify_changed()
        if select:
            self.context.select_feature(feature.id)
        self.context.canvas_controller.update_view()
        return True
