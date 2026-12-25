"""Segmentation proposal jobs.

The workspace argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QMessageBox

from learning_data import (
    INSTANCE_SEGMENTATION_TASK_REF,
    NewSegmentationProposal,
    SegmentationDraftStore,
    SegmentationProposalDecisionKind,
    SegmentationSceneDisposition,
    create_segmentation_proposal_set,
    decode_instance_mask_transport,
    list_segmentation_proposal_sets,
    load_segmentation_proposal_decisions,
    place_instance_mask_crop,
)
from project_core import ArtifactStore
from training_experiments import load_promoted_model_catalog
from training_experiments.inference_worker import (
    INFERENCE_RESULT_FORMAT,
    INFERENCE_SPEC_FORMAT,
    MAX_PREVIEW_IMAGES,
)
from ..ml_process_jobs import MlProcessOperation

if TYPE_CHECKING:
    from ..coordinator import LearningWorkspaceCoordinator

from . import inference


def request_segmentation_proposals(workspace: LearningWorkspaceCoordinator) -> None:
    if not workspace._mode_action_available("annotation.ai_mask_proposals", task_ref=workspace.training_panel.training_task_ref):
        return
    store = workspace._store
    artifacts = workspace._artifacts
    current_sample_id = workspace.canvas_adapter.current_sample_id
    if (
        not isinstance(store, SegmentationDraftStore)
        or artifacts is None
        or not workspace._active
        or not current_sample_id
        or workspace._job_controller.is_running
    ):
        return
    try:
        catalog_owner = workspace._model_catalog_refresh
        verified = catalog_owner.current_result
        if verified is None or not catalog_owner.matches(verified.request):
            raise RuntimeError(QCoreApplication.translate("LearningWorkspaceCoordinator",
                "Дождитесь успешной проверки каталога моделей проекта."))
        catalog = dict(verified.catalogs)[INSTANCE_SEGMENTATION_TASK_REF]
        model = next(
            (
                item
                for item in catalog.models
                if item.model_id == catalog.active_model_id
            ),
            None,
        )
        if model is None:
            raise RuntimeError(
                QCoreApplication.translate(
                    "LearningMessages",
                    "Нет активной продвинутой модели сегментации. Обучите и продвиньте "
                    "модель через GUI.",
                )
            )
        scope = workspace.segmentation_panel.proposal_scope
        if scope == "current_sample":
            samples = (store.get_sample(current_sample_id),)
        elif scope in {
            "next_unannotated",
            "all_unannotated",
            "current_filter",
        }:
            queued_sample_ids: set[str] = set()
            for proposal_set in list_segmentation_proposal_sets(
                artifacts,
                draft_id=store.draft_id,
            ):
                decisions = load_segmentation_proposal_decisions(
                    artifacts,
                    proposal_set,
                )
                queued_sample_ids.update(
                    proposal.sample_id
                    for proposal in proposal_set.proposals
                    if decisions.get(proposal.proposal_id)
                    in {None, SegmentationProposalDecisionKind.UNSURE}
                )
            selected = []
            after_ordinal = -1
            limit = MAX_PREVIEW_IMAGES if scope == "next_unannotated" else None
            sample_query = (
                workspace.segmentation_panel.sample_filter_query()
                if scope == "current_filter"
                else {
                    "disposition": (SegmentationSceneDisposition.UNANNOTATED),
                    "excluded": False,
                }
            )
            while limit is None or len(selected) < limit:
                page = store.list_samples(
                    after_ordinal=after_ordinal,
                    limit=500,
                    **sample_query,
                )
                if not page:
                    break
                selected.extend(
                    item
                    for item in page
                    if not item.state.excluded
                    and item.sample_id not in queued_sample_ids
                )
                after_ordinal = page[-1].ordinal
            samples = tuple(selected if limit is None else selected[:limit])
            if not samples:
                raise RuntimeError(
                    QCoreApplication.translate(
                        "LearningMessages",
                        "В выбранном охвате нет активных изображений без ожидающих "
                        "проверки предложений",
                    )
                )
        else:
            raise RuntimeError(QCoreApplication.translate(
                "LearningMessages",
                "Неизвестный охват предложений модели",
            ))
        if (
            scope in {"all_unannotated", "current_filter"}
            and len(samples) > MAX_PREVIEW_IMAGES
        ):
            answer = QMessageBox.question(
                workspace._main_window,
                QCoreApplication.translate(
                    "LearningWorkspaceCoordinator",
                    "Пакетные предложения модели",
                ),
                QCoreApplication.translate(
                    "LearningWorkspaceCoordinator",
                    "Модель обработает {sample_count} изображений пакетами "
                    "по {batch_size}. Завершённые пакеты будут сохраняться "
                    "сразу, а процесс можно остановить. Продолжить?",
                ).format(
                    sample_count=len(samples),
                    batch_size=MAX_PREVIEW_IMAGES,
                ),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        command = tuple(
            workspace._runtime_dependency_service.python_command_for_component(
                "ml.runtime"
            )
        )
        if not command:
            raise RuntimeError("ML runtime did not provide a Python command")
        batch_id = f"proposal-batch:{uuid4().hex}"
        batch_spec = {
            "artifact_root": str(artifacts.root_dir),
            "batch_id": batch_id,
            "draft_id": store.draft_id,
            "draft_revision": store.revision,
            "model_id": model.model_id,
            "model_manifest_ref": model.manifest_ref,
            "model_manifest_digest": model.manifest_digest,
            "provider_ref": "torchvision.maskrcnn-resnet50-fpn.v2",
            "scope": scope,
            "device": workspace.training_panel.inference_device,
            "class_ids": [definition.class_id for definition in store.list_classes()],
            "samples": [
                {
                    "sample_id": sample.sample_id,
                    "artifact_ref": sample.artifact_ref,
                    "content_sha256": sample.content_sha256,
                    "width": sample.width,
                    "height": sample.height,
                    "image_path": str(artifacts.resolve_ref(sample.artifact_ref)),
                    "existing_signatures": [
                        [instance.class_id, instance.mask_sha256]
                        for instance in (
                            store.list_instances(sample.sample_id)
                            if sample.state.instance_count
                            else ()
                        )
                    ],
                }
                for sample in samples
            ],
        }
        workspace._clear_segmentation_proposals()
        workspace._pending_segmentation_proposal_sample_ids = tuple(
            sample.sample_id for sample in samples
        )
        workspace._pending_segmentation_proposal_revision = store.revision
        workspace._pending_segmentation_proposal_model = model
        workspace._pending_segmentation_proposal_scope = scope
        workspace._segmentation_proposal_processed_count = 0
        workspace._segmentation_proposal_total_count = len(samples)
        workspace._segmentation_proposal_created_count = 0
        workspace._job_kind = "segmentation-proposals"
        workspace.segmentation_panel.set_proposal_busy(
            True,
            QCoreApplication.translate(
                "LearningMessages",
                "Эксперимент: модель локально обрабатывает изображений: {count}…",
            ).format(count=len(samples)),
        )
        operation = MlProcessOperation()
        job = workspace._segmentation_proposal_batch_job
        progress = workspace.segmentation_proposal_progress.emit
        workspace._job_controller.start(
            "learning.segmentation.proposals",
            lambda request, token: operation.execute(
                request, token,
                lambda: job(command, batch_spec, token, progress, operation),
            ),
            context_revision=workspace._job_context_revision(),
            resource=operation,
        )
    except Exception as error:
        workspace._job_kind = ""
        workspace.segmentation_panel.set_proposal_busy(False)
        workspace._pending_segmentation_proposal_sample_ids = ()
        workspace._pending_segmentation_proposal_revision = -1
        workspace._pending_segmentation_proposal_model = None
        workspace._pending_segmentation_proposal_scope = ""
        workspace._segmentation_proposal_processed_count = 0
        workspace._segmentation_proposal_total_count = 0
        workspace._segmentation_proposal_created_count = 0
        workspace._show_operation_failure(str(error))


def cancel_segmentation_proposals(workspace: LearningWorkspaceCoordinator) -> None:
    if workspace._job_kind == "segmentation-proposals":
        workspace._job_controller.cancel(
            QCoreApplication.translate(
                "LearningMessages",
                "Создание предложений остановлено пользователем.",
            )
        )
        if workspace._job_controller.cleanup_error_code:
            workspace._job_controller.retry_cleanup()


def segmentation_proposal_batch_job(
    command: Sequence[str],
    batch_spec: Mapping[str, object],
    token,
    progress: Callable[[int, int, int], object],
    operation: MlProcessOperation,
) -> dict[str, object]:
    raw_samples = batch_spec.get("samples")
    if not isinstance(raw_samples, list) or not raw_samples:
        raise RuntimeError("Proposal batch does not contain images")
    artifacts = ArtifactStore(
        Path(str(batch_spec["artifact_root"])).resolve(strict=True)
    )
    token.checkpoint()
    catalog = load_promoted_model_catalog(artifacts.root_dir, task_ref=INSTANCE_SEGMENTATION_TASK_REF)
    selected = next((item for item in catalog.models if item.model_id == batch_spec["model_id"]), None)
    if (selected is None or catalog.active_model_id != selected.model_id
            or selected.manifest_ref != batch_spec["model_manifest_ref"]
            or selected.manifest_digest != batch_spec["model_manifest_digest"]):
        raise RuntimeError("Segmentation proposal model changed before worker validation")
    token.checkpoint()
    records: list[dict[str, object]] = []
    proposal_count = 0
    total = len(raw_samples)
    for start in range(0, total, MAX_PREVIEW_IMAGES):
        token.checkpoint()
        chunk = raw_samples[start : start + MAX_PREVIEW_IMAGES]
        worker_spec = {
            "format": INFERENCE_SPEC_FORMAT,
            "artifact_root": str(artifacts.root_dir),
            "model_manifest_ref": batch_spec["model_manifest_ref"],
            "model_manifest_digest": batch_spec["model_manifest_digest"],
            "image_paths": [str(item["image_path"]) for item in chunk],
            "device": batch_spec["device"],
        }
        chunk_records = inference.inference_preview_job(
            command,
            worker_spec,
            token,
            operation,
            post_cleanup=lambda payload: publish_segmentation_proposal_chunk(
                artifacts, batch_spec=batch_spec, samples=chunk, payload=payload,
                chunk_index=start // MAX_PREVIEW_IMAGES,
            ),
        )
        records.extend(chunk_records)
        proposal_count += sum(int(item["proposal_count"]) for item in chunk_records)
        processed = min(start + len(chunk), total)
        progress(processed, total, proposal_count)
        token.checkpoint()
    return {
        "format": _SEGMENTATION_PROPOSAL_BATCH_RESULT_FORMAT,
        "batch_id": str(batch_spec["batch_id"]),
        "scope": str(batch_spec["scope"]),
        "model_id": str(batch_spec["model_id"]),
        "processed_count": total,
        "proposal_count": proposal_count,
        "proposal_sets": records,
    }


def publish_segmentation_proposal_chunk(
    artifacts: ArtifactStore,
    *,
    batch_spec: Mapping[str, object],
    samples: Sequence[Mapping[str, object]],
    payload: Mapping[str, object],
    chunk_index: int,
) -> tuple[dict[str, object], ...]:
    if (
        payload.get("format") != INFERENCE_RESULT_FORMAT
        or payload.get("purpose") != "interactive_preview_not_evaluation"
        or payload.get("task_ref") != INSTANCE_SEGMENTATION_TASK_REF
        or payload.get("model_id") != batch_spec.get("model_id")
    ):
        raise RuntimeError(QCoreApplication.translate(
            "LearningMessages",
            "Результат предложений не соответствует активной модели",
        ))
    results = payload.get("results")
    if (
        not isinstance(results, list)
        or len(results) != len(samples)
        or not all(isinstance(item, Mapping) for item in results)
    ):
        raise RuntimeError(QCoreApplication.translate(
            "LearningMessages",
            "Модель вернула неполный пакет предложений",
        ))
    samples_by_path = {
        Path(str(sample["image_path"])).resolve(strict=True): sample
        for sample in samples
    }
    results_by_path: dict[Path, Mapping[str, object]] = {}
    for result in results:
        result_path = Path(str(result.get("image_path") or "")).resolve(strict=True)
        if result_path not in samples_by_path or result_path in results_by_path:
            raise RuntimeError(QCoreApplication.translate(
                "LearningMessages",
                "Результат предложений относится к другому изображению",
            ))
        results_by_path[result_path] = result
    class_ids = {str(item) for item in batch_spec["class_ids"]}
    records: list[dict[str, object]] = []
    for image_path, sample in samples_by_path.items():
        result = results_by_path[image_path]
        width = int(sample["width"])
        height = int(sample["height"])
        if (
            int(result.get("width", -1)) != width
            or int(result.get("height", -1)) != height
        ):
            raise RuntimeError(
                QCoreApplication.translate(
                    "LearningMessages",
                    "Размер результата предложений не совпадает с изображением",
                )
            )
        predictions = result.get("predictions")
        if not isinstance(predictions, list) or not all(
            isinstance(item, Mapping) for item in predictions
        ):
            raise RuntimeError(QCoreApplication.translate(
                "LearningMessages",
                "Модель вернула неверный список предложений",
            ))
        existing_signatures = {
            (str(item[0]), str(item[1])) for item in sample["existing_signatures"]
        }
        candidates: list[NewSegmentationProposal] = []
        for prediction in predictions:
            class_id = str(prediction.get("class_id") or "")
            if class_id not in class_ids:
                raise RuntimeError(
                    QCoreApplication.translate(
                        "LearningMessages",
                        "Модель предложила отсутствующий в черновике класс: {class_id}",
                    ).format(class_id=class_id)
                )
            origin_x, origin_y, crop = decode_instance_mask_transport(
                prediction["mask"]
            )
            mask = place_instance_mask_crop(
                crop,
                origin_x=origin_x,
                origin_y=origin_y,
                width=width,
                height=height,
            )
            mask_digest = "sha256:" + hashlib.sha256(mask.to_bytes()).hexdigest()
            if (class_id, mask_digest) in existing_signatures:
                continue
            candidates.append(
                NewSegmentationProposal(
                    sample_id=str(sample["sample_id"]),
                    class_id=class_id,
                    confidence=float(prediction["confidence"]),
                    mask=mask,
                )
            )
        proposal_set = create_segmentation_proposal_set(
            artifacts,
            draft_id=str(batch_spec["draft_id"]),
            draft_revision=int(batch_spec["draft_revision"]),
            sample_inputs=(
                {
                    "sample_id": str(sample["sample_id"]),
                    "artifact_ref": str(sample["artifact_ref"]),
                    "content_sha256": str(sample["content_sha256"]),
                    "width": width,
                    "height": height,
                },
            ),
            model_id=str(batch_spec["model_id"]),
            model_manifest_ref=str(batch_spec["model_manifest_ref"]),
            model_manifest_digest=str(batch_spec["model_manifest_digest"]),
            provider_ref=str(batch_spec["provider_ref"]),
            parameters={
                "batch_id": str(batch_spec["batch_id"]),
                "chunk_index": int(chunk_index),
                "device": str(payload.get("device") or ""),
                "mask_threshold": 0.5,
                "minimum_detection_score": payload.get("minimum_detection_score"),
                "scope": str(batch_spec["scope"]),
            },
            proposals=tuple(candidates),
        )
        records.append(
            {
                "sample_id": str(sample["sample_id"]),
                "manifest_ref": proposal_set.manifest_ref,
                "manifest_digest": proposal_set.manifest_digest,
                "proposal_count": len(proposal_set.proposals),
            }
        )
    return tuple(records)


def on_segmentation_proposal_progress(
    workspace: LearningWorkspaceCoordinator,
    processed: int,
    total: int,
    proposal_count: int,
) -> None:
    if workspace._job_kind != "segmentation-proposals":
        return
    workspace._segmentation_proposal_processed_count = int(processed)
    workspace._segmentation_proposal_total_count = int(total)
    workspace._segmentation_proposal_created_count = int(proposal_count)
    workspace._refresh_segmentation_proposal_queue()
    workspace.segmentation_panel.set_proposal_progress(
        processed,
        total,
        proposal_count,
    )


_SEGMENTATION_PROPOSAL_BATCH_RESULT_FORMAT = (
    "screph.segmentation-proposal-batch-result.v1"
)
