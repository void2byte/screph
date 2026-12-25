"""Mask propagation.

The workspace argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import TYPE_CHECKING
from uuid import uuid4

from PySide6.QtCore import QCoreApplication

from learning_data import SegmentationDraftStore, load_segmentation_proposal_set
from project_core import ArtifactStore, canonical_json_bytes
from training_experiments.mask_propagation import (
    MASK_PROPAGATION_MODEL_ID,
    MASK_PROPAGATION_PARAMETERS,
    MASK_PROPAGATION_PROVIDER_REF,
    MINIMUM_PROPAGATION_CHAIN_CONFIDENCE,
    MINIMUM_PROPAGATION_STEP_CONFIDENCE,
    mask_propagation_model_manifest,
)
from training_experiments.sam2_mask_propagation import (
    SAM2_CONFIDENCE_METHOD,
    SAM2_CONFIG_FILE,
    SAM2_HIERA_TINY_ASSET,
    SAM2_MASK_PROPAGATION_MODEL_ID,
    SAM2_MASK_PROPAGATION_PROVIDER_REF,
    sam2_checkpoint_path,
    sam2_mask_propagation_model_manifest,
)
from utils.ml_cache_environment import managed_torch_home
from ..ml_process_jobs import MlProcessOperation

from ..segmentation_sequence import (
    TemporalSegmentationFrame,
    resolve_temporal_segmentation_sequence,
)

if TYPE_CHECKING:
    from ..coordinator import LearningWorkspaceCoordinator

from .mask_propagation_jobs import (
    _MASK_PROPAGATION_MODEL_MANIFEST_REF,
    _MASK_PROPAGATION_RESULT_FORMAT,
    _SAM2_MASK_PROPAGATION_MODEL_MANIFEST_REF,
)


def on_mask_propagation_instances_changed(
    workspace: LearningWorkspaceCoordinator,
    _sample_id: str,
    _instances: object,
) -> None:
    workspace._refresh_mask_propagation_context()


def refresh_mask_propagation_context(
    workspace: LearningWorkspaceCoordinator, *_args: object
) -> None:
    if workspace._job_kind == "mask-propagation":
        return
    store = workspace._store
    artifacts = workspace._artifacts
    sample_id = workspace.canvas_adapter.current_sample_id
    if (
        not isinstance(store, SegmentationDraftStore)
        or artifacts is None
        or not workspace._active
        or not sample_id
    ):
        workspace.segmentation_panel.set_mask_propagation_context(
            False,
            QCoreApplication.translate(
                "LearningMessages",
                "Откройте кадр импортированной Capture/Timeline-последовательности.",
            ),
        )
        return
    try:
        sequence = resolve_temporal_segmentation_sequence(
            store,
            artifacts,
            sample_id,
        )
        if sequence is None:
            workspace.segmentation_panel.set_mask_propagation_context(
                False,
                QCoreApplication.translate(
                    "LearningMessages",
                    "Этот файл не связан с импортированной "
                    "Capture/Timeline-последовательностью.",
                ),
            )
            return
        previous_count = sequence.current_index
        next_count = len(sequence.frames) - sequence.current_index - 1
        if not previous_count and not next_count:
            workspace.segmentation_panel.set_mask_propagation_context(
                False,
                QCoreApplication.translate(
                    "LearningMessages",
                    "В этой импортированной последовательности нет соседних кадров.",
                ),
            )
            return
        selected = workspace.segmentation_canvas.selected_instance_id
        selection_note = (
            QCoreApplication.translate(
                "LearningMessages",
                "Выберите одну готовую маску на текущем кадре.",
            )
            if not selected
            else QCoreApplication.translate(
                "LearningMessages",
                "Выбранная маска станет ключевым кадром.",
            )
        )
        workspace.segmentation_panel.set_mask_propagation_context(
            True,
            QCoreApplication.translate(
                "LearningMessages",
                "Кадр {value} из {count} · назад {previous_count} · вперёд {next_count}. "
                "{selection_note}",
            ).format(
                value=sequence.current_index + 1,
                count=len(sequence.frames),
                previous_count=previous_count,
                next_count=next_count,
                selection_note=selection_note,
            ),
        )
    except Exception as error:
        workspace.segmentation_panel.set_mask_propagation_context(
            False,
            QCoreApplication.translate(
                "LearningMessages",
                "Последовательность недоступна: {error}",
            ).format(error=error),
        )


def publish_mask_propagation_model_manifest(
    workspace: LearningWorkspaceCoordinator,
    artifacts: ArtifactStore,
    provider_ref: str,
) -> tuple[str, str]:
    if provider_ref == MASK_PROPAGATION_PROVIDER_REF:
        payload = mask_propagation_model_manifest()
        manifest_ref = _MASK_PROPAGATION_MODEL_MANIFEST_REF
        provider_name = "OpenCV"
    elif provider_ref == SAM2_MASK_PROPAGATION_PROVIDER_REF:
        payload = sam2_mask_propagation_model_manifest()
        manifest_ref = _SAM2_MASK_PROPAGATION_MODEL_MANIFEST_REF
        provider_name = "SAM 2.1"
    else:
        raise RuntimeError("Unknown mask-propagation provider")
    expected_digest = (
        "sha256:" + hashlib.sha256(canonical_json_bytes(payload)).hexdigest()
    )
    current_digest = artifacts.current_digest(manifest_ref)
    if current_digest is None:
        record = artifacts.write_json(
            manifest_ref,
            payload,
            producer="learning_workspace.mask_propagation",
        )
        current_digest = record.content_sha256
    if current_digest != expected_digest:
        raise RuntimeError(f"{provider_name} mask-propagation manifest changed")
    return manifest_ref, expected_digest


def request_mask_propagation(workspace: LearningWorkspaceCoordinator) -> None:
    if not workspace._mode_action_available("annotation.propagate", task_ref=workspace.training_panel.training_task_ref):
        return
    store = workspace._store
    artifacts = workspace._artifacts
    sample_id = workspace.canvas_adapter.current_sample_id
    if (
        not isinstance(store, SegmentationDraftStore)
        or artifacts is None
        or not workspace._active
        or not sample_id
        or workspace._job_controller.is_running
    ):
        return
    try:
        sequence = resolve_temporal_segmentation_sequence(
            store,
            artifacts,
            sample_id,
        )
        if sequence is None:
            raise RuntimeError(
                QCoreApplication.translate(
                    "LearningMessages",
                    "Распространение доступно только для кадров, импортированных из "
                    "Capture/Timeline.",
                )
            )
        instance_id = workspace.segmentation_canvas.selected_instance_id
        if not instance_id:
            raise RuntimeError(QCoreApplication.translate(
                "LearningMessages",
                "Выберите одну готовую маску на текущем кадре.",
            ))
        instance = store.get_instance(instance_id)
        if instance.sample_id != sample_id:
            raise RuntimeError(QCoreApplication.translate(
                "LearningMessages",
                "Выбранная маска относится к другому кадру.",
            ))
        provider_ref = workspace.segmentation_panel.mask_propagation_provider
        command: tuple[str, ...] = ()
        if provider_ref == SAM2_MASK_PROPAGATION_PROVIDER_REF:
            if workspace._refresh_mask_propagation_provider_status() != "valid":
                raise RuntimeError(
                    QCoreApplication.translate(
                        "LearningMessages",
                        "SAM 2.1 ещё не готов. Установите checkpoint и ML-компоненты "
                        "кнопками интерфейса.",
                    )
                )
            command = tuple(
                workspace._runtime_dependency_service.python_command_for_component(
                    "ml.runtime"
                )
            )
            if not command:
                raise RuntimeError("ML runtime did not provide a Python command")
            model_id = SAM2_MASK_PROPAGATION_MODEL_ID
            provider_parameters = {
                "config_file": SAM2_CONFIG_FILE,
                "device": workspace.segmentation_panel.mask_propagation_device,
                "threshold": "mask_logit > 0",
                "confidence": SAM2_CONFIDENCE_METHOD,
                "offload_video_to_cpu": True,
            }
        elif provider_ref == MASK_PROPAGATION_PROVIDER_REF:
            model_id = MASK_PROPAGATION_MODEL_ID
            provider_parameters = dict(MASK_PROPAGATION_PARAMETERS)
        else:
            raise RuntimeError(QCoreApplication.translate(
                "LearningMessages",
                "Выбран неизвестный способ переноса маски.",
            ))
        direction = workspace.segmentation_panel.mask_propagation_direction
        limit = workspace.segmentation_panel.mask_propagation_limit
        directions: list[tuple[str, tuple[TemporalSegmentationFrame, ...]]] = []
        if direction in {"next", "both"}:
            directions.append(
                (
                    "next",
                    sequence.frames[
                        sequence.current_index + 1 : sequence.current_index + 1 + limit
                    ],
                )
            )
        if direction in {"previous", "both"}:
            start = max(0, sequence.current_index - limit)
            directions.append(
                (
                    "previous",
                    tuple(reversed(sequence.frames[start : sequence.current_index])),
                )
            )
        directions = [item for item in directions if item[1]]
        if not directions:
            raise RuntimeError(QCoreApplication.translate(
                "LearningMessages",
                "В выбранном направлении нет соседних кадров.",
            ))

        def frame_payload(frame: TemporalSegmentationFrame) -> dict[str, object]:
            sample = frame.sample
            return {
                "sample_id": sample.sample_id,
                "artifact_ref": sample.artifact_ref,
                "content_sha256": sample.content_sha256,
                "width": sample.width,
                "height": sample.height,
                "image_path": str(
                    artifacts.resolve_ref(sample.artifact_ref).resolve(strict=True)
                ),
                "entry_id": frame.entry_id,
                "sequence_index": frame.sequence_index,
                "source_frame_ordinal": frame.source_frame_ordinal,
                "timeline_frame_index": frame.timeline_frame_index,
                "source_frame_ref": dict(frame.source_frame_ref),
                "existing_signatures": [
                    [item.class_id, item.mask_sha256]
                    for item in store.list_instances(sample.sample_id)
                ],
            }

        keyframe = frame_payload(sequence.current)
        model_manifest_ref, model_manifest_digest = (
            workspace._publish_mask_propagation_model_manifest(
                artifacts,
                provider_ref,
            )
        )
        propagation_run_id = f"mask-propagation:{uuid4().hex}"
        proposal_track_id = f"proposal-track:{uuid4().hex}"
        chains = [
            {
                "direction": chain_direction,
                "targets": [frame_payload(frame) for frame in frames],
            }
            for chain_direction, frames in directions
        ]
        total = sum(len(chain["targets"]) for chain in chains)
        batch_spec = {
            "draft_id": store.draft_id,
            "draft_revision": store.revision,
            "artifact_root": str(artifacts.root_dir),
            "propagation_run_id": propagation_run_id,
            "proposal_track_id": proposal_track_id,
            "model_id": model_id,
            "model_manifest_ref": model_manifest_ref,
            "model_manifest_digest": model_manifest_digest,
            "provider_ref": provider_ref,
            "parameters": provider_parameters,
            "minimum_step_confidence": MINIMUM_PROPAGATION_STEP_CONFIDENCE,
            "minimum_chain_confidence": MINIMUM_PROPAGATION_CHAIN_CONFIDENCE,
            "evidence_ref": sequence.evidence_ref,
            "evidence_digest": sequence.evidence_digest,
            "split_group_id": sequence.split_group_id,
            "timeline_id": sequence.timeline_id,
            "timeline_revision": sequence.timeline_revision,
            "keyframe": keyframe,
            "keyframe_instance_id": instance.instance_id,
            "keyframe_mask_revision": instance.mask_revision,
            "keyframe_mask_digest": instance.mask_sha256,
            "keyframe_mask": instance.mask,
            "class_id": instance.class_id,
            "chains": chains,
            "total": total,
        }
        if provider_ref == SAM2_MASK_PROPAGATION_PROVIDER_REF:
            ordered_frames = sorted(
                {
                    int(frame["sequence_index"]): frame
                    for frame in (
                        keyframe,
                        *(target for chain in chains for target in chain["targets"]),
                    )
                }.values(),
                key=lambda frame: int(frame["sequence_index"]),
            )
            batch_spec.update(
                {
                    "ordered_frames": ordered_frames,
                    "keyframe_index": next(
                        index
                        for index, frame in enumerate(ordered_frames)
                        if frame["sample_id"] == keyframe["sample_id"]
                    ),
                    "forward_count": sum(
                        len(chain["targets"])
                        for chain in chains
                        if chain["direction"] == "next"
                    ),
                    "reverse_count": sum(
                        len(chain["targets"])
                        for chain in chains
                        if chain["direction"] == "previous"
                    ),
                    "model_path": str(
                        sam2_checkpoint_path(managed_torch_home()).resolve(strict=True)
                    ),
                    "model_digest": SAM2_HIERA_TINY_ASSET.digest,
                    "model_asset_id": SAM2_HIERA_TINY_ASSET.asset_id,
                    "config_file": SAM2_CONFIG_FILE,
                    "device": workspace.segmentation_panel.mask_propagation_device,
                }
            )
        workspace._clear_segmentation_proposals()
        workspace._pending_mask_propagation = {
            "draft_id": store.draft_id,
            "draft_revision": store.revision,
            "propagation_run_id": propagation_run_id,
            "proposal_track_id": proposal_track_id,
            "keyframe_sample_id": sample_id,
            "keyframe_instance_id": instance.instance_id,
            "keyframe_mask_digest": instance.mask_sha256,
            "model_id": model_id,
            "provider_ref": provider_ref,
            "total": total,
        }
        workspace._mask_propagation_processed_count = 0
        workspace._mask_propagation_total_count = total
        workspace._mask_propagation_created_count = 0
        workspace._job_kind = "mask-propagation"
        provider_name = (
            "SAM 2.1 Tiny"
            if provider_ref == SAM2_MASK_PROPAGATION_PROVIDER_REF
            else "OpenCV"
        )
        workspace.segmentation_panel.set_mask_propagation_busy(
            True,
            QCoreApplication.translate(
                "LearningMessages",
                "{provider_name} переносит выбранную маску: кадров {total}…",
            ).format(provider_name=provider_name, total=total),
        )
        progress = workspace.mask_propagation_progress.emit
        operation = None
        if provider_ref == SAM2_MASK_PROPAGATION_PROVIDER_REF:
            operation = MlProcessOperation()
            job = workspace._sam2_mask_propagation_batch_job
            run_job = lambda request, token: operation.execute(
                request, token,
                lambda: job(command, batch_spec, token, progress, operation),
            )
        else:
            job = workspace._mask_propagation_batch_job
            run_job = lambda _request, token: job(batch_spec, token, progress)
        workspace._job_controller.start(
            "learning.segmentation.mask-propagation",
            run_job,
            context_revision=workspace._job_context_revision(),
            resource=operation,
        )
    except Exception as error:
        workspace._job_kind = ""
        workspace._pending_mask_propagation = None
        workspace.segmentation_panel.set_mask_propagation_busy(False)
        workspace._show_operation_failure(str(error))


def cancel_mask_propagation(workspace: LearningWorkspaceCoordinator) -> None:
    if workspace._job_kind == "mask-propagation":
        workspace._job_controller.cancel(
            QCoreApplication.translate(
                "LearningMessages",
                "Распространение маски остановлено пользователем.",
            )
        )
        if workspace._job_controller.cleanup_error_code:
            workspace._job_controller.retry_cleanup()


def on_mask_propagation_progress(
    workspace: LearningWorkspaceCoordinator,
    processed: int,
    total: int,
    proposal_count: int,
    message: str,
) -> None:
    if workspace._job_kind != "mask-propagation":
        return
    workspace._mask_propagation_processed_count = int(processed)
    workspace._mask_propagation_total_count = int(total)
    workspace._mask_propagation_created_count = int(proposal_count)
    workspace._refresh_segmentation_proposal_queue()
    workspace.segmentation_panel.set_mask_propagation_progress(
        processed,
        total,
        proposal_count,
        message,
    )


def enter_mask_propagation_result(
    workspace: LearningWorkspaceCoordinator, payload: object
) -> None:
    pending = workspace._pending_mask_propagation
    store = workspace._store
    artifacts = workspace._artifacts
    if (
        not isinstance(pending, Mapping)
        or not isinstance(store, SegmentationDraftStore)
        or artifacts is None
        or not isinstance(payload, Mapping)
        or payload.get("format") != _MASK_PROPAGATION_RESULT_FORMAT
        or payload.get("propagation_run_id") != pending.get("propagation_run_id")
        or payload.get("proposal_track_id") != pending.get("proposal_track_id")
        or payload.get("model_id") != pending.get("model_id")
        or payload.get("provider_ref") != pending.get("provider_ref")
    ):
        raise RuntimeError("Mask-propagation result does not match this run")
    records = payload.get("records")
    stops = payload.get("stops")
    if not isinstance(records, list) or not isinstance(stops, list):
        raise RuntimeError("Mask-propagation result is incomplete")
    reviewable: list[Mapping[str, object]] = []
    for record in records:
        if not isinstance(record, Mapping):
            raise RuntimeError("Mask-propagation record is invalid")
        if record.get("status") != "proposal":
            continue
        proposal_set = load_segmentation_proposal_set(
            artifacts,
            str(record["manifest_ref"]),
            expected_digest=str(record["manifest_digest"]),
        )
        if (
            proposal_set.draft_id != store.draft_id
            or proposal_set.model_id != pending["model_id"]
            or proposal_set.provider_ref != pending["provider_ref"]
            or proposal_set.parameters.get("propagation_run_id")
            != pending["propagation_run_id"]
            or proposal_set.parameters.get("proposal_track_id")
            != pending["proposal_track_id"]
        ):
            raise RuntimeError("Saved propagation proposal differs from its run")
        reviewable.append(record)
    processed = int(payload.get("processed_count", 0))
    planned = int(payload.get("planned_count", 0))
    created = int(payload.get("proposal_count", 0))
    workspace._pending_mask_propagation = None
    workspace._mask_propagation_processed_count = processed
    workspace._mask_propagation_total_count = planned
    workspace._mask_propagation_created_count = created
    workspace._refresh_segmentation_proposal_queue()
    if reviewable:
        workspace._open_queued_segmentation_proposals(
            str(reviewable[0]["manifest_ref"])
        )
    duplicate_count = sum(
        isinstance(record, Mapping) and record.get("status") == "exact_truth_duplicate"
        for record in records
    )
    stopped_note = (
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            " · остановлено цепочек {count}",
        ).format(count=len(stops))
        if stops
        else ""
    )
    duplicate_note = (
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            " · точных дубликатов скрыто {count}",
        ).format(count=duplicate_count)
        if duplicate_count
        else ""
    )
    workspace.segmentation_panel.mask_propagation_context_label.setText(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Перенос завершён: обработано {processed} из {planned} · "
            "временных масок {created}{duplicate_note}{stopped_note}. "
            "Проверьте их в очереди на Canvas.",
        ).format(
            processed=processed,
            planned=planned,
            created=created,
            duplicate_note=duplicate_note,
            stopped_note=stopped_note,
        )
    )
