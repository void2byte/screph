from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np

from learning_data import BinaryInstanceMask, list_segmentation_proposal_sets
from learning_workspace.coordinator import LearningWorkspaceCoordinator
from project_core import ArtifactStore
from training_experiments.sam2_mask_propagation import (
    SAM2_CONFIDENCE_METHOD,
    SAM2_HIERA_TINY_ASSET,
    SAM2_MASK_PROPAGATION_MODEL_ID,
    SAM2_MASK_PROPAGATION_PROVIDER_REF,
    SAM2_MASK_PROPAGATION_RESULT_FORMAT,
    sam2_mask_propagation_model_manifest,
)
from training_experiments.sam2_mask_propagation_worker import (
    stage_numeric_frame_aliases,
)
from training_experiments.sam2_video_backend import Sam2VideoBackendSession


class _FakeSam2Predictor:
    def __init__(self) -> None:
        self.seed = None
        self.reset = False

    def init_state(self, **kwargs):
        return {"video_path": kwargs["video_path"]}

    def add_new_mask(self, **kwargs) -> None:
        self.seed = (kwargs["frame_idx"], kwargs["obj_id"], kwargs["mask"])

    def propagate_in_video(
        self,
        _state,
        *,
        start_frame_idx,
        max_frame_num_to_track,
        reverse,
    ):
        direction = -1 if reverse else 1
        for offset in range(max_frame_num_to_track + 1):
            frame_index = start_frame_idx + direction * offset
            logits = np.full((1, 1, 4, 5), -2.0, dtype=np.float32)
            logits[0, 0, 1:3, 2:4] = 2.0 + offset
            yield frame_index, ["screph-selected-instance"], logits

    def reset_state(self, _state) -> None:
        self.reset = True


def _sha256(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def test_sam2_backend_reuses_official_bidirectional_predictor_contract(
    tmp_path,
) -> None:
    checkpoint = tmp_path / "checkpoint.pt"
    checkpoint.write_bytes(b"fake checkpoint")
    frames = tmp_path / "frames"
    frames.mkdir()
    fake = _FakeSam2Predictor()
    session = Sam2VideoBackendSession()
    session.open(
        {
            "config_file": "configs/sam2.1/test.yaml",
            "model_path": checkpoint,
            "device": "cpu",
        },
        predictor_builder=lambda *_args, **_kwargs: fake,
    )
    seed = np.zeros((4, 5), dtype=bool)
    seed[1:3, 1:3] = True

    observations = session.propagate_mask(
        frames,
        keyframe_index=1,
        keyframe_mask=seed,
        forward_count=2,
        reverse_count=1,
    )
    session.close()

    assert [item.frame_index for item in observations] == [0, 2, 3]
    assert all(item.mask is not None and item.mask.sum() == 4 for item in observations)
    assert all(0.88 < item.confidence < 0.99 for item in observations)
    assert fake.seed is not None and fake.seed[0] == 1
    assert fake.reset is True
    assert session.execution_provenance["implementation_id"] == (
        "meta.sam2.1.video-predictor"
    )


def test_sam2_frame_staging_preserves_exact_bytes_with_numeric_names(
    tmp_path,
) -> None:
    sources = []
    frames = []
    for index, payload in enumerate((b"png bytes", b"jpeg bytes", b"webp bytes")):
        source = tmp_path / f"source-{index}.bin"
        source.write_bytes(payload)
        sources.append(source)
        frames.append(
            {
                "image_path": str(source),
                "content_sha256": _sha256(source),
            }
        )

    staged = stage_numeric_frame_aliases(frames, tmp_path / "staged")

    assert [item.name for item in staged] == ["000000.jpg", "000001.jpg", "000002.jpg"]
    assert [item.read_bytes() for item in staged] == [
        item.read_bytes() for item in sources
    ]


def test_sam2_result_is_published_as_reviewable_proposal_with_run_evidence(
    tmp_path,
) -> None:
    artifacts = ArtifactStore(tmp_path / "artifacts")
    manifest = artifacts.write_json(
        "models/foundation/sam2-test/manifest.json",
        sam2_mask_propagation_model_manifest(),
        producer="test.sam2",
    )
    output_dir = tmp_path / "worker-output"
    output_dir.mkdir()
    mask = BinaryInstanceMask.from_foreground_indices(
        width=5,
        height=4,
        indices=(7, 8, 12, 13),
    )
    mask_path = output_dir / "mask-000002.scmask"
    mask_path.write_bytes(mask.to_bytes())

    def frame(sample_id: str, index: int) -> dict[str, object]:
        return {
            "sample_id": sample_id,
            "artifact_ref": f"datasets/test/{sample_id}.png",
            "content_sha256": "sha256:" + f"{index + 1:064x}",
            "width": 5,
            "height": 4,
            "image_path": str(tmp_path / f"{sample_id}.png"),
            "entry_id": f"capture-frame:{index}",
            "sequence_index": index,
            "source_frame_ordinal": index,
            "timeline_frame_index": index,
            "source_frame_ref": {
                "asset_id": "asset:test",
                "asset_revision_id": "asset-revision:test",
                "source_frame_ordinal": index,
            },
            "existing_signatures": [],
        }

    frames = [
        frame("sample:previous", 0),
        frame("sample:keyframe", 1),
        frame("sample:next", 2),
    ]
    progress = []
    result = LearningWorkspaceCoordinator._publish_sam2_propagation_result(
        {
            "draft_id": "dataset:sam2-propagation",
            "draft_revision": 4,
            "artifact_root": str(artifacts.root_dir),
            "propagation_run_id": "mask-propagation:sam2-test",
            "proposal_track_id": "proposal-track:sam2-test",
            "model_id": SAM2_MASK_PROPAGATION_MODEL_ID,
            "model_manifest_ref": manifest.artifact_ref,
            "model_manifest_digest": manifest.content_sha256,
            "provider_ref": SAM2_MASK_PROPAGATION_PROVIDER_REF,
            "parameters": {"device": "cpu"},
            "evidence_ref": "datasets/test/evidence.json",
            "evidence_digest": "sha256:" + "f" * 64,
            "ordered_frames": frames,
            "keyframe_index": 1,
            "keyframe_instance_id": "instance:keyframe",
            "keyframe_mask_revision": 2,
            "keyframe_mask_digest": "sha256:" + "e" * 64,
            "class_id": "class:defect",
            "model_asset_id": SAM2_HIERA_TINY_ASSET.asset_id,
            "model_digest": SAM2_HIERA_TINY_ASSET.digest,
        },
        {
            "format": SAM2_MASK_PROPAGATION_RESULT_FORMAT,
            "provider_ref": SAM2_MASK_PROPAGATION_PROVIDER_REF,
            "model_asset_id": SAM2_HIERA_TINY_ASSET.asset_id,
            "model_digest": SAM2_HIERA_TINY_ASSET.digest,
            "records": [
                {
                    "status": "empty_mask",
                    "frame_index": 0,
                    "sample_id": "sample:previous",
                    "direction": "previous",
                    "step_index": 1,
                    "confidence": 0.0,
                },
                {
                    "status": "mask",
                    "frame_index": 2,
                    "sample_id": "sample:next",
                    "direction": "next",
                    "step_index": 1,
                    "confidence": 0.91,
                    "mask_path": str(mask_path),
                    "mask_digest": _sha256(mask_path),
                    "mask_area": mask.area,
                },
            ],
            "execution_provenance": {"implementation_version": "1.0"},
            "frame_staging": "exact-bytes-numeric-jpg-aliases",
        },
        output_dir,
        lambda *values: progress.append(values),
        type("Token", (), {"checkpoint": staticmethod(lambda: None)})(),
    )

    assert result["proposal_count"] == 1
    assert result["processed_count"] == 2
    assert len(result["stops"]) == 1
    proposals = list_segmentation_proposal_sets(
        artifacts,
        draft_id="dataset:sam2-propagation",
    )
    assert len(proposals) == 1
    proposal_set = proposals[0]
    assert proposal_set.provider_ref == SAM2_MASK_PROPAGATION_PROVIDER_REF
    assert proposal_set.proposals[0].sample_id == "sample:next"
    assert proposal_set.proposals[0].confidence == 0.91
    assert proposal_set.parameters["confidence_semantics"] == SAM2_CONFIDENCE_METHOD
    assert artifacts.current_digest(proposal_set.parameters["sequence_input_ref"]) == (
        proposal_set.parameters["sequence_input_digest"]
    )
    assert [values[:3] for values in progress] == [(1, 2, 0), (2, 2, 1)]


def test_sam2_asset_pin_matches_verified_official_checkpoint_contract() -> None:
    assert SAM2_HIERA_TINY_ASSET.size_bytes == 156_008_466
    assert SAM2_HIERA_TINY_ASSET.digest == (
        "sha256:7402e0d864fa82708a20fbd15bc84245c2f26dff0eb43a4b5b93452deb34be69"
    )
