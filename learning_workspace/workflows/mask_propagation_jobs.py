"""Background mask propagation and publication of its immutable results.

Jobs receive explicit sources, parameters and cancellation tokens. Progress
callbacks return updates to the coordinator; jobs never access its widgets.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from learning_data import (
    BinaryInstanceMask,
    NewSegmentationProposal,
    create_segmentation_proposal_set,
)
from project_core import ArtifactStore
from training_experiments.mask_propagation import (
    MaskPropagationStepResult,
    propagate_mask_step,
)
from training_experiments.sam2_mask_propagation import (
    SAM2_CONFIDENCE_METHOD,
    SAM2_MASK_PROPAGATION_RESULT_FORMAT,
    SAM2_MASK_PROPAGATION_SPEC_FORMAT,
)

from ..ml_process_jobs import MlProcessOperation
from screph_process.messages import translate


def sam2_mask_propagation_batch_job(
    command: Sequence[str],
    batch_spec: Mapping[str, object],
    token,
    progress: Callable[[int, int, int, str], object],
    operation: MlProcessOperation,
) -> dict[str, object]:
    token.checkpoint()
    raw_frames = batch_spec.get("ordered_frames")
    keyframe_mask = batch_spec.get("keyframe_mask")
    if (
        not command
        or not isinstance(raw_frames, list)
        or not raw_frames
        or not all(isinstance(item, Mapping) for item in raw_frames)
        or not isinstance(keyframe_mask, BinaryInstanceMask)
    ):
        raise RuntimeError("SAM 2 propagation batch is incomplete")
    def build_spec(temp_root):
        output_dir = temp_root / "output"
        output_dir.mkdir()
        keyframe_mask_path = temp_root / "keyframe.scmask"
        keyframe_mask_path.write_bytes(keyframe_mask.to_bytes())
        worker_frames = [
            {
                "sample_id": str(frame["sample_id"]),
                "image_path": str(frame["image_path"]),
                "content_sha256": str(frame["content_sha256"]),
                "width": int(frame["width"]),
                "height": int(frame["height"]),
            }
            for frame in raw_frames
        ]
        return {
            "format": SAM2_MASK_PROPAGATION_SPEC_FORMAT,
            "frames": worker_frames,
            "keyframe_index": int(batch_spec["keyframe_index"]),
            "keyframe_mask_path": str(keyframe_mask_path),
            "model_path": str(batch_spec["model_path"]),
            "model_digest": str(batch_spec["model_digest"]),
            "model_asset_id": str(batch_spec["model_asset_id"]),
            "provider_ref": str(batch_spec["provider_ref"]),
            "config_file": str(batch_spec["config_file"]),
            "device": str(batch_spec["device"]),
            "forward_count": int(batch_spec["forward_count"]),
            "reverse_count": int(batch_spec["reverse_count"]),
            "output_dir": str(output_dir),
        }
    return operation.run_json(
        command, "sam2", "training_experiments.sam2_mask_propagation_worker", token,
        build_spec=build_spec,
        temp_prefix="screph-sam2-propagation-", timeout_seconds=3600,
        activate=True, max_result_bytes=4 * 1024 * 1024,
        post_cleanup=lambda payload, root: publish_sam2_propagation_result(
            batch_spec, payload, root / "output", progress, token,
        ),
    )


def publish_sam2_propagation_result(
    batch_spec: Mapping[str, object],
    payload: object,
    output_dir: Path,
    progress: Callable[[int, int, int, str], object],
    token,
) -> dict[str, object]:
    raw_frames = batch_spec["ordered_frames"]
    if (
        not isinstance(payload, Mapping)
        or payload.get("format") != SAM2_MASK_PROPAGATION_RESULT_FORMAT
        or payload.get("provider_ref") != batch_spec["provider_ref"]
        or payload.get("model_asset_id") != batch_spec["model_asset_id"]
        or payload.get("model_digest") != batch_spec["model_digest"]
        or not isinstance(payload.get("records"), list)
        or not isinstance(payload.get("execution_provenance"), Mapping)
    ):
        raise RuntimeError("SAM 2 worker returned an invalid result")
    keyframe_index = int(batch_spec["keyframe_index"])
    targets_by_id = {
        str(frame["sample_id"]): frame
        for index, frame in enumerate(raw_frames)
        if index != keyframe_index
    }
    worker_records = payload["records"]
    returned_ids = [
        str(record.get("sample_id") or "")
        for record in worker_records
        if isinstance(record, Mapping)
    ]
    if (
        len(returned_ids) != len(worker_records)
        or len(returned_ids) != len(set(returned_ids))
        or set(returned_ids) != set(targets_by_id)
    ):
        raise RuntimeError("SAM 2 worker returned an incomplete frame set")

    artifacts = ArtifactStore(
        Path(str(batch_spec["artifact_root"])).resolve(strict=True)
    )
    keyframe = raw_frames[keyframe_index]
    run_token = str(batch_spec["propagation_run_id"]).split(":", 1)[-1]
    input_record = artifacts.write_json(
        f"experiments/mask-propagation/{run_token}/input.json",
        {
            "format": "screph.sam2-mask-propagation-input.v1",
            "propagation_run_id": str(batch_spec["propagation_run_id"]),
            "proposal_track_id": str(batch_spec["proposal_track_id"]),
            "provider_ref": str(batch_spec["provider_ref"]),
            "model_manifest_ref": str(batch_spec["model_manifest_ref"]),
            "model_manifest_digest": str(batch_spec["model_manifest_digest"]),
            "evidence_ref": str(batch_spec["evidence_ref"]),
            "evidence_digest": str(batch_spec["evidence_digest"]),
            "keyframe_sample_id": str(keyframe["sample_id"]),
            "keyframe_mask_digest": str(batch_spec["keyframe_mask_digest"]),
            "frames": [
                {
                    "sample_id": str(frame["sample_id"]),
                    "artifact_ref": str(frame["artifact_ref"]),
                    "content_sha256": str(frame["content_sha256"]),
                    "width": int(frame["width"]),
                    "height": int(frame["height"]),
                    "sequence_index": int(frame["sequence_index"]),
                    "source_frame_ref": dict(frame["source_frame_ref"]),
                }
                for frame in raw_frames
            ],
            "parameters": dict(batch_spec["parameters"]),
            "execution_provenance": dict(payload["execution_provenance"]),
            "frame_staging": str(payload.get("frame_staging") or ""),
        },
        producer="learning_workspace.sam2_mask_propagation",
    )

    processed = 0
    created = 0
    records: list[dict[str, object]] = []
    stops: list[dict[str, object]] = []
    for worker_record in sorted(
        worker_records,
        key=lambda item: int(item["step_index"]),
    ):
        token.checkpoint()
        sample_id = str(worker_record["sample_id"])
        target = targets_by_id[sample_id]
        processed += 1
        if worker_record.get("status") == "empty_mask":
            stops.append(
                {
                    "sample_id": sample_id,
                    "direction": str(worker_record["direction"]),
                    "step_index": int(worker_record["step_index"]),
                    "reason": "empty_model_mask",
                }
            )
            records.append(
                {
                    "status": "empty_model_mask",
                    "sample_id": sample_id,
                    "direction": str(worker_record["direction"]),
                    "step_index": int(worker_record["step_index"]),
                }
            )
            progress(processed, len(worker_records), created, translate(
                "LearningMessages",
                "Маска не найдена.",
            ))
            continue
        if worker_record.get("status") != "mask":
            raise RuntimeError("SAM 2 worker returned an unknown record status")
        mask_path = Path(str(worker_record.get("mask_path") or "")).resolve(strict=True)
        if mask_path.parent != output_dir.resolve(strict=True):
            raise RuntimeError("SAM 2 mask path escaped its worker output")
        mask = BinaryInstanceMask.from_bytes(mask_path.read_bytes())
        mask_digest = "sha256:" + hashlib.sha256(mask.to_bytes()).hexdigest()
        if (
            mask_digest != worker_record.get("mask_digest")
            or mask.area != int(worker_record.get("mask_area", -1))
            or (mask.width, mask.height)
            != (int(target["width"]), int(target["height"]))
        ):
            raise RuntimeError("SAM 2 worker mask failed result validation")
        existing_signatures = {
            (str(item[0]), str(item[1])) for item in target["existing_signatures"]
        }
        if (str(batch_spec["class_id"]), mask_digest) in existing_signatures:
            records.append(
                {
                    "status": "exact_truth_duplicate",
                    "sample_id": sample_id,
                    "direction": str(worker_record["direction"]),
                    "step_index": int(worker_record["step_index"]),
                }
            )
            progress(
                processed,
                len(worker_records),
                created,
                translate("LearningMessages", "Точный дубликат существующей разметки скрыт."),
            )
            continue
        confidence = worker_record.get("confidence")
        if (
            isinstance(confidence, bool)
            or not isinstance(confidence, (int, float))
            or not 0.0 <= float(confidence) <= 1.0
        ):
            raise RuntimeError("SAM 2 worker confidence is invalid")

        def proposal_input(frame: Mapping[str, object]) -> dict[str, object]:
            return {
                "sample_id": str(frame["sample_id"]),
                "artifact_ref": str(frame["artifact_ref"]),
                "content_sha256": str(frame["content_sha256"]),
                "width": int(frame["width"]),
                "height": int(frame["height"]),
                "source_evidence_ref": str(batch_spec["evidence_ref"]),
                "source_evidence_digest": str(batch_spec["evidence_digest"]),
                "source_evidence_entry_id": str(frame["entry_id"]),
            }

        proposal_set = create_segmentation_proposal_set(
            artifacts,
            draft_id=str(batch_spec["draft_id"]),
            draft_revision=int(batch_spec["draft_revision"]),
            sample_inputs=(proposal_input(keyframe), proposal_input(target)),
            model_id=str(batch_spec["model_id"]),
            model_manifest_ref=str(batch_spec["model_manifest_ref"]),
            model_manifest_digest=str(batch_spec["model_manifest_digest"]),
            provider_ref=str(batch_spec["provider_ref"]),
            parameters={
                "interaction": "temporal-mask-propagation",
                "experimental": True,
                "propagation_run_id": str(batch_spec["propagation_run_id"]),
                "proposal_track_id": str(batch_spec["proposal_track_id"]),
                "direction": str(worker_record["direction"]),
                "step_index": int(worker_record["step_index"]),
                "keyframe_sample_id": str(keyframe["sample_id"]),
                "keyframe_instance_id": str(batch_spec["keyframe_instance_id"]),
                "keyframe_mask_revision": int(batch_spec["keyframe_mask_revision"]),
                "keyframe_mask_digest": str(batch_spec["keyframe_mask_digest"]),
                "target_sample_id": sample_id,
                "target_frame_ref": dict(target["source_frame_ref"]),
                "algorithm_parameters": dict(batch_spec["parameters"]),
                "proposal_confidence": float(confidence),
                "confidence_semantics": SAM2_CONFIDENCE_METHOD,
                "sequence_input_ref": input_record.artifact_ref,
                "sequence_input_digest": input_record.content_sha256,
            },
            proposals=(
                NewSegmentationProposal(
                    sample_id=sample_id,
                    class_id=str(batch_spec["class_id"]),
                    confidence=float(confidence),
                    mask=mask,
                ),
            ),
        )
        created += 1
        records.append(
            {
                "status": "proposal",
                "sample_id": sample_id,
                "direction": str(worker_record["direction"]),
                "step_index": int(worker_record["step_index"]),
                "manifest_ref": proposal_set.manifest_ref,
                "manifest_digest": proposal_set.manifest_digest,
            }
        )
        progress(processed, len(worker_records), created, "")
    return {
        "format": _MASK_PROPAGATION_RESULT_FORMAT,
        "propagation_run_id": str(batch_spec["propagation_run_id"]),
        "proposal_track_id": str(batch_spec["proposal_track_id"]),
        "model_id": str(batch_spec["model_id"]),
        "provider_ref": str(batch_spec["provider_ref"]),
        "processed_count": processed,
        "planned_count": len(worker_records),
        "proposal_count": created,
        "records": records,
        "stops": stops,
    }


def mask_propagation_batch_job(
    batch_spec: Mapping[str, object],
    token,
    progress: Callable[[int, int, int, str], object],
) -> dict[str, object]:
    artifacts = ArtifactStore(
        Path(str(batch_spec["artifact_root"])).resolve(strict=True)
    )
    keyframe_mask = batch_spec.get("keyframe_mask")
    keyframe = batch_spec.get("keyframe")
    raw_chains = batch_spec.get("chains")
    if (
        not isinstance(keyframe_mask, BinaryInstanceMask)
        or not isinstance(keyframe, Mapping)
        or not isinstance(raw_chains, list)
    ):
        raise RuntimeError("Mask propagation batch is incomplete")
    total = int(batch_spec["total"])
    processed = 0
    created = 0
    records: list[dict[str, object]] = []
    stops: list[dict[str, object]] = []
    parameters = batch_spec["parameters"]
    minimum_step = float(batch_spec["minimum_step_confidence"])
    minimum_chain = float(batch_spec["minimum_chain_confidence"])
    for raw_chain in raw_chains:
        if not isinstance(raw_chain, Mapping):
            raise RuntimeError("Mask propagation chain is invalid")
        direction = str(raw_chain.get("direction") or "")
        targets = raw_chain.get("targets")
        if direction not in {"next", "previous"} or not isinstance(targets, list):
            raise RuntimeError("Mask propagation direction is invalid")
        source = keyframe
        source_mask = keyframe_mask
        cumulative_confidence = 1.0
        for step_index, target in enumerate(targets, start=1):
            token.checkpoint()
            if not isinstance(target, Mapping):
                raise RuntimeError("Mask propagation target is invalid")
            step = propagate_mask_step(
                str(source["image_path"]),
                str(target["image_path"]),
                source_mask,
                parameters=parameters,
            )
            if not isinstance(step, MaskPropagationStepResult):
                raise RuntimeError("Mask propagation provider returned invalid data")
            processed += 1
            next_confidence = cumulative_confidence * step.step_confidence
            lost_reason = step.lost_reason
            if step.mask is None:
                lost_reason = lost_reason or "empty_warped_mask"
            elif step.step_confidence < minimum_step:
                lost_reason = "low_step_confidence"
            elif next_confidence < minimum_chain:
                lost_reason = "low_chain_confidence"
            if lost_reason is not None:
                stops.append(
                    {
                        "direction": direction,
                        "step_index": step_index,
                        "source_sample_id": str(source["sample_id"]),
                        "target_sample_id": str(target["sample_id"]),
                        "reason": lost_reason,
                        "step_confidence": step.step_confidence,
                        "cumulative_confidence": next_confidence,
                        "forward_backward_consistency": (
                            step.forward_backward_consistency
                        ),
                        "valid_mapping_ratio": step.valid_mapping_ratio,
                        "area_ratio": step.area_ratio,
                        "source_area": step.source_area,
                        "target_area": step.target_area,
                        "latency_ms": step.latency_ms,
                        "opencv_version": step.opencv_version,
                    }
                )
                progress(
                    processed,
                    total,
                    created,
                    translate(
                        "LearningMessages",
                        "Цепочка остановлена: движение объекта стало ненадёжным.",
                    ),
                )
                break

            mask = step.mask
            mask_digest = "sha256:" + hashlib.sha256(mask.to_bytes()).hexdigest()
            existing_signatures = {
                (str(item[0]), str(item[1])) for item in target["existing_signatures"]
            }
            status = "exact_truth_duplicate"
            record: dict[str, object] = {
                "status": status,
                "sample_id": str(target["sample_id"]),
                "direction": direction,
                "step_index": step_index,
            }
            if (
                str(batch_spec["class_id"]),
                mask_digest,
            ) not in existing_signatures:
                proposal_inputs: list[dict[str, object]] = []
                seen_sample_ids: set[str] = set()
                for item in (keyframe, source, target):
                    input_sample_id = str(item["sample_id"])
                    if input_sample_id in seen_sample_ids:
                        continue
                    seen_sample_ids.add(input_sample_id)
                    proposal_inputs.append(
                        {
                            "sample_id": input_sample_id,
                            "artifact_ref": str(item["artifact_ref"]),
                            "content_sha256": str(item["content_sha256"]),
                            "width": int(item["width"]),
                            "height": int(item["height"]),
                            "source_evidence_ref": str(batch_spec["evidence_ref"]),
                            "source_evidence_digest": str(
                                batch_spec["evidence_digest"]
                            ),
                            "source_evidence_entry_id": str(item["entry_id"]),
                        }
                    )
                proposal_set = create_segmentation_proposal_set(
                    artifacts,
                    draft_id=str(batch_spec["draft_id"]),
                    draft_revision=int(batch_spec["draft_revision"]),
                    sample_inputs=tuple(proposal_inputs),
                    model_id=str(batch_spec["model_id"]),
                    model_manifest_ref=str(batch_spec["model_manifest_ref"]),
                    model_manifest_digest=str(batch_spec["model_manifest_digest"]),
                    provider_ref=str(batch_spec["provider_ref"]),
                    parameters={
                        "interaction": "temporal-mask-propagation",
                        "experimental": True,
                        "propagation_run_id": str(batch_spec["propagation_run_id"]),
                        "proposal_track_id": str(batch_spec["proposal_track_id"]),
                        "direction": direction,
                        "step_index": step_index,
                        "occlusion_state": "visible",
                        "keyframe_sample_id": str(keyframe["sample_id"]),
                        "keyframe_instance_id": str(batch_spec["keyframe_instance_id"]),
                        "keyframe_mask_revision": int(
                            batch_spec["keyframe_mask_revision"]
                        ),
                        "keyframe_mask_digest": str(batch_spec["keyframe_mask_digest"]),
                        "source_sample_id": str(source["sample_id"]),
                        "target_sample_id": str(target["sample_id"]),
                        "source_frame_ref": dict(source["source_frame_ref"]),
                        "target_frame_ref": dict(target["source_frame_ref"]),
                        "source_timeline_frame_index": source["timeline_frame_index"],
                        "target_timeline_frame_index": target["timeline_frame_index"],
                        "algorithm_parameters": dict(parameters),
                        "step_confidence": step.step_confidence,
                        "cumulative_confidence": next_confidence,
                        "forward_backward_consistency": (
                            step.forward_backward_consistency
                        ),
                        "valid_mapping_ratio": step.valid_mapping_ratio,
                        "area_ratio": step.area_ratio,
                        "source_area": step.source_area,
                        "target_area": step.target_area,
                        "latency_ms": step.latency_ms,
                        "opencv_version": step.opencv_version,
                    },
                    proposals=(
                        NewSegmentationProposal(
                            sample_id=str(target["sample_id"]),
                            class_id=str(batch_spec["class_id"]),
                            confidence=next_confidence,
                            mask=mask,
                        ),
                    ),
                )
                created += 1
                record.update(
                    {
                        "status": "proposal",
                        "manifest_ref": proposal_set.manifest_ref,
                        "manifest_digest": proposal_set.manifest_digest,
                    }
                )
            records.append(record)
            source = target
            source_mask = mask
            cumulative_confidence = next_confidence
            progress(
                processed,
                total,
                created,
                (
                    translate("LearningMessages", "Точный дубликат существующей разметки скрыт.")
                    if record["status"] == "exact_truth_duplicate"
                    else ""
                ),
            )
            token.checkpoint()
    return {
        "format": _MASK_PROPAGATION_RESULT_FORMAT,
        "propagation_run_id": str(batch_spec["propagation_run_id"]),
        "proposal_track_id": str(batch_spec["proposal_track_id"]),
        "model_id": str(batch_spec["model_id"]),
        "provider_ref": str(batch_spec["provider_ref"]),
        "processed_count": processed,
        "planned_count": total,
        "proposal_count": created,
        "records": records,
        "stops": stops,
    }


_MASK_PROPAGATION_RESULT_FORMAT = "screph.mask-propagation-batch-result.v1"


_MASK_PROPAGATION_MODEL_MANIFEST_REF = (
    "models/algorithms/opencv-farneback-mask-propagation-v1/manifest.json"
)


_SAM2_MASK_PROPAGATION_MODEL_MANIFEST_REF = (
    "models/foundation/meta-sam2.1-hiera-tiny-092824/manifest.json"
)
