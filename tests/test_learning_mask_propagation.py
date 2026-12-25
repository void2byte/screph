from __future__ import annotations

import numpy as np
import cv2

from learning_data import BinaryInstanceMask, list_segmentation_proposal_sets
from learning_workspace.coordinator import LearningWorkspaceCoordinator
from project_core import ArtifactStore
from training_experiments.mask_propagation import (
    MASK_PROPAGATION_MODEL_ID,
    MASK_PROPAGATION_PARAMETERS,
    MASK_PROPAGATION_PROVIDER_REF,
    MINIMUM_PROPAGATION_CHAIN_CONFIDENCE,
    MINIMUM_PROPAGATION_STEP_CONFIDENCE,
    MaskPropagationStepResult,
    mask_propagation_model_manifest,
    propagate_mask_step,
)
from vision.cv_algorithms import dense_motion


def test_farneback_mask_projection_uses_backward_remap_and_flow_consistency(
    monkeypatch,
) -> None:
    source = np.zeros((8, 12), dtype=np.uint8)
    target = np.zeros_like(source)
    source_mask = np.zeros_like(source)
    source_mask[2:5, 2:5] = 1
    forward = np.zeros((8, 12, 2), dtype=np.float32)
    forward[..., 0] = 2.0
    backward = np.zeros((8, 12, 2), dtype=np.float32)
    backward[..., 0] = -2.0
    returned = iter((forward, backward))
    monkeypatch.setattr(
        dense_motion,
        "compute_farneback_dense_flow",
        lambda *_args, **_kwargs: next(returned),
    )

    result = dense_motion.propagate_binary_mask_farneback(
        source,
        target,
        source_mask,
    )

    assert result.mask is not None
    assert np.array_equal(result.mask[2:5, 4:7], np.ones((3, 3), dtype=bool))
    assert not np.any(result.mask[:, :4])
    assert result.source_area == result.target_area == 9
    assert result.forward_backward_consistency == 1.0
    assert result.valid_mapping_ratio == 1.0
    assert result.step_confidence == 1.0


def test_real_opencv_step_tracks_a_small_textured_translation(tmp_path) -> None:
    random = np.random.default_rng(42)
    source = random.integers(0, 256, size=(64, 80), dtype=np.uint8)
    target = cv2.warpAffine(
        source,
        np.asarray(((1.0, 0.0, 3.0), (0.0, 1.0, 2.0)), dtype=np.float32),
        (80, 64),
        flags=cv2.INTER_NEAREST,
        borderMode=cv2.BORDER_CONSTANT,
    )
    source_path = tmp_path / "source.png"
    target_path = tmp_path / "target.png"
    source_path.write_bytes(cv2.imencode(".png", source)[1].tobytes())
    target_path.write_bytes(cv2.imencode(".png", target)[1].tobytes())
    mask = BinaryInstanceMask.from_foreground_indices(
        width=80,
        height=64,
        indices=(y * 80 + x for y in range(20, 40) for x in range(24, 46)),
    )

    result = propagate_mask_step(source_path, target_path, mask)

    assert result.mask is not None
    predicted = set(result.mask.foreground_indices())
    expected = {y * 80 + x for y in range(22, 42) for x in range(27, 49)}
    intersection = len(predicted & expected)
    union = len(predicted | expected)
    assert intersection / union > 0.85
    assert result.step_confidence > 0.8


def test_propagation_batch_keeps_completed_proposal_and_stops_lost_chain(
    tmp_path,
    monkeypatch,
) -> None:
    artifacts = ArtifactStore(tmp_path / "artifacts")
    manifest = artifacts.write_json(
        "models/algorithms/test/manifest.json",
        mask_propagation_model_manifest(),
        producer="test.mask_propagation",
    )
    mask = BinaryInstanceMask.from_foreground_indices(
        width=4,
        height=4,
        indices=(5, 6, 9, 10),
    )

    def frame(sample_id: str, ordinal: int) -> dict[str, object]:
        return {
            "sample_id": sample_id,
            "artifact_ref": f"datasets/test/{sample_id}.png",
            "content_sha256": "sha256:" + f"{ordinal + 1:064x}",
            "width": 4,
            "height": 4,
            "image_path": str(tmp_path / f"{sample_id}.png"),
            "entry_id": f"capture-frame:{ordinal}",
            "sequence_index": ordinal,
            "source_frame_ordinal": ordinal,
            "timeline_frame_index": ordinal,
            "source_frame_ref": {
                "asset_id": "asset:test",
                "asset_revision_id": "asset-revision:test",
                "source_frame_ordinal": ordinal,
            },
            "existing_signatures": [],
        }

    keyframe = frame("sample:keyframe", 0)
    target_one = frame("sample:one", 1)
    target_two = frame("sample:two", 2)
    results = iter(
        (
            MaskPropagationStepResult(
                mask=mask,
                step_confidence=0.9,
                forward_backward_consistency=0.95,
                valid_mapping_ratio=1.0,
                area_ratio=1.0,
                source_area=mask.area,
                target_area=mask.area,
                latency_ms=1.0,
                opencv_version="test",
            ),
            MaskPropagationStepResult(
                mask=mask,
                step_confidence=0.1,
                forward_backward_consistency=0.1,
                valid_mapping_ratio=1.0,
                area_ratio=1.0,
                source_area=mask.area,
                target_area=mask.area,
                latency_ms=1.0,
                opencv_version="test",
            ),
        )
    )
    monkeypatch.setattr(
        "learning_workspace.workflows.mask_propagation_jobs.propagate_mask_step",
        lambda *_args, **_kwargs: next(results),
    )
    progress = []
    batch = LearningWorkspaceCoordinator._mask_propagation_batch_job(
        {
            "draft_id": "dataset:propagation-batch",
            "draft_revision": 7,
            "artifact_root": str(artifacts.root_dir),
            "propagation_run_id": "mask-propagation:test",
            "proposal_track_id": "proposal-track:test",
            "model_id": MASK_PROPAGATION_MODEL_ID,
            "model_manifest_ref": manifest.artifact_ref,
            "model_manifest_digest": manifest.content_sha256,
            "provider_ref": MASK_PROPAGATION_PROVIDER_REF,
            "parameters": dict(MASK_PROPAGATION_PARAMETERS),
            "minimum_step_confidence": MINIMUM_PROPAGATION_STEP_CONFIDENCE,
            "minimum_chain_confidence": MINIMUM_PROPAGATION_CHAIN_CONFIDENCE,
            "evidence_ref": "datasets/test/evidence.json",
            "evidence_digest": "sha256:" + "f" * 64,
            "split_group_id": "source-group:test",
            "timeline_id": "timeline:test",
            "timeline_revision": 1,
            "keyframe": keyframe,
            "keyframe_instance_id": "instance:keyframe",
            "keyframe_mask_revision": 1,
            "keyframe_mask_digest": "sha256:" + "e" * 64,
            "keyframe_mask": mask,
            "class_id": "class:defect",
            "chains": [
                {
                    "direction": "next",
                    "targets": [target_one, target_two],
                }
            ],
            "total": 2,
        },
        type("Token", (), {"checkpoint": staticmethod(lambda: None)})(),
        lambda *values: progress.append(values),
    )

    assert batch["processed_count"] == 2
    assert batch["proposal_count"] == 1
    assert len(batch["stops"]) == 1
    assert batch["stops"][0]["reason"] == "low_step_confidence"
    assert [values[:3] for values in progress] == [(1, 2, 1), (2, 2, 1)]
    saved = list_segmentation_proposal_sets(
        artifacts,
        draft_id="dataset:propagation-batch",
    )
    assert len(saved) == 1
    assert saved[0].parameters["proposal_track_id"] == "proposal-track:test"
