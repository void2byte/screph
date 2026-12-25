from __future__ import annotations

from pathlib import Path

import pytest

from learning_data import (
    BinaryInstanceMask,
    NewSegmentationProposal,
    SegmentationProposalDecision,
    SegmentationProposalDecisionKind,
    correct_segmentation_proposal_decisions,
    create_segmentation_proposal_set,
    list_segmentation_proposal_sets,
    load_segmentation_proposal_decisions,
    load_segmentation_proposal_set,
    record_segmentation_proposal_decisions,
)
from project_core import ArtifactStore


def _mask(*indices: int) -> BinaryInstanceMask:
    return BinaryInstanceMask.from_foreground_indices(
        width=6,
        height=4,
        indices=indices,
    )


def _create_set(artifacts: ArtifactStore, model_ref: str, model_digest: str):
    return create_segmentation_proposal_set(
        artifacts,
        draft_id="dataset:proposal-demo",
        draft_revision=7,
        sample_inputs=(
            {
                "sample_id": "sample:one",
                "artifact_ref": "datasets/media/one.png",
                "content_sha256": f"sha256:{1:064x}",
                "width": 6,
                "height": 4,
            },
        ),
        model_id="model:segmentation-demo",
        model_manifest_ref=model_ref,
        model_manifest_digest=model_digest,
        provider_ref="torchvision.maskrcnn-resnet50-fpn.v2",
        parameters={"scope": "current_sample", "mask_threshold": 0.5},
        proposals=(
            NewSegmentationProposal(
                "sample:one",
                "class:defect",
                0.91,
                _mask(1, 2, 7, 8),
            ),
            NewSegmentationProposal(
                "sample:one",
                "class:defect",
                0.42,
                _mask(16, 17, 22, 23),
            ),
        ),
    )


def test_proposal_set_keeps_exact_masks_and_new_runs_do_not_overwrite(
    tmp_path: Path,
) -> None:
    artifacts = ArtifactStore(tmp_path / "artifacts")
    model = artifacts.write_json(
        "models/promoted/demo/manifest.json",
        {"format": "test.promoted-model", "model_id": "model:segmentation-demo"},
        producer="test.learning_segmentation_proposals",
    )

    first = _create_set(artifacts, model.artifact_ref, model.content_sha256)
    second = _create_set(artifacts, model.artifact_ref, model.content_sha256)

    assert first.proposal_set_id != second.proposal_set_id
    assert first.manifest_ref != second.manifest_ref
    assert first.proposals[0].proposal_id == second.proposals[0].proposal_id
    assert first.proposals[0].source_ref != second.proposals[0].source_ref
    restored = BinaryInstanceMask.from_bytes(
        artifacts.read_bytes(first.proposals[0].mask_ref)
    )
    assert restored == _mask(1, 2, 7, 8)
    manifest = artifacts.load_json(first.manifest_ref)
    assert manifest["draft_revision"] == 7
    assert manifest["input_digest"] == first.input_digest
    assert manifest["proposals"][0]["mask_digest"] == first.proposals[0].mask_digest


def test_proposal_decisions_are_immutable_and_resolved_per_object(
    tmp_path: Path,
) -> None:
    artifacts = ArtifactStore(tmp_path / "artifacts")
    model = artifacts.write_json(
        "models/promoted/demo/manifest.json",
        {"format": "test.promoted-model", "model_id": "model:segmentation-demo"},
        producer="test.learning_segmentation_proposals",
    )
    proposal_set = _create_set(
        artifacts,
        model.artifact_ref,
        model.content_sha256,
    )
    first_id, second_id = (item.proposal_id for item in proposal_set.proposals)

    accepted = record_segmentation_proposal_decisions(
        artifacts,
        proposal_set,
        (
            SegmentationProposalDecision(
                first_id,
                SegmentationProposalDecisionKind.ACCEPT,
            ),
        ),
    )
    deferred = record_segmentation_proposal_decisions(
        artifacts,
        proposal_set,
        (
            SegmentationProposalDecision(
                second_id,
                SegmentationProposalDecisionKind.UNSURE,
            ),
        ),
    )

    first_head = artifacts.load_json(accepted.head_ref)
    final_head = artifacts.load_json(deferred.head_ref)
    assert accepted.head_ref == deferred.head_ref
    assert first_head["revision"] == 2
    assert final_head["revision"] == 2
    assert final_head["previous_digest"] == accepted.head_digest
    assert final_head["decisions"][first_id]["decision"] == "accept"
    assert final_head["decisions"][second_id]["decision"] == "unsure"
    with pytest.raises(ValueError, match="already has a decision"):
        record_segmentation_proposal_decisions(
            artifacts,
            proposal_set,
            (
                SegmentationProposalDecision(
                    first_id,
                    SegmentationProposalDecisionKind.REJECT,
                ),
            ),
        )

    completed = record_segmentation_proposal_decisions(
        artifacts,
        proposal_set,
        (
            SegmentationProposalDecision(
                second_id,
                SegmentationProposalDecisionKind.ACCEPT,
            ),
        ),
    )
    completed_payload = artifacts.load_json(completed.decision_ref)
    completed_head = artifacts.load_json(completed.head_ref)
    supersedes = completed_payload["decisions"][0]["supersedes"]
    assert completed_head["revision"] == 3
    assert supersedes == {
        "decision": "unsure",
        "decision_ref": deferred.decision_ref,
        "decision_digest": deferred.decision_digest,
    }
    assert completed_head["decisions"][second_id]["decision"] == "accept"
    assert completed_head["decisions"][second_id]["supersedes"] == supersedes
    assert (
        load_segmentation_proposal_decisions(
            artifacts,
            proposal_set,
        )[second_id]
        is SegmentationProposalDecisionKind.ACCEPT
    )


def test_terminal_proposal_decision_correction_keeps_immutable_lineage(
    tmp_path: Path,
) -> None:
    artifacts = ArtifactStore(tmp_path / "artifacts")
    model = artifacts.write_json(
        "models/promoted/demo/manifest.json",
        {"format": "test.promoted-model", "model_id": "model:segmentation-demo"},
        producer="test.learning_segmentation_proposals",
    )
    proposal_set = _create_set(
        artifacts,
        model.artifact_ref,
        model.content_sha256,
    )
    proposal_id = proposal_set.proposals[0].proposal_id
    initial = record_segmentation_proposal_decisions(
        artifacts,
        proposal_set,
        (
            SegmentationProposalDecision(
                proposal_id,
                SegmentationProposalDecisionKind.ACCEPT,
            ),
        ),
    )

    corrected = correct_segmentation_proposal_decisions(
        artifacts,
        proposal_set,
        (
            SegmentationProposalDecision(
                proposal_id,
                SegmentationProposalDecisionKind.REJECT,
            ),
        ),
        correction_reason="human_review",
    )

    payload = artifacts.load_json(corrected.decision_ref)
    head = artifacts.load_json(corrected.head_ref)
    assert payload["format"] == "screph.segmentation-proposal-decisions.v3"
    assert payload["decisions"] == [
        {
            "proposal_id": proposal_id,
            "decision": "reject",
            "operation": "correct_terminal",
            "supersedes": {
                "decision": "accept",
                "decision_ref": initial.decision_ref,
                "decision_digest": initial.decision_digest,
            },
            "correction_reason": "human_review",
        }
    ]
    assert head["revision"] == 2
    assert head["previous_digest"] == initial.head_digest
    assert head["decisions"][proposal_id]["operation"] == "correct_terminal"
    assert (
        load_segmentation_proposal_decisions(
            artifacts,
            proposal_set,
        )[proposal_id]
        is SegmentationProposalDecisionKind.REJECT
    )

    with pytest.raises(ValueError, match="must change accept to reject"):
        correct_segmentation_proposal_decisions(
            artifacts,
            proposal_set,
            (
                SegmentationProposalDecision(
                    proposal_id,
                    SegmentationProposalDecisionKind.REJECT,
                ),
            ),
        )


def test_proposal_sets_can_be_discovered_and_reopened_after_restart(
    tmp_path: Path,
) -> None:
    artifact_root = tmp_path / "artifacts"
    artifacts = ArtifactStore(artifact_root)
    model = artifacts.write_json(
        "models/promoted/demo/manifest.json",
        {"format": "test.promoted-model", "model_id": "model:segmentation-demo"},
        producer="test.learning_segmentation_proposals",
    )
    created = _create_set(artifacts, model.artifact_ref, model.content_sha256)
    record_segmentation_proposal_decisions(
        artifacts,
        created,
        (
            SegmentationProposalDecision(
                created.proposals[0].proposal_id,
                SegmentationProposalDecisionKind.REJECT,
            ),
        ),
    )

    reopened_artifacts = ArtifactStore(artifact_root)
    discovered = list_segmentation_proposal_sets(
        reopened_artifacts,
        draft_id="dataset:proposal-demo",
    )
    restored = load_segmentation_proposal_set(
        reopened_artifacts,
        created.manifest_ref,
        expected_digest=created.manifest_digest,
    )
    decisions = load_segmentation_proposal_decisions(
        reopened_artifacts,
        restored,
    )

    assert tuple(item.proposal_set_id for item in discovered) == (
        created.proposal_set_id,
    )
    assert restored.sample_inputs[0]["sample_id"] == "sample:one"
    assert restored.proposals == created.proposals
    assert BinaryInstanceMask.from_bytes(
        reopened_artifacts.read_bytes(restored.proposals[1].mask_ref)
    ) == _mask(16, 17, 22, 23)
    assert decisions == {
        created.proposals[0].proposal_id: SegmentationProposalDecisionKind.REJECT
    }
