"""Program-mode policy for the shared model-training vertical.

The module is deliberately Qt-free and does not import the Selector mode
implementation.  Desktop composition passes the canonical ProgramMode value;
this owner resolves it strictly and never falls back to General.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Mapping

from .execution import LOCAL_EXECUTOR, RAY_EXECUTOR
from .model_catalog import (
    CLASSIFICATION_TASK_REF,
    DETECTION_TASK_REF,
    INSTANCE_SEGMENTATION_TASK_REF,
    TRAINING_MODEL_DEFINITIONS,
    TrainingModelDefinition,
    TrainingModelQualification,
    recommended_model_for_task,
    training_model_definition,
    training_models_for_task,
)

GENERAL_PROGRAM_MODE_ID = "general"
GUI_AUTOMATION_PROGRAM_MODE_ID = "gui_automation"
INDUSTRIAL_PROGRAM_MODE_ID = "industrial"
UAV_PROGRAM_MODE_ID = "uav"
GROUND_ROBOTICS_PROGRAM_MODE_ID = "ground_robotics"

SUPPORTED_TRAINING_PROGRAM_MODE_IDS = (
    GENERAL_PROGRAM_MODE_ID,
    GUI_AUTOMATION_PROGRAM_MODE_ID,
    INDUSTRIAL_PROGRAM_MODE_ID,
    UAV_PROGRAM_MODE_ID,
    GROUND_ROBOTICS_PROGRAM_MODE_ID,
)

TRAINING_TASK_REFS = (
    CLASSIFICATION_TASK_REF,
    DETECTION_TASK_REF,
    INSTANCE_SEGMENTATION_TASK_REF,
)

VALIDATION_EVALUATION_ID = "validation"
FINAL_LOCKED_TEST_EVALUATION_ID = "final_locked_test"
TRAINING_EVALUATION_IDS = (
    VALIDATION_EVALUATION_ID,
    FINAL_LOCKED_TEST_EVALUATION_ID,
)

QUICK_RECIPE_POLICY_REF = "recipe:quick"
BALANCED_RECIPE_POLICY_REF = "recipe:balanced"
THOROUGH_RECIPE_POLICY_REF = "recipe:thorough"
CUSTOM_RECIPE_POLICY_REF = "recipe:custom"
TRAINING_RECIPE_POLICY_REFS = (
    QUICK_RECIPE_POLICY_REF,
    BALANCED_RECIPE_POLICY_REF,
    THOROUGH_RECIPE_POLICY_REF,
    CUSTOM_RECIPE_POLICY_REF,
)

TRAINING_MODE_POLICY_FORMAT = "screph.training-mode-policy.v1"

GENERAL_DATASET_VALIDATION_POLICY_REF = "dataset-validation:general-v1"
GUI_AUTOMATION_DATASET_VALIDATION_POLICY_REF = "dataset-validation:gui_automation-v1"
INDUSTRIAL_DATASET_VALIDATION_POLICY_REF = "dataset-validation:industrial-v1"
UAV_DATASET_VALIDATION_POLICY_REF = "dataset-validation:uav-v1"
TRAINING_DATASET_VALIDATION_POLICY_REFS = (
    GENERAL_DATASET_VALIDATION_POLICY_REF,
    GUI_AUTOMATION_DATASET_VALIDATION_POLICY_REF,
    INDUSTRIAL_DATASET_VALIDATION_POLICY_REF,
    UAV_DATASET_VALIDATION_POLICY_REF,
)
_DATASET_VALIDATION_POLICY_REF_BY_PROGRAM_MODE: Mapping[str, str] = MappingProxyType(
    {
        GENERAL_PROGRAM_MODE_ID: GENERAL_DATASET_VALIDATION_POLICY_REF,
        GUI_AUTOMATION_PROGRAM_MODE_ID: GUI_AUTOMATION_DATASET_VALIDATION_POLICY_REF,
        INDUSTRIAL_PROGRAM_MODE_ID: INDUSTRIAL_DATASET_VALIDATION_POLICY_REF,
        UAV_PROGRAM_MODE_ID: UAV_DATASET_VALIDATION_POLICY_REF,
    }
)


class TrainingModelExposure(str, Enum):
    FEATURED = "featured"
    CATALOG = "catalog"
    UNAVAILABLE = "unavailable"


class TrainingActionAuthority(str, Enum):
    CURRENT_PROFILE = "current_profile"
    SUBJECT_CONTEXT = "subject_context"
    STATE = "state"
    SAFETY = "safety"


class TrainingSubjectModeRule(str, Enum):
    ORIGIN_CONTEXT = "origin_context"
    TARGET_COMPATIBILITY = "target_compatibility"
    MODE_INDEPENDENT = "mode_independent"


class TrainingActionExposure(str, Enum):
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    RETAINED = "retained"


class TrainingActionDecision(str, Enum):
    ALLOWED = "allowed"
    BLOCKED = "blocked"
    DEFERRED_TO_SUBJECT = "deferred_to_subject"
    DERIVED_FROM_STATE = "derived_from_state"
    SAFETY_RETAINED = "safety_retained"


class TrainingModePolicyError(ValueError):
    """Raised when a strict mode-policy requirement is not satisfied."""


@dataclass(frozen=True, slots=True)
class TrainingActionDefinition:
    action_id: str
    authority: TrainingActionAuthority
    task_refs: tuple[str, ...] = ()
    subject_kind: str = ""
    subject_mode_rule: TrainingSubjectModeRule | None = None
    mutating: bool = False

    def __post_init__(self) -> None:
        if not self.action_id.strip():
            raise ValueError("Training action_id is required")
        if not isinstance(self.authority, TrainingActionAuthority):
            raise TypeError("authority must be TrainingActionAuthority")
        if len(self.task_refs) != len(set(self.task_refs)):
            raise ValueError(f"Duplicate task ref in action {self.action_id!r}")
        unknown_tasks = set(self.task_refs) - set(TRAINING_TASK_REFS)
        if unknown_tasks:
            raise ValueError(
                f"Unknown task refs in action {self.action_id!r}: {unknown_tasks!r}"
            )
        if type(self.mutating) is not bool:
            raise TypeError("mutating must be bool")
        if self.authority is TrainingActionAuthority.SUBJECT_CONTEXT:
            if self.subject_kind not in {
                "run",
                "study",
                "candidate",
                "promoted_model",
            }:
                raise ValueError(
                    f"Subject-owned action {self.action_id!r} requires subject_kind"
                )
            if not isinstance(self.subject_mode_rule, TrainingSubjectModeRule):
                raise TypeError(
                    f"Subject-owned action {self.action_id!r} requires "
                    "subject_mode_rule"
                )
        elif self.subject_kind:
            raise ValueError(
                f"Non-subject action {self.action_id!r} cannot set subject_kind"
            )
        elif self.subject_mode_rule is not None:
            raise ValueError(
                f"Non-subject action {self.action_id!r} cannot set " "subject_mode_rule"
            )


@dataclass(frozen=True, slots=True)
class TrainingActionPolicy:
    action_id: str
    exposure: TrainingActionExposure
    reason_code: str = ""

    def __post_init__(self) -> None:
        if not self.action_id.strip():
            raise ValueError("Training action policy action_id is required")
        if not isinstance(self.exposure, TrainingActionExposure):
            raise TypeError("exposure must be TrainingActionExposure")
        reason = self.reason_code.strip()
        if self.exposure is TrainingActionExposure.UNAVAILABLE and not reason:
            raise ValueError("Unavailable training action requires reason_code")
        if self.exposure is not TrainingActionExposure.UNAVAILABLE and reason:
            raise ValueError("Available/retained action cannot have reason_code")


@dataclass(frozen=True, slots=True)
class TrainingActionDiagnostic:
    program_mode: str
    action_id: str
    authority: TrainingActionAuthority
    exposure: TrainingActionExposure
    task_ref: str
    decision: TrainingActionDecision
    reason_code: str
    subject_kind: str = ""
    subject_mode_rule: TrainingSubjectModeRule | None = None


# Stable product capabilities, not every navigation or undo button. PM-3 binds
# the existing widgets to these IDs. Subject/state/safety actions deliberately
# remain outside the current-mode allowlist so a mode switch cannot hide
# inspection or cancellation for an already existing run/model.
CORE_TRAINING_ACTION_DEFINITIONS = (
    TrainingActionDefinition(
        "dataset.create",
        TrainingActionAuthority.CURRENT_PROFILE,
        TRAINING_TASK_REFS,
        mutating=True,
    ),
    TrainingActionDefinition(
        "dataset.import.files",
        TrainingActionAuthority.CURRENT_PROFILE,
        TRAINING_TASK_REFS,
        mutating=True,
    ),
    TrainingActionDefinition(
        "dataset.import.folder",
        TrainingActionAuthority.CURRENT_PROFILE,
        TRAINING_TASK_REFS,
        mutating=True,
    ),
    TrainingActionDefinition(
        "dataset.import.canvas",
        TrainingActionAuthority.CURRENT_PROFILE,
        TRAINING_TASK_REFS,
        mutating=True,
    ),
    TrainingActionDefinition(
        "dataset.import.capture_timeline",
        TrainingActionAuthority.CURRENT_PROFILE,
        TRAINING_TASK_REFS,
        mutating=True,
    ),
    TrainingActionDefinition(
        "dataset.demo.open",
        TrainingActionAuthority.CURRENT_PROFILE,
        (CLASSIFICATION_TASK_REF,),
        mutating=True,
    ),
    TrainingActionDefinition(
        "training.demo_suite.run",
        TrainingActionAuthority.CURRENT_PROFILE,
        (CLASSIFICATION_TASK_REF,),
        mutating=True,
    ),
    TrainingActionDefinition(
        "training.environment.prepare",
        TrainingActionAuthority.CURRENT_PROFILE,
    ),
    TrainingActionDefinition(
        "annotation.manual",
        TrainingActionAuthority.CURRENT_PROFILE,
        TRAINING_TASK_REFS,
        mutating=True,
    ),
    TrainingActionDefinition(
        "annotation.import.coco",
        TrainingActionAuthority.CURRENT_PROFILE,
        (DETECTION_TASK_REF, INSTANCE_SEGMENTATION_TASK_REF),
        mutating=True,
    ),
    TrainingActionDefinition(
        "annotation.import.yolo",
        TrainingActionAuthority.CURRENT_PROFILE,
        (DETECTION_TASK_REF,),
        mutating=True,
    ),
    TrainingActionDefinition(
        "annotation.export.coco",
        TrainingActionAuthority.CURRENT_PROFILE,
        (DETECTION_TASK_REF, INSTANCE_SEGMENTATION_TASK_REF),
    ),
    TrainingActionDefinition(
        "annotation.export.yolo",
        TrainingActionAuthority.CURRENT_PROFILE,
        (DETECTION_TASK_REF,),
    ),
    TrainingActionDefinition(
        "annotation.review",
        TrainingActionAuthority.CURRENT_PROFILE,
        TRAINING_TASK_REFS,
        mutating=True,
    ),
    TrainingActionDefinition(
        "annotation.ai_mask_proposals",
        TrainingActionAuthority.CURRENT_PROFILE,
        (INSTANCE_SEGMENTATION_TASK_REF,),
        mutating=True,
    ),
    TrainingActionDefinition(
        "annotation.propagate",
        TrainingActionAuthority.CURRENT_PROFILE,
        (INSTANCE_SEGMENTATION_TASK_REF,),
        mutating=True,
    ),
    TrainingActionDefinition(
        "dataset.freeze",
        TrainingActionAuthority.CURRENT_PROFILE,
        TRAINING_TASK_REFS,
        mutating=True,
    ),
    TrainingActionDefinition(
        "training.preprocessing_preview",
        TrainingActionAuthority.CURRENT_PROFILE,
        TRAINING_TASK_REFS,
    ),
    TrainingActionDefinition(
        "training.recipe.advise",
        TrainingActionAuthority.CURRENT_PROFILE,
        TRAINING_TASK_REFS,
    ),
    TrainingActionDefinition(
        "training.start",
        TrainingActionAuthority.CURRENT_PROFILE,
        TRAINING_TASK_REFS,
        mutating=True,
    ),
    TrainingActionDefinition(
        "training.tuning.study.start",
        TrainingActionAuthority.CURRENT_PROFILE,
        TRAINING_TASK_REFS,
        mutating=True,
    ),
    TrainingActionDefinition(
        "training.tuning.recommendation.apply",
        TrainingActionAuthority.CURRENT_PROFILE,
        TRAINING_TASK_REFS,
        mutating=True,
    ),
    TrainingActionDefinition(
        "execution.ray",
        TrainingActionAuthority.CURRENT_PROFILE,
        (CLASSIFICATION_TASK_REF,),
    ),
    TrainingActionDefinition(
        "model.catalog.customize",
        TrainingActionAuthority.CURRENT_PROFILE,
        TRAINING_TASK_REFS,
        mutating=True,
    ),
    TrainingActionDefinition(
        "project.snapshot.export",
        TrainingActionAuthority.STATE,
    ),
    TrainingActionDefinition(
        "training.history",
        TrainingActionAuthority.STATE,
    ),
    TrainingActionDefinition(
        "training.compare",
        TrainingActionAuthority.STATE,
    ),
    TrainingActionDefinition(
        "training.cancel",
        TrainingActionAuthority.SAFETY,
        subject_kind="",
        mutating=True,
    ),
    TrainingActionDefinition(
        "training.tuning.study.cancel",
        TrainingActionAuthority.SAFETY,
        subject_kind="",
        mutating=True,
    ),
    TrainingActionDefinition(
        "training.resume",
        TrainingActionAuthority.SUBJECT_CONTEXT,
        subject_kind="run",
        subject_mode_rule=TrainingSubjectModeRule.ORIGIN_CONTEXT,
        mutating=True,
    ),
    TrainingActionDefinition(
        "training.run_snapshot.export",
        TrainingActionAuthority.SUBJECT_CONTEXT,
        subject_kind="run",
        subject_mode_rule=TrainingSubjectModeRule.MODE_INDEPENDENT,
    ),
    TrainingActionDefinition(
        "training.runtime_observer",
        TrainingActionAuthority.SUBJECT_CONTEXT,
        subject_kind="run",
        subject_mode_rule=TrainingSubjectModeRule.ORIGIN_CONTEXT,
    ),
    TrainingActionDefinition(
        "training.tuning.study.inspect",
        TrainingActionAuthority.SUBJECT_CONTEXT,
        subject_kind="study",
        subject_mode_rule=TrainingSubjectModeRule.ORIGIN_CONTEXT,
    ),
    TrainingActionDefinition(
        "training.correct_errors",
        TrainingActionAuthority.SUBJECT_CONTEXT,
        subject_kind="candidate",
        subject_mode_rule=TrainingSubjectModeRule.ORIGIN_CONTEXT,
        mutating=True,
    ),
    TrainingActionDefinition(
        "evaluation.final_locked_test",
        TrainingActionAuthority.SUBJECT_CONTEXT,
        subject_kind="candidate",
        subject_mode_rule=TrainingSubjectModeRule.ORIGIN_CONTEXT,
        mutating=True,
    ),
    TrainingActionDefinition(
        "model.promote",
        TrainingActionAuthority.SUBJECT_CONTEXT,
        subject_kind="candidate",
        subject_mode_rule=TrainingSubjectModeRule.ORIGIN_CONTEXT,
        mutating=True,
    ),
    TrainingActionDefinition(
        "model.candidate_runtime_workbench",
        TrainingActionAuthority.SUBJECT_CONTEXT,
        subject_kind="candidate",
        subject_mode_rule=TrainingSubjectModeRule.ORIGIN_CONTEXT,
    ),
    TrainingActionDefinition(
        "model.activate",
        TrainingActionAuthority.SUBJECT_CONTEXT,
        subject_kind="promoted_model",
        subject_mode_rule=TrainingSubjectModeRule.TARGET_COMPATIBILITY,
        mutating=True,
    ),
    TrainingActionDefinition(
        "model.export",
        TrainingActionAuthority.SUBJECT_CONTEXT,
        subject_kind="promoted_model",
        subject_mode_rule=TrainingSubjectModeRule.MODE_INDEPENDENT,
    ),
    TrainingActionDefinition(
        "model.application_profile",
        TrainingActionAuthority.SUBJECT_CONTEXT,
        subject_kind="promoted_model",
        subject_mode_rule=TrainingSubjectModeRule.MODE_INDEPENDENT,
        mutating=True,
    ),
    TrainingActionDefinition(
        "model.inference_preview",
        TrainingActionAuthority.SUBJECT_CONTEXT,
        subject_kind="promoted_model",
        subject_mode_rule=TrainingSubjectModeRule.TARGET_COMPATIBILITY,
    ),
    TrainingActionDefinition(
        "model.runtime_workbench",
        TrainingActionAuthority.SUBJECT_CONTEXT,
        subject_kind="promoted_model",
        subject_mode_rule=TrainingSubjectModeRule.TARGET_COMPATIBILITY,
    ),
)

CORE_TRAINING_ACTION_IDS = tuple(
    item.action_id for item in CORE_TRAINING_ACTION_DEFINITIONS
)
_ACTION_DEFINITION_BY_ID: Mapping[str, TrainingActionDefinition] = MappingProxyType(
    {item.action_id: item for item in CORE_TRAINING_ACTION_DEFINITIONS}
)


def training_action_definition(action_id: str) -> TrainingActionDefinition:
    normalized = str(action_id).strip()
    try:
        return _ACTION_DEFINITION_BY_ID[normalized]
    except KeyError as exc:
        raise TrainingModePolicyError(
            f"Unknown core training action: {normalized!r}"
        ) from exc


@dataclass(frozen=True, slots=True)
class TrainingModelPolicy:
    architecture: str
    exposure: TrainingModelExposure
    reason_code: str = ""

    def __post_init__(self) -> None:
        if not self.architecture.strip():
            raise ValueError("Training model policy architecture is required")
        if not isinstance(self.exposure, TrainingModelExposure):
            raise TypeError("exposure must be TrainingModelExposure")
        reason = self.reason_code.strip()
        if self.exposure is TrainingModelExposure.UNAVAILABLE and not reason:
            raise ValueError("Unavailable training model requires reason_code")
        if self.exposure is not TrainingModelExposure.UNAVAILABLE and reason:
            raise ValueError("Available training model cannot have reason_code")


@dataclass(frozen=True, slots=True)
class TrainingTaskPolicy:
    task_ref: str
    exposure: TrainingModelExposure
    default_model_architecture: str | None
    model_policies: tuple[TrainingModelPolicy, ...]
    allowed_executor_ids: tuple[str, ...]
    allowed_evaluation_ids: tuple[str, ...]
    dataset_validation_policy_ref: str
    recipe_policy_refs: tuple[str, ...]
    reason_code: str = ""

    def __post_init__(self) -> None:
        if not self.task_ref.strip():
            raise ValueError("Training task_ref is required")
        if not isinstance(self.exposure, TrainingModelExposure):
            raise TypeError("exposure must be TrainingModelExposure")
        architectures = tuple(item.architecture for item in self.model_policies)
        if len(architectures) != len(set(architectures)):
            raise ValueError(f"Duplicate model policy in task {self.task_ref!r}")
        if len(self.allowed_executor_ids) != len(set(self.allowed_executor_ids)):
            raise ValueError(f"Duplicate executor in task {self.task_ref!r}")
        if len(self.allowed_evaluation_ids) != len(set(self.allowed_evaluation_ids)):
            raise ValueError(f"Duplicate evaluation in task {self.task_ref!r}")
        if len(self.recipe_policy_refs) != len(set(self.recipe_policy_refs)):
            raise ValueError(f"Duplicate recipe policy in task {self.task_ref!r}")
        reason = self.reason_code.strip()
        if self.exposure is TrainingModelExposure.UNAVAILABLE:
            if not reason:
                raise ValueError("Unavailable training task requires reason_code")
            if self.default_model_architecture is not None:
                raise ValueError("Unavailable training task cannot have a default")
            if (
                self.allowed_executor_ids
                or self.allowed_evaluation_ids
                or self.recipe_policy_refs
            ):
                raise ValueError("Unavailable training task cannot expose operations")
            if any(
                item.exposure is not TrainingModelExposure.UNAVAILABLE
                for item in self.model_policies
            ):
                raise ValueError("Unavailable training task exposes a model")
        else:
            if reason:
                raise ValueError("Available training task cannot have reason_code")
            if not self.default_model_architecture:
                raise ValueError("Available training task requires a default model")
            default = self.model_policy(self.default_model_architecture)
            if default.exposure is not TrainingModelExposure.FEATURED:
                raise ValueError("Default training model must be featured")
            if not self.allowed_executor_ids:
                raise ValueError("Available training task requires an executor")
            if not self.dataset_validation_policy_ref.strip():
                raise ValueError(
                    "Available training task requires dataset validation policy"
                )

    def model_policy(self, architecture: str) -> TrainingModelPolicy:
        normalized = str(architecture).strip()
        for item in self.model_policies:
            if item.architecture == normalized:
                return item
        raise TrainingModePolicyError(
            f"Model {normalized!r} is not registered for task {self.task_ref!r}"
        )


@dataclass(frozen=True, slots=True)
class TrainingModePolicy:
    profile_id: str
    profile_version: str
    program_mode: str
    task_policies: tuple[TrainingTaskPolicy, ...]
    action_policies: tuple[TrainingActionPolicy, ...]
    contribution_ids: tuple[str, ...] = ()
    canonical_digest: str = field(init=False)

    def __post_init__(self) -> None:
        if not self.profile_id.strip() or not self.profile_version.strip():
            raise ValueError("Training mode profile identity is required")
        if self.program_mode not in SUPPORTED_TRAINING_PROGRAM_MODE_IDS:
            raise ValueError(f"Unsupported program mode: {self.program_mode!r}")
        task_refs = tuple(item.task_ref for item in self.task_policies)
        if len(task_refs) != len(set(task_refs)):
            raise ValueError(f"Duplicate task policy in {self.profile_id!r}")
        action_ids = tuple(item.action_id for item in self.action_policies)
        if len(action_ids) != len(set(action_ids)):
            raise ValueError(f"Duplicate action in {self.profile_id!r}")
        if len(self.contribution_ids) != len(set(self.contribution_ids)):
            raise ValueError(f"Duplicate contribution in {self.profile_id!r}")
        object.__setattr__(self, "canonical_digest", _policy_digest(self))

    def task_policy(self, task_ref: str) -> TrainingTaskPolicy:
        normalized = str(task_ref).strip()
        for item in self.task_policies:
            if item.task_ref == normalized:
                return item
        raise TrainingModePolicyError(
            f"Task {normalized!r} is not registered in {self.profile_id!r}"
        )

    def action_policy(self, action_id: str) -> TrainingActionPolicy:
        normalized = str(action_id).strip()
        for item in self.action_policies:
            if item.action_id == normalized:
                return item
        raise TrainingModePolicyError(
            f"Action {normalized!r} is not registered in {self.profile_id!r}"
        )

    def identity_document(self) -> dict[str, object]:
        document = _policy_identity_document(self)
        document["canonical_digest"] = self.canonical_digest
        return document


@dataclass(frozen=True, slots=True)
class TrainingModeCompatibilityDiagnostic:
    program_mode: str
    task_ref: str
    architecture: str
    compatible: bool
    reason_code: str


def _model_policy_identity_document(
    task_ref: str,
    model: TrainingModelPolicy,
) -> dict[str, str]:
    definition = training_model_definition(task_ref, model.architecture)
    return {
        "architecture": model.architecture,
        "exposure": model.exposure.value,
        "reason_code": model.reason_code,
        "qualification": definition.qualification.value,
        "qualification_evidence_ref": definition.qualification_evidence_ref,
    }


def _action_policy_identity_document(
    action: TrainingActionPolicy,
) -> dict[str, object]:
    definition = training_action_definition(action.action_id)
    return {
        "action_id": action.action_id,
        "authority": definition.authority.value,
        "task_refs": list(definition.task_refs),
        "subject_kind": definition.subject_kind,
        "subject_mode_rule": (
            definition.subject_mode_rule.value
            if definition.subject_mode_rule is not None
            else ""
        ),
        "mutating": definition.mutating,
        "exposure": action.exposure.value,
        "reason_code": action.reason_code,
    }


def _policy_identity_document(policy: TrainingModePolicy) -> dict[str, object]:
    return {
        "format": TRAINING_MODE_POLICY_FORMAT,
        "profile_id": policy.profile_id,
        "profile_version": policy.profile_version,
        "program_mode": policy.program_mode,
        "task_policies": [
            {
                "task_ref": task.task_ref,
                "exposure": task.exposure.value,
                "default_model_architecture": task.default_model_architecture,
                "model_policies": [
                    _model_policy_identity_document(task.task_ref, model)
                    for model in task.model_policies
                ],
                "allowed_executor_ids": list(task.allowed_executor_ids),
                "allowed_evaluation_ids": list(task.allowed_evaluation_ids),
                "dataset_validation_policy_ref": (task.dataset_validation_policy_ref),
                "recipe_policy_refs": list(task.recipe_policy_refs),
                "reason_code": task.reason_code,
            }
            for task in policy.task_policies
        ],
        "action_policies": [
            _action_policy_identity_document(action)
            for action in policy.action_policies
        ],
        "contribution_ids": list(policy.contribution_ids),
    }


def _policy_digest(policy: TrainingModePolicy) -> str:
    payload = json.dumps(
        _policy_identity_document(policy),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return f"sha256:{hashlib.sha256(payload).hexdigest()}"


def _model_exposure_map(
    task_ref: str,
    *,
    featured: tuple[str, ...],
    catalog: tuple[str, ...],
    unavailable_reason: str,
    unavailable_reasons: Mapping[str, str] | None = None,
) -> tuple[TrainingModelPolicy, ...]:
    featured_set = set(featured)
    catalog_set = set(catalog)
    if featured_set & catalog_set:
        raise ValueError(f"Featured/catalog overlap for task {task_ref!r}")
    known = {item.architecture for item in training_models_for_task(task_ref)}
    unknown = (featured_set | catalog_set) - known
    if unknown:
        raise ValueError(f"Unknown models in policy for {task_ref!r}: {unknown!r}")
    reasons = dict(unavailable_reasons or {})
    policies: list[TrainingModelPolicy] = []
    for definition in training_models_for_task(task_ref):
        architecture = definition.architecture
        if architecture in featured_set:
            exposure = TrainingModelExposure.FEATURED
            reason_code = ""
        elif architecture in catalog_set:
            exposure = TrainingModelExposure.CATALOG
            reason_code = ""
        else:
            exposure = TrainingModelExposure.UNAVAILABLE
            reason_code = reasons.get(architecture, unavailable_reason)
        policies.append(
            TrainingModelPolicy(
                architecture=architecture,
                exposure=exposure,
                reason_code=reason_code,
            )
        )
    return tuple(policies)


def _available_task(
    task_ref: str,
    *,
    default: str,
    featured: tuple[str, ...],
    catalog: tuple[str, ...],
    program_mode: str,
    unavailable_reason: str = "model_outside_scenario_profile",
    unavailable_reasons: Mapping[str, str] | None = None,
    executors: tuple[str, ...] = (LOCAL_EXECUTOR,),
) -> TrainingTaskPolicy:
    return TrainingTaskPolicy(
        task_ref=task_ref,
        exposure=TrainingModelExposure.FEATURED,
        default_model_architecture=default,
        model_policies=_model_exposure_map(
            task_ref,
            featured=featured,
            catalog=catalog,
            unavailable_reason=unavailable_reason,
            unavailable_reasons=unavailable_reasons,
        ),
        allowed_executor_ids=executors,
        allowed_evaluation_ids=TRAINING_EVALUATION_IDS,
        dataset_validation_policy_ref=(
            _DATASET_VALIDATION_POLICY_REF_BY_PROGRAM_MODE[program_mode]
        ),
        recipe_policy_refs=TRAINING_RECIPE_POLICY_REFS,
    )


def _unavailable_task(task_ref: str, reason_code: str) -> TrainingTaskPolicy:
    return TrainingTaskPolicy(
        task_ref=task_ref,
        exposure=TrainingModelExposure.UNAVAILABLE,
        default_model_architecture=None,
        model_policies=tuple(
            TrainingModelPolicy(
                architecture=item.architecture,
                exposure=TrainingModelExposure.UNAVAILABLE,
                reason_code=reason_code,
            )
            for item in training_models_for_task(task_ref)
        ),
        allowed_executor_ids=(),
        allowed_evaluation_ids=(),
        dataset_validation_policy_ref="",
        recipe_policy_refs=(),
        reason_code=reason_code,
    )


def _general_task(task_ref: str) -> TrainingTaskPolicy:
    models = training_models_for_task(task_ref)
    return _available_task(
        task_ref,
        default=recommended_model_for_task(task_ref).architecture,
        featured=tuple(item.architecture for item in models if not item.extended),
        catalog=tuple(item.architecture for item in models if item.extended),
        program_mode=GENERAL_PROGRAM_MODE_ID,
        executors=(
            (LOCAL_EXECUTOR, RAY_EXECUTOR)
            if task_ref == CLASSIFICATION_TASK_REF
            else (LOCAL_EXECUTOR,)
        ),
    )


def _action_policies(
    *,
    restrictions: Mapping[str, str] | None = None,
    block_current_profile_reason: str = "",
) -> tuple[TrainingActionPolicy, ...]:
    restricted = dict(restrictions or {})
    unknown = set(restricted) - set(CORE_TRAINING_ACTION_IDS)
    if unknown:
        raise ValueError(f"Unknown restricted training actions: {unknown!r}")
    for action_id, reason_code in restricted.items():
        definition = training_action_definition(action_id)
        if definition.authority is not TrainingActionAuthority.CURRENT_PROFILE:
            raise ValueError(
                f"Current-mode policy cannot restrict {definition.authority.value} "
                f"action {action_id!r}"
            )
        if not reason_code.strip():
            raise ValueError(f"Restricted action {action_id!r} requires reason")
    if block_current_profile_reason and not block_current_profile_reason.strip():
        raise ValueError("block_current_profile_reason cannot be whitespace")
    policies: list[TrainingActionPolicy] = []
    for definition in CORE_TRAINING_ACTION_DEFINITIONS:
        if definition.authority is not TrainingActionAuthority.CURRENT_PROFILE:
            exposure = TrainingActionExposure.RETAINED
            reason_code = ""
        elif block_current_profile_reason:
            exposure = TrainingActionExposure.UNAVAILABLE
            reason_code = block_current_profile_reason
        elif definition.action_id in restricted:
            exposure = TrainingActionExposure.UNAVAILABLE
            reason_code = restricted[definition.action_id]
        else:
            exposure = TrainingActionExposure.AVAILABLE
            reason_code = ""
        policies.append(
            TrainingActionPolicy(
                action_id=definition.action_id,
                exposure=exposure,
                reason_code=reason_code,
            )
        )
    return tuple(policies)


def _make_policy(
    program_mode: str,
    task_policies: tuple[TrainingTaskPolicy, ...],
    *,
    action_restrictions: Mapping[str, str] | None = None,
    block_current_profile_reason: str = "",
    contribution_ids: tuple[str, ...] = (),
) -> TrainingModePolicy:
    return TrainingModePolicy(
        profile_id=f"learning-profile:{program_mode}",
        profile_version="1.3.0",
        program_mode=program_mode,
        task_policies=task_policies,
        action_policies=_action_policies(
            restrictions=action_restrictions,
            block_current_profile_reason=block_current_profile_reason,
        ),
        contribution_ids=contribution_ids,
    )


_GENERAL_POLICY = _make_policy(
    GENERAL_PROGRAM_MODE_ID,
    tuple(_general_task(task_ref) for task_ref in TRAINING_TASK_REFS),
)

_GUI_AUTOMATION_POLICY = _make_policy(
    GUI_AUTOMATION_PROGRAM_MODE_ID,
    (
        _available_task(
            CLASSIFICATION_TASK_REF,
            default="mobilenet_v3_small",
            featured=("mobilenet_v3_small", "efficientnet_b0"),
            catalog=("convnext_tiny", "resnet18", "efficientnet_v2_s", "resnet50", "swin_v2_t"),
            program_mode=GUI_AUTOMATION_PROGRAM_MODE_ID,
        ),
        _available_task(
            DETECTION_TASK_REF,
            default="fasterrcnn_mobilenet_v3_large_320_fpn",
            featured=(
                "fasterrcnn_mobilenet_v3_large_320_fpn",
                "ssdlite320_mobilenet_v3_large",
                "yolo11n",
            ),
            catalog=("yolo11s", "fasterrcnn_resnet50_fpn_v2", "retinanet_resnet50_fpn_v2", "fcos_resnet50_fpn", "yolo11m", "rtdetr-l"),
            program_mode=GUI_AUTOMATION_PROGRAM_MODE_ID,
        ),
        _available_task(
            INSTANCE_SEGMENTATION_TASK_REF,
            default="maskrcnn_resnet50_fpn",
            featured=("maskrcnn_resnet50_fpn", "yolo11n-seg"),
            catalog=("yolo11s-seg", "maskrcnn_resnet50_fpn_v2"),
            program_mode=GUI_AUTOMATION_PROGRAM_MODE_ID,
        ),
    ),
    action_restrictions={
        "dataset.demo.open": "general_learning_demo_only",
        "training.demo_suite.run": "general_learning_demo_only",
        "execution.ray": "distributed_executor_outside_mode_profile",
    },
)

_INDUSTRIAL_POLICY = _make_policy(
    INDUSTRIAL_PROGRAM_MODE_ID,
    (
        _available_task(
            CLASSIFICATION_TASK_REF,
            default="convnext_tiny",
            featured=(
                "efficientnet_b0",
                "convnext_tiny",
                "efficientnet_v2_s",
                "resnet50",
                "swin_v2_t",
            ),
            catalog=("mobilenet_v3_small", "resnet18"),
            program_mode=INDUSTRIAL_PROGRAM_MODE_ID,
        ),
        _available_task(
            DETECTION_TASK_REF,
            default="fasterrcnn_resnet50_fpn_v2",
            featured=(
                "fasterrcnn_resnet50_fpn_v2",
                "retinanet_resnet50_fpn_v2",
                "fcos_resnet50_fpn",
                "rtdetr-l",
            ),
            catalog=(
                "fasterrcnn_mobilenet_v3_large_320_fpn",
                "ssdlite320_mobilenet_v3_large",
                "yolo11n",
                "yolo11s",
                "yolo11m",
            ),
            program_mode=INDUSTRIAL_PROGRAM_MODE_ID,
        ),
        _available_task(
            INSTANCE_SEGMENTATION_TASK_REF,
            default="maskrcnn_resnet50_fpn_v2",
            featured=(
                "maskrcnn_resnet50_fpn",
                "maskrcnn_resnet50_fpn_v2",
            ),
            catalog=("yolo11n-seg", "yolo11s-seg"),
            program_mode=INDUSTRIAL_PROGRAM_MODE_ID,
        ),
    ),
    action_restrictions={
        "dataset.demo.open": "general_learning_demo_only",
        "training.demo_suite.run": "general_learning_demo_only",
        "execution.ray": "distributed_executor_outside_mode_profile",
    },
)

_UAV_POLICY = _make_policy(
    UAV_PROGRAM_MODE_ID,
    (
        _unavailable_task(
            CLASSIFICATION_TASK_REF,
            "mission_classification_contract_missing",
        ),
        _available_task(
            DETECTION_TASK_REF,
            default="fasterrcnn_resnet50_fpn_v2",
            featured=(
                "fasterrcnn_resnet50_fpn_v2",
                "yolo11n",
                "yolo11s",
            ),
            catalog=(
                "retinanet_resnet50_fpn_v2",
                "fcos_resnet50_fpn",
                "yolo11m",
                "rtdetr-l",
                "fasterrcnn_mobilenet_v3_large_320_fpn",
                "ssdlite320_mobilenet_v3_large",
            ),
            program_mode=UAV_PROGRAM_MODE_ID,
        ),
        _available_task(
            INSTANCE_SEGMENTATION_TASK_REF,
            default="maskrcnn_resnet50_fpn",
            featured=("maskrcnn_resnet50_fpn", "yolo11n-seg"),
            catalog=("maskrcnn_resnet50_fpn_v2", "yolo11s-seg"),
            program_mode=UAV_PROGRAM_MODE_ID,
        ),
    ),
    action_restrictions={
        "dataset.demo.open": "general_learning_demo_only",
        "training.demo_suite.run": "general_learning_demo_only",
        "execution.ray": "distributed_executor_outside_mode_profile",
    },
)

_GROUND_ROBOTICS_POLICY = _make_policy(
    GROUND_ROBOTICS_PROGRAM_MODE_ID,
    tuple(
        _unavailable_task(task_ref, "program_mode_deferred")
        for task_ref in TRAINING_TASK_REFS
    ),
    block_current_profile_reason="program_mode_deferred",
)

_POLICY_BY_PROGRAM_MODE: Mapping[str, TrainingModePolicy] = MappingProxyType(
    {
        item.program_mode: item
        for item in (
            _GENERAL_POLICY,
            _GUI_AUTOMATION_POLICY,
            _INDUSTRIAL_POLICY,
            _UAV_POLICY,
            _GROUND_ROBOTICS_POLICY,
        )
    }
)


def _normalize_program_mode(value: object) -> str:
    raw = getattr(value, "value", value)
    normalized = str(raw or "").strip().lower()
    if normalized not in _POLICY_BY_PROGRAM_MODE:
        allowed = ", ".join(SUPPORTED_TRAINING_PROGRAM_MODE_IDS)
        raise TrainingModePolicyError(
            f"Unknown training program mode {value!r}; expected one of: {allowed}"
        )
    return normalized


def training_mode_policy(value: object) -> TrainingModePolicy:
    return _POLICY_BY_PROGRAM_MODE[_normalize_program_mode(value)]


def training_mode_policies() -> tuple[TrainingModePolicy, ...]:
    return tuple(
        _POLICY_BY_PROGRAM_MODE[mode] for mode in SUPPORTED_TRAINING_PROGRAM_MODE_IDS
    )


def training_task_policies_for_mode(
    value: object,
    *,
    include_unavailable: bool = False,
) -> tuple[TrainingTaskPolicy, ...]:
    policies = training_mode_policy(value).task_policies
    if include_unavailable:
        return policies
    return tuple(
        item
        for item in policies
        if item.exposure is not TrainingModelExposure.UNAVAILABLE
    )


def training_action_policies_for_mode(
    value: object,
    *,
    exposure: TrainingActionExposure | None = None,
) -> tuple[TrainingActionPolicy, ...]:
    policies = training_mode_policy(value).action_policies
    if exposure is None:
        return policies
    if not isinstance(exposure, TrainingActionExposure):
        raise TypeError("exposure must be TrainingActionExposure or None")
    return tuple(item for item in policies if item.exposure is exposure)


def training_current_profile_actions_for_mode(value: object) -> tuple[str, ...]:
    return tuple(
        item.action_id
        for item in training_action_policies_for_mode(
            value,
            exposure=TrainingActionExposure.AVAILABLE,
        )
    )


def training_retained_actions_for_mode(value: object) -> tuple[str, ...]:
    return tuple(
        item.action_id
        for item in training_action_policies_for_mode(
            value,
            exposure=TrainingActionExposure.RETAINED,
        )
    )


def diagnose_training_action(
    value: object,
    action_id: str,
    *,
    task_ref: str = "",
) -> TrainingActionDiagnostic:
    policy = training_mode_policy(value)
    definition = training_action_definition(action_id)
    action_policy = policy.action_policy(definition.action_id)
    normalized_task = str(task_ref).strip()
    if action_policy.exposure is TrainingActionExposure.UNAVAILABLE:
        return TrainingActionDiagnostic(
            program_mode=policy.program_mode,
            action_id=definition.action_id,
            authority=definition.authority,
            exposure=action_policy.exposure,
            task_ref=normalized_task,
            decision=TrainingActionDecision.BLOCKED,
            reason_code=action_policy.reason_code,
        )
    if definition.authority is TrainingActionAuthority.SUBJECT_CONTEXT:
        return TrainingActionDiagnostic(
            program_mode=policy.program_mode,
            action_id=definition.action_id,
            authority=definition.authority,
            exposure=action_policy.exposure,
            task_ref=normalized_task,
            decision=TrainingActionDecision.DEFERRED_TO_SUBJECT,
            reason_code="subject_context_required",
            subject_kind=definition.subject_kind,
            subject_mode_rule=definition.subject_mode_rule,
        )
    if definition.authority is TrainingActionAuthority.STATE:
        return TrainingActionDiagnostic(
            program_mode=policy.program_mode,
            action_id=definition.action_id,
            authority=definition.authority,
            exposure=action_policy.exposure,
            task_ref=normalized_task,
            decision=TrainingActionDecision.DERIVED_FROM_STATE,
            reason_code="state_readiness_required",
        )
    if definition.authority is TrainingActionAuthority.SAFETY:
        return TrainingActionDiagnostic(
            program_mode=policy.program_mode,
            action_id=definition.action_id,
            authority=definition.authority,
            exposure=action_policy.exposure,
            task_ref=normalized_task,
            decision=TrainingActionDecision.SAFETY_RETAINED,
            reason_code="safety_control_retained",
        )
    if normalized_task:
        if normalized_task not in TRAINING_TASK_REFS:
            reason_code = "unsupported_training_task"
        elif definition.task_refs and normalized_task not in definition.task_refs:
            reason_code = "action_not_applicable_to_task"
        else:
            task_policy = policy.task_policy(normalized_task)
            reason_code = (
                task_policy.reason_code
                if task_policy.exposure is TrainingModelExposure.UNAVAILABLE
                else ""
            )
        if reason_code:
            return TrainingActionDiagnostic(
                program_mode=policy.program_mode,
                action_id=definition.action_id,
                authority=definition.authority,
                exposure=action_policy.exposure,
                task_ref=normalized_task,
                decision=TrainingActionDecision.BLOCKED,
                reason_code=reason_code,
            )
    elif definition.task_refs and not any(
        policy.task_policy(item).exposure is not TrainingModelExposure.UNAVAILABLE
        for item in definition.task_refs
    ):
        return TrainingActionDiagnostic(
            program_mode=policy.program_mode,
            action_id=definition.action_id,
            authority=definition.authority,
            exposure=action_policy.exposure,
            task_ref="",
            decision=TrainingActionDecision.BLOCKED,
            reason_code="no_allowed_task_for_action",
        )
    return TrainingActionDiagnostic(
        program_mode=policy.program_mode,
        action_id=definition.action_id,
        authority=definition.authority,
        exposure=action_policy.exposure,
        task_ref=normalized_task,
        decision=TrainingActionDecision.ALLOWED,
        reason_code="allowed",
    )


def require_current_profile_action_allowed(
    value: object,
    action_id: str,
    *,
    task_ref: str = "",
) -> TrainingActionDefinition:
    diagnostic = diagnose_training_action(value, action_id, task_ref=task_ref)
    if diagnostic.decision is not TrainingActionDecision.ALLOWED:
        raise TrainingModePolicyError(
            f"Current profile cannot execute {diagnostic.action_id!r}: "
            f"{diagnostic.reason_code}"
        )
    return training_action_definition(diagnostic.action_id)


def training_model_exposure(
    value: object,
    task_ref: str,
    architecture: str,
) -> TrainingModelExposure:
    return (
        training_mode_policy(value)
        .task_policy(task_ref)
        .model_policy(architecture)
        .exposure
    )


def default_training_model_for_mode(
    value: object,
    task_ref: str,
) -> TrainingModelDefinition:
    task = training_mode_policy(value).task_policy(task_ref)
    if task.exposure is TrainingModelExposure.UNAVAILABLE:
        raise TrainingModePolicyError(
            f"Task {task.task_ref!r} is unavailable: {task.reason_code}"
        )
    assert task.default_model_architecture is not None
    return training_model_definition(task.task_ref, task.default_model_architecture)


def diagnose_training_model_compatibility(
    value: object,
    task_ref: str,
    architecture: str,
) -> TrainingModeCompatibilityDiagnostic:
    policy = training_mode_policy(value)
    normalized_task = str(task_ref).strip()
    normalized_architecture = str(architecture).strip()
    if normalized_task not in TRAINING_TASK_REFS:
        return TrainingModeCompatibilityDiagnostic(
            program_mode=policy.program_mode,
            task_ref=normalized_task,
            architecture=normalized_architecture,
            compatible=False,
            reason_code="unsupported_training_task",
        )
    try:
        training_model_definition(normalized_task, normalized_architecture)
    except ValueError:
        return TrainingModeCompatibilityDiagnostic(
            program_mode=policy.program_mode,
            task_ref=normalized_task,
            architecture=normalized_architecture,
            compatible=False,
            reason_code="unsupported_training_model",
        )
    task = policy.task_policy(normalized_task)
    if task.exposure is TrainingModelExposure.UNAVAILABLE:
        return TrainingModeCompatibilityDiagnostic(
            program_mode=policy.program_mode,
            task_ref=normalized_task,
            architecture=normalized_architecture,
            compatible=False,
            reason_code=task.reason_code,
        )
    model = task.model_policy(normalized_architecture)
    if model.exposure is TrainingModelExposure.UNAVAILABLE:
        return TrainingModeCompatibilityDiagnostic(
            program_mode=policy.program_mode,
            task_ref=normalized_task,
            architecture=normalized_architecture,
            compatible=False,
            reason_code=model.reason_code,
        )
    return TrainingModeCompatibilityDiagnostic(
        program_mode=policy.program_mode,
        task_ref=normalized_task,
        architecture=normalized_architecture,
        compatible=True,
        reason_code="compatible",
    )


def require_training_model_allowed(
    value: object,
    task_ref: str,
    architecture: str,
) -> TrainingModelDefinition:
    diagnostic = diagnose_training_model_compatibility(
        value,
        task_ref,
        architecture,
    )
    if not diagnostic.compatible:
        raise TrainingModePolicyError(
            "Training model is unavailable for program mode "
            f"{diagnostic.program_mode!r}: {diagnostic.reason_code}"
        )
    return training_model_definition(task_ref, architecture)


def _validate_policy_registry() -> None:
    if len(_ACTION_DEFINITION_BY_ID) != len(CORE_TRAINING_ACTION_DEFINITIONS):
        raise RuntimeError("Duplicate core training action definition")
    if tuple(_POLICY_BY_PROGRAM_MODE) != SUPPORTED_TRAINING_PROGRAM_MODE_IDS:
        raise RuntimeError("Training mode policy registry order differs")
    profile_ids: set[str] = set()
    global_models = {
        (item.task_ref, item.architecture): item for item in TRAINING_MODEL_DEFINITIONS
    }
    for policy in training_mode_policies():
        if policy.profile_id != f"learning-profile:{policy.program_mode}":
            raise RuntimeError(
                f"Training profile ID differs for {policy.program_mode!r}"
            )
        if policy.profile_id in profile_ids:
            raise RuntimeError(f"Duplicate training profile ID: {policy.profile_id}")
        profile_ids.add(policy.profile_id)
        if tuple(item.task_ref for item in policy.task_policies) != TRAINING_TASK_REFS:
            raise RuntimeError(f"Task coverage differs in {policy.profile_id}")
        if tuple(item.action_id for item in policy.action_policies) != (
            CORE_TRAINING_ACTION_IDS
        ):
            raise RuntimeError(f"Action coverage/order differs in {policy.profile_id}")
        for action_policy in policy.action_policies:
            definition = training_action_definition(action_policy.action_id)
            if definition.authority is TrainingActionAuthority.CURRENT_PROFILE:
                if action_policy.exposure is TrainingActionExposure.RETAINED:
                    raise RuntimeError(
                        f"Current-profile action is retained in {policy.profile_id}: "
                        f"{action_policy.action_id}"
                    )
            elif action_policy.exposure is not TrainingActionExposure.RETAINED:
                raise RuntimeError(
                    f"Non-current action is mode-gated in {policy.profile_id}: "
                    f"{action_policy.action_id}"
                )
        for task in policy.task_policies:
            if not set(task.allowed_executor_ids) <= {LOCAL_EXECUTOR, RAY_EXECUTOR}:
                raise RuntimeError(
                    f"Unknown executor in {policy.profile_id}: {task.task_ref}"
                )
            if not set(task.allowed_evaluation_ids) <= set(TRAINING_EVALUATION_IDS):
                raise RuntimeError(
                    f"Unknown evaluation in {policy.profile_id}: {task.task_ref}"
                )
            if not set(task.recipe_policy_refs) <= set(TRAINING_RECIPE_POLICY_REFS):
                raise RuntimeError(
                    f"Unknown recipe policy in {policy.profile_id}: {task.task_ref}"
                )
            if (
                task.exposure is not TrainingModelExposure.UNAVAILABLE
                and task.dataset_validation_policy_ref
                not in TRAINING_DATASET_VALIDATION_POLICY_REFS
            ):
                raise RuntimeError(
                    f"Unknown dataset-validation policy in {policy.profile_id}: "
                    f"{task.task_ref}"
                )
            expected = tuple(
                item.architecture for item in training_models_for_task(task.task_ref)
            )
            actual = tuple(item.architecture for item in task.model_policies)
            if actual != expected:
                raise RuntimeError(
                    f"Model coverage/order differs in {policy.profile_id}: "
                    f"{task.task_ref}"
                )
            if task.exposure is TrainingModelExposure.UNAVAILABLE:
                continue
            for model_policy in task.model_policies:
                definition = global_models[(task.task_ref, model_policy.architecture)]
                if (
                    model_policy.exposure is TrainingModelExposure.FEATURED
                    and definition.qualification is TrainingModelQualification.PREVIEW
                ):
                    raise RuntimeError(
                        f"Preview model is featured in {policy.profile_id}: "
                        f"{model_policy.architecture}"
                    )
            default = global_models[
                (task.task_ref, str(task.default_model_architecture))
            ]
            if default.qualification is TrainingModelQualification.PREVIEW:
                raise RuntimeError(
                    f"Preview model is default in {policy.profile_id}: "
                    f"{default.architecture}"
                )
    general = _POLICY_BY_PROGRAM_MODE[GENERAL_PROGRAM_MODE_ID]
    if any(
        action.exposure is TrainingActionExposure.UNAVAILABLE
        for action in general.action_policies
    ):
        raise RuntimeError("General training actions are not the full projection")
    if any(
        model.exposure is TrainingModelExposure.UNAVAILABLE
        for task in general.task_policies
        for model in task.model_policies
    ):
        raise RuntimeError("General training model catalog is not complete")
    ground = _POLICY_BY_PROGRAM_MODE[GROUND_ROBOTICS_PROGRAM_MODE_ID]
    if ground.contribution_ids:
        raise RuntimeError("Deferred Ground Robotics exposes contributions")
    if any(
        action.exposure is not TrainingActionExposure.UNAVAILABLE
        for action in ground.action_policies
        if training_action_definition(action.action_id).authority
        is TrainingActionAuthority.CURRENT_PROFILE
    ):
        raise RuntimeError("Deferred Ground Robotics exposes current actions")


_validate_policy_registry()


__all__ = [
    "BALANCED_RECIPE_POLICY_REF",
    "CORE_TRAINING_ACTION_DEFINITIONS",
    "CORE_TRAINING_ACTION_IDS",
    "CUSTOM_RECIPE_POLICY_REF",
    "FINAL_LOCKED_TEST_EVALUATION_ID",
    "GENERAL_PROGRAM_MODE_ID",
    "GENERAL_DATASET_VALIDATION_POLICY_REF",
    "GROUND_ROBOTICS_PROGRAM_MODE_ID",
    "GUI_AUTOMATION_PROGRAM_MODE_ID",
    "GUI_AUTOMATION_DATASET_VALIDATION_POLICY_REF",
    "INDUSTRIAL_PROGRAM_MODE_ID",
    "INDUSTRIAL_DATASET_VALIDATION_POLICY_REF",
    "QUICK_RECIPE_POLICY_REF",
    "SUPPORTED_TRAINING_PROGRAM_MODE_IDS",
    "THOROUGH_RECIPE_POLICY_REF",
    "TRAINING_EVALUATION_IDS",
    "TRAINING_DATASET_VALIDATION_POLICY_REFS",
    "TRAINING_MODE_POLICY_FORMAT",
    "TRAINING_RECIPE_POLICY_REFS",
    "TRAINING_TASK_REFS",
    "TrainingActionAuthority",
    "TrainingActionDecision",
    "TrainingActionDefinition",
    "TrainingActionDiagnostic",
    "TrainingActionExposure",
    "TrainingActionPolicy",
    "TrainingSubjectModeRule",
    "TrainingModeCompatibilityDiagnostic",
    "TrainingModePolicy",
    "TrainingModePolicyError",
    "TrainingModelExposure",
    "TrainingModelPolicy",
    "TrainingTaskPolicy",
    "UAV_PROGRAM_MODE_ID",
    "UAV_DATASET_VALIDATION_POLICY_REF",
    "VALIDATION_EVALUATION_ID",
    "default_training_model_for_mode",
    "diagnose_training_action",
    "diagnose_training_model_compatibility",
    "require_current_profile_action_allowed",
    "require_training_model_allowed",
    "training_action_definition",
    "training_action_policies_for_mode",
    "training_current_profile_actions_for_mode",
    "training_mode_policies",
    "training_mode_policy",
    "training_model_exposure",
    "training_retained_actions_for_mode",
    "training_task_policies_for_mode",
]
