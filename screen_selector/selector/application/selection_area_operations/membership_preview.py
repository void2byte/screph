"""Membership preview.

The service argument supplies graph maps, membership state and mutation guards.
"""

from __future__ import annotations

import hashlib
import math
import time
from typing import TYPE_CHECKING

from screen_selector.selector.application.dataset_area_policy import is_dataset_area
from screen_selector.selector.domain.features import ImagePrimitiveFeature
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.selection_area import (
    SelectionAreaMembershipApplyMetrics,
    SelectionAreaMembershipMetrics,
    SelectionAreaMembershipPreview,
    SelectionAreaMembershipReport,
    SelectionAreaPolicyError,
    area_sort_key,
    is_membership_locked,
    is_structural_selection_area,
    selection_area_membership_policy,
    validate_selection_area_geometry,
)

if TYPE_CHECKING:
    from ..selection_area_service import SelectionAreaService

import logging

logger = logging.getLogger(
    "screen_selector.selector.application.selection_area_service"
)


def mark_membership_stale_for_element(
    service: SelectionAreaService,
    element_id: str,
    *,
    reason: str = "",
) -> tuple[str, ...]:
    if str(element_id or "") not in service.elements_map:
        return ()
    affected = {area.id for area in service._areas()}
    service._stale_area_ids.update(affected)
    logger.info(
        "SelectionAreaService: membership preview stale after element change id=%s areas=%s reason=%s",
        element_id,
        sorted(affected),
        reason,
    )
    return tuple(sorted(affected))


def mark_membership_stale_for_feature(
    service: SelectionAreaService,
    feature_id: str,
    *,
    reason: str = "",
) -> tuple[str, ...]:
    if str(feature_id or "") not in service.features_map:
        return ()
    affected = {area.id for area in service._areas()}
    service._stale_area_ids.update(affected)
    logger.info(
        "SelectionAreaService: membership preview stale after feature change id=%s areas=%s reason=%s",
        feature_id,
        sorted(affected),
        reason,
    )
    return tuple(sorted(affected))


def preview_area(
    service: SelectionAreaService,
    area_id: str,
    *,
    reason: str = "",
) -> SelectionAreaMembershipPreview:
    """Build a pure membership plan without changing the project graph."""

    preview_started = time.perf_counter()
    normalized_area_id = str(area_id or "").strip()
    area = service.elements_map.get(normalized_area_id)
    if not is_structural_selection_area(area):
        return SelectionAreaMembershipPreview(
            area_id=normalized_area_id,
            reason=str(reason or "preview_area"),
            blocking_issues=(("area", normalized_area_id, "not_selection_area"),),
        )

    try:
        policy = selection_area_membership_policy(area)
        validate_selection_area_geometry(area)
    except SelectionAreaPolicyError as exc:
        return SelectionAreaMembershipPreview(
            area_id=area.id,
            reason=str(reason or "preview_area"),
            blocking_issues=(("area", area.id, exc.code),),
        )

    proposed_element_changes: list[tuple[str, str, str]] = []
    proposed_feature_changes: list[tuple[str, str, str]] = []
    blocking_issues: list[tuple[str, str, str]] = []
    exclusions: list[tuple[str, str, str]] = []
    areas = sorted(service._areas(), key=area_sort_key)
    (
        element_candidates,
        feature_candidates,
        predicate_issues,
        broad_phase_candidate_count,
        exact_timings_ms,
    ) = service._membership_candidate_index(areas)
    hierarchy_edges_by_pair = service._membership_hierarchy_edge_index()

    if policy.collect_elements:
        for child_id, child in sorted(service.elements_map.items()):
            if child_id == area.id or not isinstance(child, ScreenElement):
                continue
            if is_dataset_area(child):
                exclusions.append(("element", child.id, "dataset_area"))
                continue
            try:
                candidates = element_candidates.get(child.id, ())
                nearest_area = service._nearest_area_for_element(child, candidates)
            except SelectionAreaPolicyError as exc:
                if str(child.parent_id or "") == area.id:
                    exclusions.append(("element", child.id, exc.code))
                continue
            predicate_issue = predicate_issues.get(("element", child.id, area.id))
            if predicate_issue and str(child.parent_id or "") == area.id:
                exclusions.append(("element", child.id, predicate_issue))
                continue
            previous_parent_id = str(child.parent_id or "")
            target_parent_id = str(nearest_area.id if nearest_area is not None else "")
            if nearest_area is None:
                if candidates:
                    exclusions.append(("element", child.id, "ambiguous_area"))
            if is_membership_locked(child):
                exclusions.append(("element", child.id, "membership_locked"))
                continue
            if previous_parent_id and previous_parent_id != target_parent_id:
                previous_edge = hierarchy_edges_by_pair.get(
                    (previous_parent_id, child.id)
                )
                if not service._membership_edge_is_auto(previous_edge):
                    exclusions.append(("element", child.id, "manual_parent"))
                    continue
            hierarchy_edge_present = (
                (target_parent_id, child.id) in hierarchy_edges_by_pair
                if target_parent_id
                else True
            )
            if previous_parent_id != target_parent_id or not hierarchy_edge_present:
                proposed_element_changes.append(
                    (child.id, previous_parent_id, target_parent_id)
                )

    final_parent_ids = {
        child_id: str(child.parent_id or "")
        for child_id, child in service.elements_map.items()
        if isinstance(child, ScreenElement)
    }
    for child_id, _previous_id, target_id in proposed_element_changes:
        final_parent_ids[child_id] = target_id
    element_changes = [
        change
        for change in proposed_element_changes
        if service._is_descendant_of_area(change[0], area.id)
        or service._belongs_to_area_in_parent_map(
            change[0],
            area.id,
            final_parent_ids,
        )
    ]

    if policy.collect_features and service._feature_auto_owner_enabled(
        "preview_selection_area_features"
    ):
        prospective_children_by_parent: dict[str, set[str]] = {}
        for child_id, target_id in final_parent_ids.items():
            if target_id:
                prospective_children_by_parent.setdefault(target_id, set()).add(
                    child_id
                )
        (
            feature_child_owners,
            feature_child_issues,
            feature_child_broad_count,
        ) = service._feature_child_owner_index(
            areas,
            prospective_children_by_parent,
            exact_timings_ms=exact_timings_ms,
        )
        broad_phase_candidate_count += feature_child_broad_count
        for feature_id, feature in sorted(service.features_map.items()):
            if not isinstance(feature, ImagePrimitiveFeature):
                continue
            try:
                candidates = feature_candidates.get(feature.id, ())
                nearest_area = service._nearest_area_for_feature(feature, candidates)
            except SelectionAreaPolicyError as exc:
                if str(feature.owner_element_id or "") == area.id:
                    exclusions.append(("feature", feature.id, exc.code))
                continue
            predicate_issue = predicate_issues.get(("feature", feature.id, area.id))
            if predicate_issue and str(feature.owner_element_id or "") == area.id:
                exclusions.append(("feature", feature.id, predicate_issue))
                continue
            previous_owner_id = str(feature.owner_element_id or "")
            target_owner_id = ""
            if nearest_area is not None:
                child_issue = feature_child_issues.get((nearest_area.id, feature.id))
                if child_issue:
                    blocking_issues.append(("feature", feature.id, child_issue))
                    continue
                target_owner_id = feature_child_owners.get(
                    (nearest_area.id, feature.id),
                    nearest_area.id,
                )
            involved_previous = service._owner_belongs_to_area(
                previous_owner_id,
                area.id,
            )
            involved_target = service._belongs_to_area_in_parent_map(
                target_owner_id,
                area.id,
                final_parent_ids,
            )
            if not involved_previous and not involved_target:
                continue
            if nearest_area is None:
                if candidates:
                    exclusions.append(("feature", feature.id, "ambiguous_area"))
            if is_membership_locked(feature):
                exclusions.append(("feature", feature.id, "membership_locked"))
                continue
            assignment = service._feature_owner_assignment(feature)
            if (
                previous_owner_id
                and previous_owner_id != target_owner_id
                and assignment != "auto"
            ):
                exclusions.append(("feature", feature.id, "manual_owner"))
                continue
            if previous_owner_id != target_owner_id or (
                target_owner_id and assignment != "auto"
            ):
                proposed_feature_changes.append(
                    (feature.id, previous_owner_id, target_owner_id)
                )

    feature_changes = proposed_feature_changes

    policy_payload = dict(getattr(area, "properties", {}) or {}).get(
        "selection_area",
        {},
    )
    policy_signature = hashlib.sha256(repr(policy_payload).encode("utf-8")).hexdigest()
    project_signature = service._membership_state_signature(area.id)
    relation_service = service._relation_service()
    relation_revision = relation_service.revision
    hierarchy_preflight = relation_service.preflight_hierarchy_changes(
        tuple(element_changes),
        expected_revision=relation_revision,
        operation="preview_selection_area_membership",
    )
    if not hierarchy_preflight.ok:
        blocking_issues.append(
            ("plan", area.id, f"hierarchy_{hierarchy_preflight.code}")
        )
    has_changes = bool(element_changes or feature_changes)
    sorted_timings = sorted(exact_timings_ms)
    p95_ms = (
        sorted_timings[max(0, math.ceil(len(sorted_timings) * 0.95) - 1)]
        if sorted_timings
        else 0.0
    )
    mutation_count = len(element_changes) + len(feature_changes)
    metrics = SelectionAreaMembershipMetrics(
        area_count=len(areas),
        source_subject_count=(
            sum(
                1
                for element in service.elements_map.values()
                if isinstance(element, ScreenElement) and element.id != area.id
            )
            + sum(
                1
                for feature in service.features_map.values()
                if isinstance(feature, ImagePrimitiveFeature)
            )
        ),
        broad_phase_candidate_count=broad_phase_candidate_count,
        exact_predicate_count=len(exact_timings_ms),
        exact_predicate_p95_ms=p95_ms,
        preview_ms=(time.perf_counter() - preview_started) * 1000.0,
        planned_mutation_count=mutation_count,
        estimated_history_bytes=(512 + mutation_count * 768 if mutation_count else 0),
    )

    return SelectionAreaMembershipPreview(
        area_id=area.id,
        reason=str(reason or "preview_area"),
        element_changes=tuple(element_changes),
        feature_changes=tuple(feature_changes),
        blocking_issues=tuple(blocking_issues),
        exclusions=tuple(exclusions),
        invalidations=(
            ("tree", "module_export", "agent_handoff") if has_changes else ()
        ),
        project_signature=project_signature,
        relation_revision=relation_revision,
        policy_signature=policy_signature,
        geometry_revision=area.geometry_v1.geometry_revision,
        metrics=metrics,
    )


def apply_membership_preview(
    service: SelectionAreaService,
    preview: SelectionAreaMembershipPreview,
    *,
    reason: str = "",
) -> SelectionAreaMembershipReport:
    """Apply one frozen plan atomically after whole-plan preflight."""

    if not isinstance(preview, SelectionAreaMembershipPreview):
        raise TypeError("Selection area membership apply requires a preview.")
    area_id = str(preview.area_id or "")
    report = SelectionAreaMembershipReport(
        area_id=area_id,
        reason=str(reason or preview.reason or "apply_membership_preview"),
    )
    area = service.elements_map.get(area_id)
    if not is_structural_selection_area(area):
        report.skipped.append(
            {"kind": "area", "id": area_id, "reason": "not_selection_area"}
        )
        return report
    if preview.blocking_issues:
        raise RuntimeError("Selection Area membership preview has blocking issues.")
    current_policy_payload = dict(getattr(area, "properties", {}) or {}).get(
        "selection_area",
        {},
    )
    current_policy_signature = hashlib.sha256(
        repr(current_policy_payload).encode("utf-8")
    ).hexdigest()
    relation_service = service._relation_service()
    if (
        preview.project_signature != service._membership_state_signature(area.id)
        or preview.relation_revision != relation_service.revision
        or preview.policy_signature != current_policy_signature
        or preview.geometry_revision != area.geometry_v1.geometry_revision
    ):
        raise RuntimeError(
            "Selection Area membership preview is stale; build it again before apply."
        )

    report.skipped.extend(
        {"kind": kind, "id": subject_id, "reason": exclusion_reason}
        for kind, subject_id, exclusion_reason in preview.exclusions
    )
    preflight_started = time.perf_counter()
    hierarchy_preflight = relation_service.preflight_hierarchy_changes(
        preview.element_changes,
        expected_revision=preview.relation_revision,
        operation="apply_selection_area_membership_preview",
    )
    if not hierarchy_preflight.ok:
        raise RuntimeError(
            "Selection Area hierarchy preflight failed: " f"{hierarchy_preflight.code}."
        )

    feature_refs: list[tuple[str, str]] = []
    for feature_id, previous_owner_id, target_owner_id in preview.feature_changes:
        feature = service.features_map.get(feature_id)
        if not isinstance(feature, ImagePrimitiveFeature):
            raise RuntimeError(f"Selection Area feature is missing: {feature_id}.")
        if str(feature.owner_element_id or "") != previous_owner_id:
            raise RuntimeError("Selection Area feature owner changed after preview.")
        if is_membership_locked(feature):
            raise RuntimeError("Selection Area feature became membership-locked.")
        if previous_owner_id and previous_owner_id != target_owner_id:
            if service._feature_owner_assignment(feature) != "auto":
                raise RuntimeError(
                    "Selection Area cannot replace a manual feature owner."
                )
        if target_owner_id and target_owner_id not in service.elements_map:
            raise RuntimeError("Selection Area target feature owner is missing.")
        feature_refs.append(("feature", feature.id))
    if feature_refs and not service._allowed(
        feature_refs,
        "apply_selection_area_membership_preview",
    ):
        raise RuntimeError("Selection Area feature mutation preflight was blocked.")
    preflight_ms = (time.perf_counter() - preflight_started) * 1000.0

    apply_started = time.perf_counter()
    snapshot = service._capture_membership_state(preview)
    try:
        applied_edges = relation_service.apply_hierarchy_changes(
            hierarchy_preflight,
            description="selection area auto-membership",
            properties={"source": "selection_area_auto_collect"},
        )
        if applied_edges is None:
            raise RuntimeError("Selection Area hierarchy apply failed.")

        for child_id, _previous_parent_id, target_parent_id in preview.element_changes:
            if target_parent_id:
                report.attached_element_ids.append(child_id)

        for feature_id, _previous_owner_id, target_owner_id in preview.feature_changes:
            feature = service.features_map[feature_id]
            feature.owner_element_id = target_owner_id
            service._set_feature_owner_assignment(
                feature,
                "auto" if target_owner_id else "",
            )
            feature.touch()
            if target_owner_id:
                report.attached_feature_ids.append(feature.id)
    except Exception:
        service._restore_membership_state(snapshot)
        logger.exception("SelectionAreaService: atomic membership apply rolled back.")
        raise

    service._stale_area_ids.discard(area.id)
    report.metrics = SelectionAreaMembershipApplyMetrics(
        mutation_count=(len(preview.element_changes) + len(preview.feature_changes)),
        preflight_ms=preflight_ms,
        apply_ms=(time.perf_counter() - apply_started) * 1000.0,
        estimated_history_bytes=preview.metrics.estimated_history_bytes,
    )
    return report
