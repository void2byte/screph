import pytest

from screen_selector.cv.review_targets import (
    build_review_target,
    enrich_metadata_with_review_target,
    normalize_review_target_payload,
    review_targets_selected_artifacts,
)


def test_review_target_prefers_markup_ref_over_candidate_and_artifact():
    target = build_review_target(
        element_id="element_1",
        markup_candidate_id="candidate_1",
        artifact_ref="artifacts/detections.jsonl",
        run_ref="runs/run_1/run.json",
    )

    assert target.to_dict() == {
        "target_kind": "markup_ref",
        "target_ref": "element_1",
        "target_priority": 0,
        "markup_ref_kind": "element_id",
        "artifact_ref": "artifacts/detections.jsonl",
        "run_ref": "runs/run_1/run.json",
    }


def test_review_target_uses_markup_candidate_before_artifact_ref():
    target = build_review_target(
        markup_candidate_id="candidate_1",
        artifact_ref="artifacts/detections.jsonl",
    )

    assert target.target_kind == "markup_candidate_ref"
    assert target.target_ref == "candidate_1"
    assert target.artifact_ref == "artifacts/detections.jsonl"


def test_review_target_enrichment_rejects_downgrade_from_existing_higher_priority():
    with pytest.raises(ValueError, match="higher priority"):
        enrich_metadata_with_review_target(
            {
                "review_target": {
                    "target_kind": "markup_ref",
                    "target_ref": "element_1",
                    "target_priority": 0,
                    "markup_ref_kind": "element_id",
                }
            },
            markup_candidate_id="candidate_1",
            artifact_ref="artifacts/detections.jsonl",
        )


def test_review_target_selected_artifacts_accepts_candidate_when_markup_refs_exported():
    assert review_targets_selected_artifacts(
        {
            "target_kind": "markup_candidate_ref",
            "target_ref": "candidate_1",
            "target_priority": 1,
            "artifact_ref": "artifacts/detections.jsonl",
        },
        artifact_refs={"artifacts/markup_refs.json"},
        has_markup_refs_artifact=True,
    )


def test_review_target_normalization_rejects_missing_target_ref():
    with pytest.raises(ValueError, match="target_ref is required"):
        normalize_review_target_payload(
            {
                "target_kind": "markup_candidate_ref",
                "target_priority": 1,
            }
        )


def test_review_target_normalization_rejects_wrong_priority():
    with pytest.raises(ValueError, match="target_priority must be 1"):
        normalize_review_target_payload(
            {
                "target_kind": "markup_candidate_ref",
                "target_ref": "candidate_1",
                "target_priority": 2,
            }
        )


def test_review_target_normalization_makes_artifact_only_ref_explicit():
    assert normalize_review_target_payload(
        {
            "target_kind": "artifact_ref",
            "target_ref": "artifacts/report.json",
            "target_priority": 2,
        }
    ) == {
        "target_kind": "artifact_ref",
        "target_ref": "artifacts/report.json",
        "target_priority": 2,
        "artifact_ref": "artifacts/report.json",
    }


def test_review_target_normalization_rejects_conflicting_artifact_ref():
    with pytest.raises(ValueError, match="artifact_ref must match target_ref"):
        normalize_review_target_payload(
            {
                "target_kind": "artifact_ref",
                "target_ref": "artifacts/report.json",
                "target_priority": 2,
                "artifact_ref": "artifacts/other.json",
            }
        )


def test_review_target_enrichment_rejects_malformed_existing_target():
    with pytest.raises(ValueError, match="target_priority must be an integer"):
        enrich_metadata_with_review_target(
            {
                "review_target": {
                    "target_kind": "markup_candidate_ref",
                    "target_ref": "candidate_1",
                    "target_priority": "bad",
                }
            },
            markup_candidate_id="candidate_1",
        )
