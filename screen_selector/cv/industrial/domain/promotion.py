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

from .markup import IndustrialMarkupRef
from .review import IndustrialReviewDecision


INDUSTRIAL_REGION_FEATURE_TYPE_IDS = frozenset(
    {"DEFECT", "MEASUREMENT_ZONE", "TOLERANCE_REGION"}
)


def industrial_canonical_target_kind(type_id: object) -> str:
    return (
        "feature"
        if str(type_id or "").strip() in INDUSTRIAL_REGION_FEATURE_TYPE_IDS
        else "element"
    )


_INDUSTRIAL_CANDIDATE_TO_MARKUP_CONFIG = CandidateToMarkupConfig(
    cv_mode="industrial",
    schema_version="industrial-markup-promotion.v2",
    source_property="industrial_markup_promotion",
    element_id_prefix="industrial",
    default_name_prefix="Industrial",
    allowed_geometry_spaces=("current_px", "image_px", "frame_px", "roi_px"),
    required_match_fields=("run_id", "markup_candidate_id"),
    optional_match_fields=(),
    ref_property_keys=(
        "run_id",
        "action_id",
        "frame_id",
        "source_artifact_key",
    ),
    review_property_keys=("artifact_ref",),
    label_property_keys=("label",),
    set_polygon_geometry_type=False,
    region_feature_type_ids=tuple(sorted(INDUSTRIAL_REGION_FEATURE_TYPE_IDS)),
    error_prefix="Industrial canonical markup apply",
)


@dataclass(frozen=True)
class IndustrialMarkupPromotion:
    target: ScreenElement | ImagePrimitiveFeature
    source_ref: IndustrialMarkupRef
    review_decision: IndustrialReviewDecision
    operation: str = "create"
    expected_target_revision: str = ""

    @property
    def target_kind(self) -> str:
        return "feature" if isinstance(self.target, ImagePrimitiveFeature) else "element"

    @property
    def element(self) -> ScreenElement:
        if not isinstance(self.target, ScreenElement):
            raise TypeError("Industrial canonical markup target is not an element.")
        return self.target

    @property
    def feature(self) -> ImagePrimitiveFeature:
        if not isinstance(self.target, ImagePrimitiveFeature):
            raise TypeError("Industrial canonical markup target is not a feature.")
        return self.target

    def to_project_patch(self) -> dict[str, Any]:
        return CandidateToMarkupPatch(
            target=self.target,
            source_ref=self.source_ref,
            review_decision=self.review_decision,
            config=_INDUSTRIAL_CANDIDATE_TO_MARKUP_CONFIG,
            operation=self.operation,
            expected_target_revision=self.expected_target_revision,
        ).to_project_patch()


def promote_industrial_markup_ref_to_canonical_markup(
    ref: IndustrialMarkupRef,
    decision: IndustrialReviewDecision,
    *,
    target_ref: str = "",
    name: str = "",
    operation: str = "create",
    expected_target_revision: str = "",
) -> IndustrialMarkupPromotion:
    if not isinstance(ref, IndustrialMarkupRef):
        raise TypeError(
            "Industrial canonical markup apply requires an IndustrialMarkupRef."
        )
    if not isinstance(decision, IndustrialReviewDecision):
        raise TypeError(
            "Industrial canonical markup apply requires an IndustrialReviewDecision."
        )
    if decision.region_correction is not None and decision.edited_geometry is None:
        raise ValueError(
            "Corrected Industrial mask promotion requires explicit Geometry V1 "
            "vectorization in edited_geometry."
        )
    canonical_patch = build_candidate_to_markup_patch(
        ref,
        decision,
        config=_INDUSTRIAL_CANDIDATE_TO_MARKUP_CONFIG,
        target_ref=target_ref,
        name=name,
        operation=operation,
        expected_target_revision=expected_target_revision,
    )
    return IndustrialMarkupPromotion(
        target=canonical_patch.target,
        source_ref=ref,
        review_decision=decision,
        operation=canonical_patch.operation,
        expected_target_revision=canonical_patch.expected_target_revision,
    )
