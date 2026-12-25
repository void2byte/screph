import pytest

from screen_selector.cv.ground_robotics.domain.markup import (
    GroundRoboticsMarkupRefPackage,
    map_ground_robotics_evidence_to_markup_refs,
)
from screen_selector.cv.ground_robotics.domain.promotion import (
    promote_ground_robotics_markup_ref_to_screen_element,
)
from screen_selector.cv.ground_robotics.domain.review import (
    GroundRoboticsReviewDecision,
)


def test_ground_robotics_evidence_maps_to_mode_markup_refs():
    package = map_ground_robotics_evidence_to_markup_refs(
        {
            "obstacles": [
                {
                    "obstacle_id": "obs_001",
                    "frame_id": "frame_1",
                    "bbox": {"x": 10, "y": 12, "w": 20, "h": 14},
                    "risk": "collision",
                }
            ],
            "traversable_areas": [
                {
                    "region_id": "trav_001",
                    "geometry": {
                        "type": "polygon",
                        "space": "map_px",
                        "points": [[0, 0], [10, 0], [10, 10]],
                    },
                }
            ],
            "landmarks": [{"id": "lm_001", "geometry": {"type": "point", "x": 3, "y": 4}}],
        },
        source_id="robot_run_1",
        artifact_refs={
            "obstacles": "artifacts/obstacles.jsonl",
            "traversable_areas": "artifacts/traversable_areas.jsonl",
            "landmarks": "artifacts/landmarks.jsonl",
        },
    )

    payload = package.to_dict()

    assert payload["schema_version"] == "ground-robotics-markup-refs.v1"
    assert payload["cv_mode"] == "ground_robotics"
    assert payload["type_catalog_id"] == "ground_robotics"
    assert payload["summary"]["by_evidence_kind"] == {
        "obstacle": 1,
        "traversable_area": 1,
        "landmark": 1,
    }
    obstacle = next(item for item in payload["refs"] if item["evidence_kind"] == "obstacle")
    assert obstacle["type_namespace"] == "screph.ground_robotics"
    assert obstacle["type_id"] == "OBSTACLE"
    assert obstacle["source_artifact_ref"] == "artifacts/obstacles.jsonl"
    assert obstacle["geometry"]["bbox"]["width"] == 20.0


def test_ground_robotics_markup_refs_roundtrip_and_reject_wrong_mode():
    package = map_ground_robotics_evidence_to_markup_refs(
        {"hazards": [{"hazard_id": "haz_001"}]},
        source_id="robot_run_2",
    )
    payload = package.to_dict()

    loaded = GroundRoboticsMarkupRefPackage.from_dict(payload)
    assert loaded.to_dict() == payload

    payload["cv_mode"] = "uav"
    with pytest.raises(ValueError, match="cv_mode must be ground_robotics"):
        GroundRoboticsMarkupRefPackage.from_dict(payload)


def test_ground_robotics_markup_promotion_creates_screen_element_from_obstacle():
    package = map_ground_robotics_evidence_to_markup_refs(
        {
            "obstacles": [
                {
                    "obstacle_id": "obs_002",
                    "frame_id": "frame_2",
                    "bbox": {"x": 15, "y": 17, "w": 21, "h": 23},
                    "risk": "collision",
                }
            ]
        },
        source_id="robot_run_promote",
        artifact_refs={"obstacles": "artifacts/obstacles.jsonl"},
    )
    ref = package.refs[0]
    decision = GroundRoboticsReviewDecision(
        decision_id="review_ground_promote",
        source_id="robot_run_promote",
        artifact_ref=ref.source_artifact_ref,
        markup_candidate_id=ref.markup_candidate_id,
        decision="accepted",
        notes="Confirmed obstacle.",
    )

    promotion = promote_ground_robotics_markup_ref_to_screen_element(ref, decision)
    element = promotion.element
    patch = promotion.to_project_patch()

    assert element.id.startswith("ground_robotics_ground_robotics_robot_run_promote")
    assert element.x1 == 15
    assert element.y1 == 17
    assert element.width == 21
    assert element.height == 23
    assert element.description_human == "Confirmed obstacle."
    assert element.type_namespace == "screph.ground_robotics"
    assert element.type_catalog_id == "ground_robotics"
    assert element.type_id == "OBSTACLE"
    assert element.properties["source"] == "ground_robotics_markup_promotion"
    assert element.properties["markup_candidate_id"] == ref.markup_candidate_id
    assert element.properties["review"]["decision_id"] == "review_ground_promote"
    assert patch["schema_version"] == "ground-robotics-markup-promotion.v1"
    assert patch["apply_contract_schema_version"] == (
        "screph-canonical-markup-apply-plan.v2"
    )
    assert patch["cv_mode"] == "ground_robotics"
    assert "gui_elements" not in patch
    element = patch["operations"][0]["payload"]
    assert element["type_catalog_id"] == "ground_robotics"
    assert element["type_id"] == "OBSTACLE"


def test_ground_robotics_markup_promotion_preserves_polygon_geometry():
    package = map_ground_robotics_evidence_to_markup_refs(
        {
            "traversable_areas": [
                {
                    "region_id": "trav_002",
                    "geometry": {
                        "type": "polygon",
                        "space": "map_px",
                        "points": [[0, 0], [20, 0], [20, 12], [0, 12]],
                    },
                }
            ]
        },
        source_id="robot_run_polygon",
        artifact_refs={"traversable_areas": "artifacts/traversable_areas.jsonl"},
    )
    ref = package.refs[0]
    decision = GroundRoboticsReviewDecision(
        decision_id="review_ground_polygon",
        source_id="robot_run_polygon",
        artifact_ref=ref.source_artifact_ref,
        markup_candidate_id=ref.markup_candidate_id,
        decision="accepted",
    )

    promotion = promote_ground_robotics_markup_ref_to_screen_element(ref, decision)

    assert promotion.element.type_id == "TRAVERSABLE_AREA"
    assert promotion.element.x1 == 0
    assert promotion.element.y1 == 0
    assert promotion.element.width == 20
    assert promotion.element.height == 12
    assert getattr(promotion.element, "geometry_type") == "polygon"
    assert getattr(promotion.element, "geometry_data") == [
        [0, 0],
        [20, 0],
        [20, 12],
        [0, 12],
    ]


def test_ground_robotics_markup_promotion_rejects_unaccepted_review():
    package = map_ground_robotics_evidence_to_markup_refs(
        {"hazards": [{"hazard_id": "haz_002", "bbox": {"x": 1, "y": 2, "w": 3, "h": 4}}]},
        source_id="robot_run_rejected",
    )
    ref = package.refs[0]
    decision = GroundRoboticsReviewDecision(
        decision_id="review_ground_rejected",
        source_id="robot_run_rejected",
        artifact_ref=ref.source_artifact_ref or "artifacts/hazards.jsonl",
        markup_candidate_id=ref.markup_candidate_id,
        decision="rejected",
    )

    with pytest.raises(ValueError, match="accepted review"):
        promote_ground_robotics_markup_ref_to_screen_element(ref, decision)
