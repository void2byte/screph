from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any, Dict

from PySide6.QtCore import QRectF

from screen_selector.selector.application.mode_feature_profiles import (
    auto_feature_owner_enabled_for_owner,
    manual_feature_owner_enabled_for_owner,
)
from screen_selector.selector.application.relation_service import RelationService
from screen_selector.selector.domain.features import ImagePrimitiveFeature
from screen_selector.selector.domain.models import Edge, ScreenElement
from screen_selector.selector.domain.selection_area import (
    SelectionAreaMembershipPreview,
    SelectionAreaMembershipReport,
)

from .selection_area_operations import (
    automatic_membership,
    creation,
    geometry,
    membership_candidates,
    membership_commands,
    membership_index,
    membership_preview,
    membership_snapshot,
)

logger = logging.getLogger(__name__)


class SelectionAreaService:
    """Maintains exclusive parent/owner membership for structural areas."""

    def __init__(
        self,
        *,
        graph_manager: object,
        elements_map: Dict[str, ScreenElement],
        features_map: Dict[str, ImagePrimitiveFeature],
        markup_catalog_owner: object | None = None,
        feature_profile_owner: object | None = None,
        active_markup_catalog_id: str = "",
        mutation_guard: Callable[..., bool] | None = None,
    ) -> None:
        self.graph_manager = graph_manager
        self.elements_map = elements_map
        self.features_map = features_map
        self.markup_catalog_owner = markup_catalog_owner
        self.feature_profile_owner = feature_profile_owner or markup_catalog_owner
        self.active_markup_catalog_id = str(active_markup_catalog_id or "").strip()
        self.mutation_guard = mutation_guard
        self._stale_area_ids: set[str] = set()

    def create_area_from_bbox(
        self,
        bbox: Mapping[str, Any] | Sequence[Any] | QRectF,
        *,
        name_prefix: str = "SelectionArea",
        properties: Mapping[str, Any] | None = None,
        coordinate_space: str,
        source_revision: str,
        reason: str = "",
    ) -> ScreenElement:
        """Create a geometry-only selection area from an imported/programmatic bbox."""

        return creation.create_area_from_bbox(
            self,
            bbox,
            name_prefix=name_prefix,
            properties=properties,
            coordinate_space=coordinate_space,
            source_revision=source_revision,
            reason=reason,
        )

    def _apply_quick_create_markup_type(
        self,
        element: ScreenElement,
        *,
        purpose: str,
    ) -> None:
        return creation.apply_quick_create_markup_type(self, element, purpose=purpose)

    def create_area_from_action_bbox(
        self,
        action_bbox: Mapping[str, Any] | Sequence[Any] | QRectF,
        *,
        name_prefix: str = "ActionArea",
        properties: Mapping[str, Any] | None = None,
        coordinate_space: str,
        source_revision: str,
        reason: str = "",
    ) -> ScreenElement:
        """Create a selection area from an action/click ROI bbox without sampling pixels."""

        return creation.create_area_from_action_bbox(
            self,
            action_bbox,
            name_prefix=name_prefix,
            properties=properties,
            coordinate_space=coordinate_space,
            source_revision=source_revision,
            reason=reason,
        )

    def create_area_around_subjects(
        self,
        *,
        element_ids: Iterable[str] | None = None,
        feature_ids: Iterable[str] | None = None,
        padding: int = 8,
        name_prefix: str = "SelectionArea",
        properties: Mapping[str, Any] | None = None,
        reason: str = "",
        dataset_model: bool = False,
    ) -> ScreenElement:
        """Create an area around existing elements/features and attach them as members."""

        return creation.create_area_around_subjects(
            self,
            element_ids=element_ids,
            feature_ids=feature_ids,
            padding=padding,
            name_prefix=name_prefix,
            properties=properties,
            reason=reason,
            dataset_model=dataset_model,
        )

    def attach_to_area(
        self,
        *,
        area_id: str,
        subject_id: str,
        subject_kind: str = "element",
        reason: str = "",
        dataset_model: bool = False,
    ) -> bool:
        return membership_commands.attach_to_area(
            self,
            area_id=area_id,
            subject_id=subject_id,
            subject_kind=subject_kind,
            reason=reason,
            dataset_model=dataset_model,
        )

    def attach_all_candidates(
        self,
        area_id: str,
        *,
        reason: str = "",
        dataset_model: bool = False,
    ) -> SelectionAreaMembershipReport:
        """Attach every contained but currently unattached subject to an area."""

        return membership_commands.attach_all_candidates(
            self, area_id, reason=reason, dataset_model=dataset_model
        )

    def set_membership_locked(
        self,
        *,
        subject_id: str,
        subject_kind: str = "element",
        locked: bool = True,
        reason: str = "",
    ) -> bool:
        return membership_candidates.set_membership_locked(
            self,
            subject_id=subject_id,
            subject_kind=subject_kind,
            locked=locked,
            reason=reason,
        )

    def membership_lock_candidates(self, area_id: str) -> list[dict[str, str]]:
        """Return attached and contained subjects whose auto-membership can be locked."""

        return membership_candidates.membership_lock_candidates(self, area_id)

    def manual_attach_candidates(self, area_id: str) -> list[dict[str, str]]:
        """Return contained but currently unattached subjects for explicit user attach."""

        return membership_candidates.manual_attach_candidates(self, area_id)

    @property
    def stale_area_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._stale_area_ids))

    def mark_membership_stale_for_element(
        self,
        element_id: str,
        *,
        reason: str = "",
    ) -> tuple[str, ...]:
        return membership_preview.mark_membership_stale_for_element(
            self, element_id, reason=reason
        )

    def mark_membership_stale_for_feature(
        self,
        feature_id: str,
        *,
        reason: str = "",
    ) -> tuple[str, ...]:
        return membership_preview.mark_membership_stale_for_feature(
            self, feature_id, reason=reason
        )

    def preview_area(
        self,
        area_id: str,
        *,
        reason: str = "",
    ) -> SelectionAreaMembershipPreview:
        """Build a pure membership plan without changing the project graph."""

        return membership_preview.preview_area(self, area_id, reason=reason)

    def apply_membership_preview(
        self,
        preview: SelectionAreaMembershipPreview,
        *,
        reason: str = "",
    ) -> SelectionAreaMembershipReport:
        """Apply one frozen plan atomically after whole-plan preflight."""

        return membership_preview.apply_membership_preview(self, preview, reason=reason)

    def auto_parent_created_element(
        self,
        element_id: str,
        *,
        reason: str = "",
    ) -> str:
        """Attach a newly created element to its nearest containing area."""

        return automatic_membership.auto_parent_created_element(
            self, element_id, reason=reason
        )

    def auto_collect_contained_elements(
        self,
        area_id: str,
        *,
        reason: str = "",
    ) -> tuple[str, ...]:
        """Attach fully contained elements using the canonical nearest-area plan."""

        return automatic_membership.auto_collect_contained_elements(
            self, area_id, reason=reason
        )

    def _apply_auto_element_changes(
        self,
        changes: Sequence[tuple[str, str, str]],
        *,
        reason: str,
    ) -> None:
        return automatic_membership.apply_auto_element_changes(
            self, changes, reason=reason
        )

    def validate_loaded_membership(self) -> list[dict[str, str]]:
        """Report persisted hierarchy inconsistencies without authoring changes."""

        return automatic_membership.validate_loaded_membership(self)

    def detach_from_area(
        self,
        *,
        area_id: str,
        subject_id: str,
        subject_kind: str = "element",
        reason: str = "",
    ) -> bool:
        return membership_commands.detach_from_area(
            self,
            area_id=area_id,
            subject_id=subject_id,
            subject_kind=subject_kind,
            reason=reason,
        )

    def _detach_feature(self, area_id: str, feature_id: str, *, reason: str) -> bool:
        return membership_commands.detach_feature(
            self, area_id, feature_id, reason=reason
        )

    def _detach_element(self, area_id: str, element_id: str, *, reason: str) -> bool:
        return membership_commands.detach_element(
            self, area_id, element_id, reason=reason
        )

    def _attach_element_to_area(
        self,
        area_id: str,
        element_id: str,
        *,
        reason: str,
    ) -> bool:
        return membership_commands.attach_element_to_area(
            self, area_id, element_id, reason=reason
        )

    def _attach_feature_to_area(
        self,
        area_id: str,
        feature_id: str,
        *,
        reason: str,
    ) -> bool:
        return membership_commands.attach_feature_to_area(
            self, area_id, feature_id, reason=reason
        )

    def detach_features_from_removed_owner(
        self,
        owner_element_id: str,
        *,
        reason: str,
    ) -> tuple[str, ...]:
        return membership_commands.detach_features_from_removed_owner(
            self, owner_element_id, reason=reason
        )

    def _feature_profile_owner(self) -> object | None:
        if self.feature_profile_owner is not None:
            return self.feature_profile_owner
        if self.markup_catalog_owner is not None:
            return self.markup_catalog_owner
        return None

    @staticmethod
    def _feature_owner_assignment(feature: ImagePrimitiveFeature) -> str:
        properties = getattr(feature, "properties", None)
        if not isinstance(properties, dict):
            return ""
        return str(properties.get("owner_assignment") or "").strip().lower()

    @staticmethod
    def _set_feature_owner_assignment(
        feature: ImagePrimitiveFeature,
        assignment: str,
    ) -> None:
        feature.properties = dict(getattr(feature, "properties", {}) or {})
        normalized = str(assignment or "").strip().lower()
        if normalized:
            feature.properties["owner_assignment"] = normalized
        else:
            feature.properties.pop("owner_assignment", None)

    def _feature_auto_owner_enabled(self, operation: str) -> bool:
        enabled = auto_feature_owner_enabled_for_owner(
            self._feature_profile_owner(),
            context=f"SelectionAreaService.{operation}",
        )
        if not enabled:
            logger.info(
                "SelectionAreaService: feature auto-owner disabled by app mode "
                "profile operation=%s",
                operation,
            )
        return enabled

    def _feature_manual_owner_enabled(self, operation: str) -> bool:
        enabled = manual_feature_owner_enabled_for_owner(
            self._feature_profile_owner(),
            context=f"SelectionAreaService.{operation}",
        )
        if not enabled:
            logger.info(
                "SelectionAreaService: feature manual owner disabled by app mode "
                "profile operation=%s",
                operation,
            )
        return enabled

    def _subject_by_kind(self, subject_id: str, subject_kind: str) -> object | None:
        subject_kind = str(subject_kind or "element").strip().lower()
        if subject_kind == "feature":
            subject = self.features_map.get(str(subject_id or ""))
            return subject if isinstance(subject, ImagePrimitiveFeature) else None
        subject = self.elements_map.get(str(subject_id or ""))
        return subject if isinstance(subject, ScreenElement) else None

    def _relation_service(self) -> RelationService:
        return RelationService(
            graph_manager=self.graph_manager,
            elements_map=self.elements_map,
            features_map=self.features_map,
            mutation_guard=self.mutation_guard,
            feature_profile_owner=self._feature_profile_owner(),
        )

    def _allowed(self, refs: list[tuple[str, str]], operation: str) -> bool:
        if self.mutation_guard is None:
            logger.error(
                "SelectionAreaService: mutation guard missing; operation blocked: %s",
                operation,
            )
            return False
        try:
            return bool(self.mutation_guard(refs, operation=operation))
        except Exception:
            logger.exception(
                "SelectionAreaService: mutation guard failed; operation blocked: %s",
                operation,
            )
            return False

    def _union_rect_for_subjects(
        self,
        element_ids: Sequence[str],
        feature_ids: Sequence[str],
    ) -> QRectF | None:
        return geometry.union_rect_for_subjects(self, element_ids, feature_ids)

    def _geometry_contexts_for_subjects(
        self,
        element_ids: Sequence[str],
        feature_ids: Sequence[str],
    ) -> set[tuple[str, str]]:
        return geometry.geometry_contexts_for_subjects(self, element_ids, feature_ids)

    def _areas(self) -> list[ScreenElement]:
        return membership_index.areas(self)

    def _membership_state_signature(self, area_id: str) -> str:
        """Return a cheap revision fence for a transient preview/apply pair."""

        return membership_index.membership_state_signature(self, area_id)

    def _membership_candidate_index(
        self,
        areas: Sequence[ScreenElement],
    ) -> tuple[
        dict[str, tuple[ScreenElement, ...]],
        dict[str, tuple[ScreenElement, ...]],
        dict[tuple[str, str, str], str],
        int,
        list[float],
    ]:
        """Run one bounds broad phase and exact predicates for viable pairs."""

        return membership_index.membership_candidate_index(self, areas)

    def _nearest_area_for_element(
        self,
        element: ScreenElement,
        candidates: Sequence[ScreenElement],
    ) -> ScreenElement | None:
        return membership_index.nearest_area_for_element(self, element, candidates)

    def _nearest_area_for_feature(
        self,
        feature: ImagePrimitiveFeature,
        candidates: Sequence[ScreenElement],
    ) -> ScreenElement | None:
        return membership_index.nearest_area_for_feature(self, feature, candidates)

    def _feature_child_owner_index(
        self,
        areas: Sequence[ScreenElement],
        prospective_children_by_parent: Mapping[str, set[str]],
        *,
        exact_timings_ms: list[float],
    ) -> tuple[
        dict[tuple[str, str], str],
        dict[tuple[str, str], str],
        int,
    ]:
        """Resolve optional child routing with one bounds-filtered pair scan."""

        return membership_index.feature_child_owner_index(
            self,
            areas,
            prospective_children_by_parent,
            exact_timings_ms=exact_timings_ms,
        )

    def _element_membership_edge(
        self,
        parent_id: str,
        child_id: str,
    ) -> Edge | None:
        return membership_index.element_membership_edge(self, parent_id, child_id)

    def _element_membership_is_auto(self, parent_id: str, child_id: str) -> bool:
        return membership_index.element_membership_is_auto(self, parent_id, child_id)

    def _membership_hierarchy_edge_index(self) -> dict[tuple[str, str], Edge]:
        return membership_index.membership_hierarchy_edge_index(self)

    @staticmethod
    def _membership_edge_is_auto(edge: Edge | None) -> bool:
        return membership_index.membership_edge_is_auto(edge)

    def _owner_belongs_to_area(self, owner_id: str, area_id: str) -> bool:
        return membership_index.owner_belongs_to_area(self, owner_id, area_id)

    @staticmethod
    def _belongs_to_area_in_parent_map(
        subject_id: str,
        area_id: str,
        parent_ids: Mapping[str, str],
    ) -> bool:
        """Return whether a subject belongs to an area in one frozen final graph."""

        return membership_index.belongs_to_area_in_parent_map(
            subject_id, area_id, parent_ids
        )

    def _capture_membership_state(
        self,
        preview: SelectionAreaMembershipPreview,
    ) -> dict[str, object]:
        return membership_snapshot.capture_membership_state(self, preview)

    def _restore_membership_state(self, snapshot: dict[str, object]) -> None:
        return membership_snapshot.restore_membership_state(self, snapshot)

    def _descendant_element_ids(self, area_id: str) -> list[str]:
        return membership_snapshot.descendant_element_ids(self, area_id)

    def _is_descendant_of_area(self, element_id: str, area_id: str) -> bool:
        return membership_snapshot.is_descendant_of_area(self, element_id, area_id)

    def _is_ancestor_of_area(self, element_id: str, area_id: str) -> bool:
        return membership_snapshot.is_ancestor_of_area(self, element_id, area_id)
