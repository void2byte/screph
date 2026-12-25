from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from screen_selector.cv.candidate_to_markup import (
    CandidateToMarkupConfig,
    CandidateToMarkupPatch,
    build_candidate_to_markup_patch,
)
from screen_selector.selector.domain.features import ImagePrimitiveFeature
from screen_selector.selector.domain.models import ScreenElement

from .markup import UavMarkupRef
from .review import UavReviewDecision


UAV_REGION_FEATURE_TYPE_IDS = frozenset({"AOI", "TILE", "CHANGE_REGION"})


def uav_canonical_target_kind(type_id: object) -> str:
    return (
        "feature"
        if str(type_id or "").strip() in UAV_REGION_FEATURE_TYPE_IDS
        else "element"
    )


_UAV_CANDIDATE_TO_MARKUP_CONFIG = CandidateToMarkupConfig(
    cv_mode="uav",
    schema_version="uav-markup-promotion.v2",
    source_property="uav_markup_promotion",
    element_id_prefix="uav",
    default_name_prefix="UAV",
    allowed_geometry_spaces=("image_px", "frame_px", "roi_px"),
    required_match_fields=("run_id", "markup_candidate_id"),
    optional_match_fields=("type_catalog_id", "type_id", "type_namespace"),
    ref_property_keys=(
        "run_id",
        "action_id",
        "frame_id",
        "source_artifact_key",
    ),
    review_property_keys=("artifact_ref", "target_ref"),
    label_property_keys=("class_label", "label"),
    set_polygon_geometry_type=True,
    min_polygon_points=3,
    region_feature_type_ids=tuple(sorted(UAV_REGION_FEATURE_TYPE_IDS)),
    error_prefix="UAV canonical markup apply",
)


@dataclass(frozen=True)
class UavMarkupPromotion:
    target: ScreenElement | ImagePrimitiveFeature
    source_ref: UavMarkupRef
    review_decision: UavReviewDecision
    operation: str = "create"
    expected_target_revision: str = ""

    @property
    def target_kind(self) -> str:
        if isinstance(self.target, ImagePrimitiveFeature):
            return "feature"
        return "element"

    @property
    def element(self) -> ScreenElement:
        if not isinstance(self.target, ScreenElement):
            raise TypeError("UAV canonical markup target is not an element.")
        return self.target

    @property
    def feature(self) -> ImagePrimitiveFeature:
        if not isinstance(self.target, ImagePrimitiveFeature):
            raise TypeError("UAV canonical markup target is not a feature.")
        return self.target

    def to_project_patch(self) -> dict[str, Any]:
        return CandidateToMarkupPatch(
            target=self.target,
            source_ref=self.source_ref,
            review_decision=self.review_decision,
            config=_UAV_CANDIDATE_TO_MARKUP_CONFIG,
            operation=self.operation,
            expected_target_revision=self.expected_target_revision,
        ).to_project_patch()


def promote_uav_markup_ref_to_canonical_markup(
    ref: UavMarkupRef,
    decision: UavReviewDecision,
    *,
    target_ref: str = "",
    name: str = "",
    operation: str = "create",
    expected_target_revision: str = "",
) -> UavMarkupPromotion:
    if not isinstance(ref, UavMarkupRef):
        raise TypeError("UAV canonical markup apply requires a UavMarkupRef.")
    if not isinstance(decision, UavReviewDecision):
        raise TypeError("UAV canonical markup apply requires a UavReviewDecision.")
    if ref.type_id == "TRACK_GROUP":
        raise ValueError(
            "UAV TRACK_GROUP promotion was removed; project an accepted "
            "TemporalTrack through the UAV temporal-track contract."
        )
    canonical_patch = build_candidate_to_markup_patch(
        ref,
        decision,
        config=_UAV_CANDIDATE_TO_MARKUP_CONFIG,
        target_ref=target_ref,
        name=name,
        operation=operation,
        expected_target_revision=expected_target_revision,
    )
    return UavMarkupPromotion(
        target=canonical_patch.target,
        source_ref=ref,
        review_decision=decision,
        operation=canonical_patch.operation,
        expected_target_revision=canonical_patch.expected_target_revision,
    )
