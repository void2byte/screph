"""Prompt segmentation.

The workspace argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication

from learning_data import (
    NewSegmentationProposal,
    SegmentationDraftStore,
    create_segmentation_proposal_set,
    decode_instance_mask_transport,
    place_instance_mask_crop,
)
from project_core import ArtifactStore, canonical_json_bytes
from training_experiments.prompt_segmentation import (
    MOBILE_SAM_ASSET,
    PROMPT_SEGMENTATION_RESULT_FORMAT,
    PROMPT_SEGMENTATION_SPEC_FORMAT,
    probe_prompt_segmentation_asset,
    prompt_segmentation_checkpoint_path,
    prompt_segmentation_model_manifest,
)
from utils.ml_cache_environment import managed_torch_home
from ..ml_process_jobs import MlProcessOperation

if TYPE_CHECKING:
    from ..coordinator import LearningWorkspaceCoordinator


def request_prompt_segmentation(workspace: LearningWorkspaceCoordinator) -> None:
    if not workspace._mode_action_available("annotation.ai_mask_proposals", task_ref=workspace.training_panel.training_task_ref):
        return
    store = workspace._store
    artifacts = workspace._artifacts
    sample_id = workspace.canvas_adapter.current_sample_id
    prompt = workspace.segmentation_canvas.prompt_state
    if (
        not isinstance(store, SegmentationDraftStore)
        or artifacts is None
        or not workspace._active
        or not sample_id
        or workspace._job_controller.is_running
    ):
        return
    try:
        if prompt.sample_id != sample_id or not prompt.ready:
            raise RuntimeError(QCoreApplication.translate(
                "LearningMessages",
                "Добавьте на Canvas хотя бы одну точку или рамку.",
            ))
        class_id = workspace.segmentation_canvas.current_class_id
        classes = {item.class_id for item in store.list_classes()}
        if class_id not in classes:
            raise RuntimeError(QCoreApplication.translate(
                "LearningMessages",
                "Добавьте и выберите класс будущей маски.",
            ))
        probe = probe_prompt_segmentation_asset(managed_torch_home())
        if probe["status"] != "valid":
            raise RuntimeError(
                QCoreApplication.translate(
                    "LearningMessages",
                    "MobileSAM не установлен или не прошёл проверку SHA-256.",
                )
            )
        if workspace._ml_runtime_status != "valid":
            raise RuntimeError(
                QCoreApplication.translate(
                    "LearningMessages",
                    "ML-компоненты Screph не готовы. Откройте компоненты и зависимости в "
                    "панели обучения.",
                )
            )
        command = tuple(
            workspace._runtime_dependency_service.python_command_for_component(
                "ml.runtime"
            )
        )
        if not command:
            raise RuntimeError("ML runtime did not provide a Python command")
        sample = store.get_sample(sample_id)
        image_path = artifacts.resolve_ref(sample.artifact_ref).resolve(strict=True)
        model_path = prompt_segmentation_checkpoint_path(managed_torch_home()).resolve(
            strict=True
        )
        points = [[float(x), float(y), int(label)] for x, y, label in prompt.points]
        box = [float(value) for value in prompt.box] if prompt.box is not None else None
        spec = {
            "format": PROMPT_SEGMENTATION_SPEC_FORMAT,
            "image_path": str(image_path),
            "image_content_sha256": sample.content_sha256,
            "width": sample.width,
            "height": sample.height,
            "model_path": str(model_path),
            "model_digest": MOBILE_SAM_ASSET.digest,
            "model_asset_id": MOBILE_SAM_ASSET.asset_id,
            "provider_ref": MOBILE_SAM_ASSET.provider_ref,
            "device": workspace.training_panel.inference_device,
            "points": points,
            "box": box,
        }
        workspace._clear_segmentation_proposals()
        workspace._pending_prompt_segmentation = {
            "draft_id": store.draft_id,
            "draft_revision": store.revision,
            "sample_id": sample.sample_id,
            "artifact_ref": sample.artifact_ref,
            "content_sha256": sample.content_sha256,
            "width": sample.width,
            "height": sample.height,
            "class_id": class_id,
            "image_path": str(image_path),
            "points": points,
            "box": box,
        }
        workspace._job_kind = "prompt-segmentation"
        workspace.segmentation_panel.set_prompt_inference_busy(
            True,
            QCoreApplication.translate(
                "LearningMessages",
                "MobileSAM создаёт временную маску в локальном ML-процессе…",
            ),
        )
        operation = MlProcessOperation()
        job = workspace._inference_preview_job
        workspace._job_controller.start(
            "learning.segmentation.prompt",
            lambda request, token: operation.execute(
                request, token,
                lambda: job(command, spec, token, operation),
            ),
            context_revision=workspace._job_context_revision(),
            resource=operation,
        )
    except Exception as error:
        workspace._job_kind = ""
        workspace._pending_prompt_segmentation = None
        workspace.segmentation_panel.set_prompt_inference_busy(False)
        workspace._show_operation_failure(str(error))


def publish_prompt_model_manifest(
    workspace: LearningWorkspaceCoordinator,
    artifacts: ArtifactStore,
) -> tuple[str, str]:
    payload = prompt_segmentation_model_manifest()
    expected_digest = (
        "sha256:" + hashlib.sha256(canonical_json_bytes(payload)).hexdigest()
    )
    current_digest = artifacts.current_digest(_PROMPT_MODEL_MANIFEST_REF)
    if current_digest is None:
        record = artifacts.write_json(
            _PROMPT_MODEL_MANIFEST_REF,
            payload,
            producer="learning_workspace.prompt_segmentation",
        )
        current_digest = record.content_sha256
    if current_digest != expected_digest:
        raise RuntimeError("MobileSAM model manifest changed")
    return _PROMPT_MODEL_MANIFEST_REF, expected_digest


def publish_prompt_segmentation_result(
    workspace: LearningWorkspaceCoordinator, payload: object
) -> None:
    store = workspace._store
    artifacts = workspace._artifacts
    pending = workspace._pending_prompt_segmentation
    if (
        not isinstance(store, SegmentationDraftStore)
        or artifacts is None
        or not isinstance(pending, Mapping)
        or not isinstance(payload, Mapping)
        or payload.get("format") != PROMPT_SEGMENTATION_RESULT_FORMAT
        or payload.get("purpose") != "human_reviewed_prompt_proposal"
        or payload.get("model_asset_id") != MOBILE_SAM_ASSET.asset_id
        or payload.get("model_digest") != MOBILE_SAM_ASSET.digest
        or payload.get("provider_ref") != MOBILE_SAM_ASSET.provider_ref
    ):
        raise RuntimeError(QCoreApplication.translate(
            "LearningMessages",
            "Результат MobileSAM не соответствует запросу",
        ))
    sample_id = str(pending["sample_id"])
    sample = store.get_sample(sample_id)
    if (
        store.draft_id != pending["draft_id"]
        or store.revision != pending["draft_revision"]
        or sample.artifact_ref != pending["artifact_ref"]
        or sample.content_sha256 != pending["content_sha256"]
        or sample.width != pending["width"]
        or sample.height != pending["height"]
        or payload.get("image_path") != pending["image_path"]
        or payload.get("image_content_sha256") != sample.content_sha256
        or payload.get("width") != sample.width
        or payload.get("height") != sample.height
    ):
        raise RuntimeError(
            QCoreApplication.translate(
                "LearningMessages",
                "Изображение или черновик изменились во время MobileSAM inference",
            )
        )
    class_id = str(pending["class_id"])
    if class_id not in {item.class_id for item in store.list_classes()}:
        raise RuntimeError(QCoreApplication.translate(
            "LearningMessages",
            "Выбранный класс маски больше не существует",
        ))
    raw_mask = payload.get("mask")
    if not isinstance(raw_mask, Mapping):
        raise RuntimeError(QCoreApplication.translate(
            "LearningMessages",
            "MobileSAM не вернул маску",
        ))
    origin_x, origin_y, crop = decode_instance_mask_transport(raw_mask)
    mask = place_instance_mask_crop(
        crop,
        origin_x=origin_x,
        origin_y=origin_y,
        width=sample.width,
        height=sample.height,
    )
    confidence = payload.get("confidence")
    if (
        isinstance(confidence, bool)
        or not isinstance(confidence, (int, float))
        or not 0.0 <= float(confidence) <= 1.0
    ):
        raise RuntimeError(QCoreApplication.translate(
            "LearningMessages",
            "MobileSAM вернул некорректную оценку маски",
        ))
    model_manifest_ref, model_manifest_digest = (
        workspace._publish_prompt_model_manifest(artifacts)
    )
    proposal_set = create_segmentation_proposal_set(
        artifacts,
        draft_id=store.draft_id,
        draft_revision=store.revision,
        sample_inputs=(
            {
                "sample_id": sample.sample_id,
                "artifact_ref": sample.artifact_ref,
                "content_sha256": sample.content_sha256,
                "width": sample.width,
                "height": sample.height,
            },
        ),
        model_id=MOBILE_SAM_ASSET.asset_id,
        model_manifest_ref=model_manifest_ref,
        model_manifest_digest=model_manifest_digest,
        provider_ref=MOBILE_SAM_ASSET.provider_ref,
        parameters={
            "interaction": "point-and-box",
            "points": list(pending["points"]),
            "box": pending["box"],
            "device": str(payload.get("device") or ""),
            "latency_ms": float(payload.get("latency_ms") or 0.0),
            "raw_quality_score": float(payload.get("raw_quality_score", confidence)),
            "candidate_selection": "highest_predicted_iou",
            "multimask_output": True,
        },
        proposals=(
            NewSegmentationProposal(
                sample_id=sample.sample_id,
                class_id=class_id,
                confidence=float(confidence),
                mask=mask,
            ),
        ),
    )
    workspace._pending_prompt_segmentation = None
    workspace._refresh_segmentation_proposal_queue()
    workspace._open_queued_segmentation_proposals(proposal_set.manifest_ref)
    workspace.segmentation_panel.status_label.setText(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "MobileSAM создал временную маску. Проверьте её на Canvas и "
            "выберите «Принять», «Отклонить» или «Не уверен».",
        )
    )


_PROMPT_MODEL_MANIFEST_REF = (
    "models/foundation/ultralytics-mobile-sam-v8.1.0/manifest.json"
)
