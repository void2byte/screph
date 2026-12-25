"""Finite dataset metadata and reviewed sample workflow tools."""

from copy import deepcopy

from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP

from ai_agent.contracts import ActionRiskLevel, ActionSpec


READ_BINDING = {
    "dataset_ref": {"type": "string", "pattern": "^[a-f0-9]{32}$"},
    "expected_revision": {"type": "integer", "minimum": 0},
}
SAMPLE_IDS = {"type": "array", "minItems": 1, "maxItems": 200, "uniqueItems": True,
              "items": {"type": "string", "minLength": 1, "maxLength": 240}}
WORKFLOW_OPERATIONS = {
    "learning.set_sample_labels": ("label", "class_id"),
    "learning.set_samples_excluded": ("excluded", "excluded"),
    "learning.set_samples_review": ("review", "review_state"),
}


def learning_workspace_specs() -> tuple[ActionSpec, ...]:
    definitions = (
        ("learning.inspect_dataset", QT_TRANSLATE_NOOP(
            "AgentLearningWorkspace",
            "Прочитать состояние датасета",
        ), {}, (), False,
         "Inspect the currently selected Learning dataset metadata and workflow operations. "
         "Returns dataset_ref and revision for subsequent reads and reviewed edits. No pixels, paths or training."),
        ("learning.list_dataset_classes", QT_TRANSLATE_NOOP(
            "AgentLearningWorkspace",
            "Прочитать классы датасета",
        ), READ_BINDING, tuple(READ_BINDING), False,
         "Read the bound dataset's existing class IDs, names and colors, at the inspected revision."),
        ("learning.list_dataset_samples", QT_TRANSLATE_NOOP(
            "AgentLearningWorkspace",
            "Прочитать образцы датасета",
        ), {
            **READ_BINDING, "after_ordinal": {"type": "integer", "minimum": -1},
            "limit": {"type": "integer", "minimum": 1, "maximum": 200}}, tuple(READ_BINDING), False,
         "Read a bounded metadata page of samples and label/excluded/review states. "
         "Use next_after_ordinal for the next page with the same dataset_ref and revision. No media or source paths."),
        ("learning.set_sample_labels", QT_TRANSLATE_NOOP(
            "AgentLearningWorkspace",
            "Назначить классы образцам",
        ), {
            **READ_BINDING, "sample_ids": SAMPLE_IDS,
            "class_id": {"type": ["string", "null"], "minLength": 1, "maxLength": 240}},
         (*READ_BINDING, "sample_ids", "class_id"), True,
         "Prepare classification labels for 1..200 existing samples. Use an existing class ID or null to clear labels. "
         "Classification only; changing labels is not QA approval."),
        ("learning.set_samples_excluded", QT_TRANSLATE_NOOP(
            "AgentLearningWorkspace",
            "Изменить исключение образцов",
        ), {
            **READ_BINDING, "sample_ids": SAMPLE_IDS, "excluded": {"type": "boolean"}},
         (*READ_BINDING, "sample_ids", "excluded"), True,
         "Prepare excluded status for 1..200 existing classification, detection or segmentation samples. "
         "Does not delete media or change annotations."),
        ("learning.set_samples_review", QT_TRANSLATE_NOOP(
            "AgentLearningWorkspace",
            "Изменить статус проверки образцов",
        ), {
            **READ_BINDING, "sample_ids": SAMPLE_IDS,
            "review_state": {"enum": ["unreviewed", "needs_review", "approved"]}},
         (*READ_BINDING, "sample_ids", "review_state"), True,
         "Prepare QA review state for 1..200 existing classification, detection or segmentation samples. "
         "Approval requires explicit human review and the dataset owner's annotation validity checks."),
    )
    return tuple(ActionSpec(kind=kind, competence="model_training", adapter_key="learning_workspace",
        title=QCoreApplication.translate("AgentLearningWorkspace", title),
        summary=description + (" Requires one-use preview and explicit confirmation at the exact inspected dataset revision."
                               if mutation else ""),
        risk_level=ActionRiskLevel.MEDIUM if mutation else ActionRiskLevel.READ_ONLY,
        permission_required=mutation,
        input_schema={"type": "object", "additionalProperties": False,
                      "properties": deepcopy(fields), "required": list(required)})
        for kind, title, fields, required, mutation, description in definitions)
