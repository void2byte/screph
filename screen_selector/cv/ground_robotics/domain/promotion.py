from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from screen_selector.cv.candidate_to_markup import (
    CandidateToMarkupPatch,
    CandidateToMarkupConfig,
    build_candidate_to_markup_element,
)
from screen_selector.selector.domain.models import ScreenElement

from .markup import GroundRoboticsMarkupRef
from .review import GroundRoboticsReviewDecision


_GROUND_ROBOTICS_CANDIDATE_TO_MARKUP_CONFIG = CandidateToMarkupConfig(
    cv_mode="ground_robotics",
    schema_version="ground-robotics-markup-promotion.v1",
    source_property="ground_robotics_markup_promotion",
    element_id_prefix="ground_robotics",
    default_name_prefix="Ground robotics",
    allowed_geometry_spaces=("frame_px", "image_px", "map_px", "roi_px"),
    required_match_fields=("source_id", "markup_candidate_id"),
    optional_match_fields=(),
    ref_property_keys=(
        "source_id",
        "frame_id",
        "map_region_id",
        "source_artifact_key",
    ),
    review_property_keys=("artifact_ref",),
    label_property_keys=("label",),
    allow_point_geometry=True,
    set_polygon_geometry_type=True,
    error_prefix="Ground robotics markup promotion",
)


@dataclass(frozen=True)
class GroundRoboticsMarkupPromotion:
    element: ScreenElement
    source_ref: GroundRoboticsMarkupRef
    review_decision: GroundRoboticsReviewDecision

    def to_project_patch(self) -> dict[str, Any]:
        return CandidateToMarkupPatch(
            target=self.element,
            source_ref=self.source_ref,
            review_decision=self.review_decision,
            config=_GROUND_ROBOTICS_CANDIDATE_TO_MARKUP_CONFIG,
        ).to_project_patch()


def promote_ground_robotics_markup_ref_to_screen_element(
    ref: GroundRoboticsMarkupRef,
    decision: GroundRoboticsReviewDecision,
    *,
    element_id: str = "",
    name: str = "",
) -> GroundRoboticsMarkupPromotion:
    if not isinstance(ref, GroundRoboticsMarkupRef):
        raise TypeError(
            "Ground robotics markup promotion requires a GroundRoboticsMarkupRef."
        )
    if not isinstance(decision, GroundRoboticsReviewDecision):
        raise TypeError(
            "Ground robotics markup promotion requires a "
            "GroundRoboticsReviewDecision."
        )
    element = build_candidate_to_markup_element(
        ref,
        decision,
        config=_GROUND_ROBOTICS_CANDIDATE_TO_MARKUP_CONFIG,
        element_id=element_id,
        name=name,
    )
    return GroundRoboticsMarkupPromotion(
        element=element,
        source_ref=ref,
        review_decision=decision,
    )
