"""Agent tools delegate explicit image tasks to the existing Learning owner."""

from PySide6.QtCore import QCoreApplication

from ..contracts import ActionSpec, ActionRiskLevel, ActionResult, ActionStatus


def dataset_annotation_specs():
    revision = {"type": "string", "pattern": "^[a-f0-9]{64}$"}
    creation_revision = {"type": "string", "pattern": "^[a-f0-9]{64}$"}
    creation = (
        ActionSpec(
            kind="learning.describe_dataset_creation_target",
            competence="model_training", adapter_key="learning_dataset",
            title=QCoreApplication.translate("AgentLearningDatasets", "Подготовка нового датасета"),
            summary="Read Learning scope and task types for creating an empty dataset. This tool sends no images.",
            input_schema={"type": "object", "properties": {}, "additionalProperties": False},
        ),
        ActionSpec(
            kind="learning.create_dataset",
            competence="model_training", adapter_key="learning_dataset",
            title=QCoreApplication.translate("AgentLearningDatasets", "Создать пустой датасет"),
            summary="Preview and create an empty classification, detection, or instance-segmentation dataset with explicit classes. Images are not attached.",
            risk_level=ActionRiskLevel.MEDIUM, permission_required=True,
            input_schema={
                "type": "object", "additionalProperties": False,
                "required": ["expected_revision", "name", "task_ref", "class_names"],
                "properties": {
                    "expected_revision": creation_revision,
                    "name": {"type": "string", "minLength": 1, "maxLength": 160},
                    "description": {"type": "string", "maxLength": 4000},
                    "task_ref": {"enum": ["classification.single_label.v1", "detection.axis_aligned_boxes.v1", "segmentation.instance_masks.v1"]},
                    "class_names": {"type": "array", "minItems": 1, "maxItems": 32, "uniqueItems": True,
                                    "items": {"type": "string", "minLength": 1, "maxLength": 160}},
                },
            },
        ),
    )
    return (*creation,
        ActionSpec(
            kind="learning.describe_annotation_target",
            competence="model_training",
            adapter_key="learning_dataset",
            title=QCoreApplication.translate(
                "AgentLearningDatasets", "Датасет и модели для разметки"
            ),
            summary="Read the current editable dataset, existing class IDs, image-input model routes, and Capture ranges/revisions. This tool sends no images. Read before learning.annotate_images.",
            input_schema={
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
        ),
        ActionSpec(
            kind="learning.annotate_images",
            competence="model_training",
            adapter_key="learning_dataset",
            title=QCoreApplication.translate(
                "AgentLearningDatasets", "Найти объекты и подготовить разметку"
            ),
            summary="Prepare an explicit model job for all unannotated dataset images or specified timeline ranges. Choose existing classes, region shape and an image-input profile/model from the target read. Confirmation sends full images and labeled examples to that model. Results appear in Learning for human selection; accepted images and labels are committed together. Starting the job does not mean annotation or import completed. Use learning.annotation_job_status for progress; never repeatedly poll in a tight loop.",
            risk_level=ActionRiskLevel.MEDIUM,
            permission_required=True,
            needs_screph_agent=True,
            input_schema={
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "expected_revision",
                    "source",
                    "class_ids",
                    "shape",
                    "profile_id",
                    "model_id",
                ],
                "properties": {
                    "expected_revision": revision,
                    "source_revision": revision,
                    "source": {"enum": ["dataset", "timeline"]},
                    "class_ids": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 32,
                        "uniqueItems": True,
                        "items": {"type": "string", "minLength": 1, "maxLength": 160},
                    },
                    "shape": {"enum": ["rect", "ellipse", "polygon"]},
                    "profile_id": {"type": "string", "minLength": 1, "maxLength": 160},
                    "model_id": {"type": "string", "minLength": 1, "maxLength": 256},
                    "instructions": {"type": "string", "maxLength": 4000},
                    "ranges": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 32,
                        "items": {
                            "type": "array",
                            "minItems": 2,
                            "maxItems": 2,
                            "items": {"type": "integer", "minimum": 0},
                        },
                    },
                    "stride": {"type": "integer", "minimum": 1, "maximum": 10000},
                },
                "if": {"properties": {"source": {"const": "timeline"}}},
                "then": {"required": ["ranges", "source_revision"]},
                "else": {
                    "not": {
                        "anyOf": [
                            {"required": ["ranges"]},
                            {"required": ["source_revision"]},
                            {"required": ["stride"]},
                        ]
                    }
                },
            },
        ),
        ActionSpec(
            kind="learning.annotation_job_status",
            competence="model_training",
            adapter_key="learning_dataset",
            title=QCoreApplication.translate(
                "AgentLearningDatasets", "Состояние разметки датасета"
            ),
            summary="Read progress of a job started by learning.annotate_images. Reviewing means proposals are awaiting human selection in Learning; ready is not accepted or approved. Never interpret started/running/preparing as completed.",
            input_schema={
                "type": "object",
                "additionalProperties": False,
                "required": ["job_id"],
                "properties": {
                    "job_id": {"type": "string", "pattern": "^[a-f0-9]{32}$"}
                },
            },
        ),
    )


class LearningDatasetAgentAdapter:
    key = "learning_dataset"

    def __init__(self, host):
        self.host = host

    @property
    def available(self):
        return (
            getattr(
                getattr(self.host, "learning_workspace", None),
                "dataset_assistant",
                None,
            )
            is not None
        )

    def _owner(self):
        if not self.available:
            raise ValueError("Learning workspace is unavailable")
        return self.host.learning_workspace.dataset_assistant

    def preview(self, request, spec):
        return self._run(request, spec, apply=False)

    def apply(self, request, spec):
        return self._run(request, spec, apply=True)

    def discard_preview_token(self, token):
        if self.available:
            self._owner().submissions.discard(token)

    def _run(self, request, spec, *, apply):
        try:
            owner = self._owner()
            if spec.kind == "learning.describe_annotation_target":
                output = owner.submissions.describe()
            elif spec.kind == "learning.describe_dataset_creation_target":
                output = owner.submissions.creation.describe()
            elif spec.kind == "learning.annotation_job_status":
                output = owner.task_status(request.input_payload["job_id"])
            elif spec.kind == "learning.annotate_images":
                if not apply:
                    token, preview = owner.submissions.prepare(request.input_payload)
                    return ActionResult(
                        status=ActionStatus.PREVIEW,
                        kind=spec.kind,
                        competence=spec.competence,
                        preview_payload=preview,
                        preview_token=token,
                        requires_confirmation=True,
                        message=QCoreApplication.translate(
                            "AgentLearningDatasets",
                            "Изображений для обработки: {count}. Подтверждение отправит их выбранной модели; результаты нужно будет просмотреть в Обучении моделей.",
                        ).format(count=preview["image_count"]),
                    )
                output = owner.submissions.apply(
                    request.preview_token, request.input_payload
                )
            elif spec.kind == "learning.create_dataset":
                if not apply:
                    token, preview = owner.submissions.creation.prepare(request.input_payload)
                    return ActionResult(
                        status=ActionStatus.PREVIEW, kind=spec.kind,
                        competence=spec.competence, preview_payload=preview,
                        preview_token=token, requires_confirmation=True,
                    )
                output = owner.submissions.creation.apply(
                    request.preview_token, request.input_payload
                )
            else:
                return ActionResult.unsupported_action(
                    kind=spec.kind, competence=spec.competence, adapter_key=self.key
                )
            return ActionResult(
                status=ActionStatus.APPLIED,
                kind=spec.kind,
                competence=spec.competence,
                output_payload=output,
                message=(
                    QCoreApplication.translate(
                        "AgentLearningDatasets",
                        "Задача разметки запущена. Результаты появятся в Обучении моделей для просмотра.",
                    )
                    if spec.kind == "learning.annotate_images"
                    else ""
                ),
            )
        except (ValueError, RuntimeError, KeyError) as error:
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.learning.dataset_task_unavailable",
                message=QCoreApplication.translate(
                    "AgentLearningDatasets",
                    "Не удалось подготовить задачу датасета. Проверьте источник, классы, модель и разрешения на изображения.",
                ),
                details={"reason": str(error)},
            )
