from __future__ import annotations

import subprocess
import sys

import pytest

from screen_selector.program_mode import ProgramMode
from training_experiments.execution import LOCAL_EXECUTOR, RAY_EXECUTOR
from training_experiments.model_catalog import (
    CLASSIFICATION_TASK_REF,
    DETECTION_TASK_REF,
    INSTANCE_SEGMENTATION_TASK_REF,
    TRAINING_MODEL_DEFINITIONS,
    TrainingModelQualification,
    recommended_model_for_task,
    training_models_for_task,
)
from training_experiments.training_mode_policy import (
    CORE_TRAINING_ACTION_IDS,
    GENERAL_PROGRAM_MODE_ID,
    GROUND_ROBOTICS_PROGRAM_MODE_ID,
    GUI_AUTOMATION_PROGRAM_MODE_ID,
    INDUSTRIAL_PROGRAM_MODE_ID,
    SUPPORTED_TRAINING_PROGRAM_MODE_IDS,
    TRAINING_DATASET_VALIDATION_POLICY_REFS,
    TRAINING_TASK_REFS,
    UAV_PROGRAM_MODE_ID,
    TrainingActionAuthority,
    TrainingActionDecision,
    TrainingActionExposure,
    TrainingModePolicyError,
    TrainingModelExposure,
    TrainingSubjectModeRule,
    default_training_model_for_mode,
    diagnose_training_action,
    diagnose_training_model_compatibility,
    require_current_profile_action_allowed,
    require_training_model_allowed,
    training_action_policies_for_mode,
    training_action_definition,
    training_current_profile_actions_for_mode,
    training_mode_policies,
    training_mode_policy,
    training_model_exposure,
    training_retained_actions_for_mode,
    training_task_policies_for_mode,
)


def test_training_mode_policy_import_is_qt_and_selector_free() -> None:
    script = """
import sys
import training_experiments.training_mode_policy

assert not any(name.startswith("PySide6") for name in sys.modules)
assert not any(name.startswith("screen_selector") for name in sys.modules)
"""
    subprocess.run([sys.executable, "-c", script], check=True)


def test_training_mode_registry_matches_canonical_program_modes_without_fallback() -> (
    None
):
    assert SUPPORTED_TRAINING_PROGRAM_MODE_IDS == tuple(
        mode.value for mode in ProgramMode
    )
    assert tuple(policy.program_mode for policy in training_mode_policies()) == (
        SUPPORTED_TRAINING_PROGRAM_MODE_IDS
    )
    assert training_mode_policy(ProgramMode.UAV).program_mode == UAV_PROGRAM_MODE_ID

    with pytest.raises(TrainingModePolicyError, match="Unknown training program mode"):
        training_mode_policy("unknown")
    with pytest.raises(TrainingModePolicyError, match="Unknown training program mode"):
        training_mode_policy("")


def test_every_available_task_uses_one_declared_dataset_validation_policy() -> None:
    assert TRAINING_DATASET_VALIDATION_POLICY_REFS == (
        "dataset-validation:general-v1",
        "dataset-validation:gui_automation-v1",
        "dataset-validation:industrial-v1",
        "dataset-validation:uav-v1",
    )
    for policy in training_mode_policies():
        refs = {
            task.dataset_validation_policy_ref
            for task in policy.task_policies
            if task.exposure is not TrainingModelExposure.UNAVAILABLE
        }
        if policy.program_mode == GROUND_ROBOTICS_PROGRAM_MODE_ID:
            assert refs == set()
        else:
            assert refs == {f"dataset-validation:{policy.program_mode}-v1"}


def test_general_is_the_exact_full_training_projection() -> None:
    policy = training_mode_policy(GENERAL_PROGRAM_MODE_ID)

    assert tuple(action.action_id for action in policy.action_policies) == (
        CORE_TRAINING_ACTION_IDS
    )
    assert not training_action_policies_for_mode(
        GENERAL_PROGRAM_MODE_ID,
        exposure=TrainingActionExposure.UNAVAILABLE,
    )
    assert set(
        training_current_profile_actions_for_mode(GENERAL_PROGRAM_MODE_ID)
    ) | set(training_retained_actions_for_mode(GENERAL_PROGRAM_MODE_ID)) == set(
        CORE_TRAINING_ACTION_IDS
    )
    assert tuple(task.task_ref for task in policy.task_policies) == TRAINING_TASK_REFS
    for task in policy.task_policies:
        catalog = training_models_for_task(task.task_ref)
        assert tuple(model.architecture for model in task.model_policies) == tuple(
            model.architecture for model in catalog
        )
        assert all(
            model.exposure is not TrainingModelExposure.UNAVAILABLE
            for model in task.model_policies
        )
        assert (
            task.default_model_architecture
            == recommended_model_for_task(task.task_ref).architecture
        )

    classification = policy.task_policy(CLASSIFICATION_TASK_REF)
    assert classification.allowed_executor_ids == (LOCAL_EXECUTOR, RAY_EXECUTOR)
    assert policy.task_policy(DETECTION_TASK_REF).allowed_executor_ids == (
        LOCAL_EXECUTOR,
    )
    assert policy.task_policy(INSTANCE_SEGMENTATION_TASK_REF).allowed_executor_ids == (
        LOCAL_EXECUTOR,
    )


def test_gui_automation_policy_features_interactive_models_and_catalogs_heavy_ones() -> None:
    policy = training_mode_policy(GUI_AUTOMATION_PROGRAM_MODE_ID)

    assert (
        default_training_model_for_mode(
            GUI_AUTOMATION_PROGRAM_MODE_ID,
            CLASSIFICATION_TASK_REF,
        ).architecture
        == "mobilenet_v3_small"
    )
    assert (
        training_model_exposure(
            GUI_AUTOMATION_PROGRAM_MODE_ID,
            DETECTION_TASK_REF,
            "yolo11n",
        )
        is TrainingModelExposure.FEATURED
    )
    assert (
        training_model_exposure(
            GUI_AUTOMATION_PROGRAM_MODE_ID,
            DETECTION_TASK_REF,
            "rtdetr-l",
        )
        is TrainingModelExposure.CATALOG
    )
    assert (
        policy.task_policy(DETECTION_TASK_REF).model_policy("rtdetr-l").reason_code
        == ""
    )
    assert (
        policy.action_policy("dataset.demo.open").reason_code
        == "general_learning_demo_only"
    )
    assert (
        policy.action_policy("training.demo_suite.run").reason_code
        == "general_learning_demo_only"
    )
    assert (
        policy.action_policy("execution.ray").reason_code
        == "distributed_executor_outside_mode_profile"
    )
    assert all(
        task.allowed_executor_ids == (LOCAL_EXECUTOR,)
        for task in training_task_policies_for_mode(GUI_AUTOMATION_PROGRAM_MODE_ID)
    )


def test_industrial_policy_ranks_accuracy_models_without_copying_catalog() -> None:
    policy = training_mode_policy(INDUSTRIAL_PROGRAM_MODE_ID)

    assert (
        default_training_model_for_mode(
            INDUSTRIAL_PROGRAM_MODE_ID,
            CLASSIFICATION_TASK_REF,
        ).architecture
        == "convnext_tiny"
    )
    assert (
        default_training_model_for_mode(
            INDUSTRIAL_PROGRAM_MODE_ID,
            DETECTION_TASK_REF,
        ).architecture
        == "fasterrcnn_resnet50_fpn_v2"
    )
    assert (
        default_training_model_for_mode(
            INDUSTRIAL_PROGRAM_MODE_ID,
            INSTANCE_SEGMENTATION_TASK_REF,
        ).architecture
        == "maskrcnn_resnet50_fpn_v2"
    )
    assert all(
        model.exposure is not TrainingModelExposure.UNAVAILABLE
        for task in policy.task_policies
        for model in task.model_policies
    )
    assert sum(len(task.model_policies) for task in policy.task_policies) == len(
        TRAINING_MODEL_DEFINITIONS
    )


def test_uav_policy_is_detection_first_and_catalogs_fixed_320_models() -> (
    None
):
    policy = training_mode_policy(UAV_PROGRAM_MODE_ID)
    classification = policy.task_policy(CLASSIFICATION_TASK_REF)

    assert classification.exposure is TrainingModelExposure.UNAVAILABLE
    assert classification.reason_code == "mission_classification_contract_missing"
    assert tuple(
        task.task_ref for task in training_task_policies_for_mode(UAV_PROGRAM_MODE_ID)
    ) == (DETECTION_TASK_REF, INSTANCE_SEGMENTATION_TASK_REF)
    for architecture in (
        "fasterrcnn_mobilenet_v3_large_320_fpn",
        "ssdlite320_mobilenet_v3_large",
    ):
        model_policy = policy.task_policy(DETECTION_TASK_REF).model_policy(architecture)
        assert model_policy.exposure is TrainingModelExposure.CATALOG
        assert model_policy.reason_code == ""
    assert (
        training_model_exposure(
            UAV_PROGRAM_MODE_ID,
            DETECTION_TASK_REF,
            "yolo11s",
        )
        is TrainingModelExposure.FEATURED
    )


def test_ground_robotics_is_declaration_only_and_fail_closed() -> None:
    policy = training_mode_policy(GROUND_ROBOTICS_PROGRAM_MODE_ID)

    assert (
        training_current_profile_actions_for_mode(GROUND_ROBOTICS_PROGRAM_MODE_ID) == ()
    )
    assert policy.contribution_ids == ()
    assert training_task_policies_for_mode(GROUND_ROBOTICS_PROGRAM_MODE_ID) == ()
    assert all(
        task.exposure is TrainingModelExposure.UNAVAILABLE
        and task.reason_code == "program_mode_deferred"
        and task.allowed_executor_ids == ()
        for task in policy.task_policies
    )


def test_action_authority_preserves_state_subject_and_safety_after_mode_switch() -> (
    None
):
    retained = set(training_retained_actions_for_mode(GROUND_ROBOTICS_PROGRAM_MODE_ID))
    assert {
        "project.snapshot.export",
        "training.history",
        "training.cancel",
        "training.resume",
        "training.runtime_observer",
        "model.runtime_workbench",
    } <= retained

    start = diagnose_training_action(
        GROUND_ROBOTICS_PROGRAM_MODE_ID,
        "training.start",
        task_ref=DETECTION_TASK_REF,
    )
    assert start.authority is TrainingActionAuthority.CURRENT_PROFILE
    assert start.decision is TrainingActionDecision.BLOCKED
    assert start.reason_code == "program_mode_deferred"

    cancel = diagnose_training_action(
        GROUND_ROBOTICS_PROGRAM_MODE_ID,
        "training.cancel",
    )
    assert cancel.authority is TrainingActionAuthority.SAFETY
    assert cancel.decision is TrainingActionDecision.SAFETY_RETAINED

    observer = diagnose_training_action(
        GROUND_ROBOTICS_PROGRAM_MODE_ID,
        "training.runtime_observer",
    )
    assert observer.authority is TrainingActionAuthority.SUBJECT_CONTEXT
    assert observer.decision is TrainingActionDecision.DEFERRED_TO_SUBJECT
    assert observer.subject_kind == "run"
    assert observer.subject_mode_rule is TrainingSubjectModeRule.ORIGIN_CONTEXT

    export = diagnose_training_action(
        GROUND_ROBOTICS_PROGRAM_MODE_ID,
        "model.export",
    )
    assert export.subject_mode_rule is TrainingSubjectModeRule.MODE_INDEPENDENT

    activate = diagnose_training_action(
        GENERAL_PROGRAM_MODE_ID,
        "model.activate",
    )
    assert activate.subject_mode_rule is TrainingSubjectModeRule.TARGET_COMPATIBILITY

    history = diagnose_training_action(
        GROUND_ROBOTICS_PROGRAM_MODE_ID,
        "training.history",
    )
    assert history.authority is TrainingActionAuthority.STATE
    assert history.decision is TrainingActionDecision.DERIVED_FROM_STATE


def test_autotuning_actions_have_one_canonical_authority_contract() -> None:
    assert len(CORE_TRAINING_ACTION_IDS) == 42
    assert (
        training_action_definition("training.recipe.advise").authority
        is TrainingActionAuthority.CURRENT_PROFILE
    )
    assert training_action_definition("training.tuning.study.start").mutating is True
    assert (
        training_action_definition("training.tuning.recommendation.apply").mutating
        is True
    )
    cancel = training_action_definition("training.tuning.study.cancel")
    assert cancel.authority is TrainingActionAuthority.SAFETY
    assert cancel.mutating is True
    inspect = training_action_definition("training.tuning.study.inspect")
    assert inspect.authority is TrainingActionAuthority.SUBJECT_CONTEXT
    assert inspect.subject_kind == "study"
    assert inspect.subject_mode_rule is TrainingSubjectModeRule.ORIGIN_CONTEXT


def test_subject_actions_declare_exact_origin_target_or_independent_rule() -> None:
    expected = {
        TrainingSubjectModeRule.ORIGIN_CONTEXT: {
            "training.resume",
            "training.runtime_observer",
            "training.tuning.study.inspect",
            "training.correct_errors",
            "evaluation.final_locked_test",
            "model.promote",
            "model.candidate_runtime_workbench",
        },
        TrainingSubjectModeRule.TARGET_COMPATIBILITY: {
            "model.activate",
            "model.inference_preview",
            "model.runtime_workbench",
        },
        TrainingSubjectModeRule.MODE_INDEPENDENT: {
            "training.run_snapshot.export",
            "model.export",
            "model.application_profile",
        },
    }

    actual = {
        rule: {
            action_id
            for action_id in CORE_TRAINING_ACTION_IDS
            if training_action_definition(action_id).subject_mode_rule is rule
        }
        for rule in TrainingSubjectModeRule
    }

    assert actual == expected


def test_current_profile_action_gate_is_task_aware_and_rejects_other_authorities() -> (
    None
):
    assert (
        require_current_profile_action_allowed(
            GENERAL_PROGRAM_MODE_ID,
            "training.start",
            task_ref=DETECTION_TASK_REF,
        ).action_id
        == "training.start"
    )
    ray_detection = diagnose_training_action(
        GENERAL_PROGRAM_MODE_ID,
        "execution.ray",
        task_ref=DETECTION_TASK_REF,
    )
    assert ray_detection.decision is TrainingActionDecision.BLOCKED
    assert ray_detection.reason_code == "action_not_applicable_to_task"

    uav_classification = diagnose_training_action(
        UAV_PROGRAM_MODE_ID,
        "annotation.manual",
        task_ref=CLASSIFICATION_TASK_REF,
    )
    assert uav_classification.decision is TrainingActionDecision.BLOCKED
    assert uav_classification.reason_code == "mission_classification_contract_missing"

    with pytest.raises(TrainingModePolicyError, match="subject_context_required"):
        require_current_profile_action_allowed(
            GENERAL_PROGRAM_MODE_ID,
            "training.runtime_observer",
        )


def test_compatibility_diagnostics_are_typed_and_worker_gate_is_strict() -> None:
    compatible = diagnose_training_model_compatibility(
        GUI_AUTOMATION_PROGRAM_MODE_ID,
        DETECTION_TASK_REF,
        "yolo11n",
    )
    assert compatible.compatible is True
    assert compatible.reason_code == "compatible"

    unavailable = diagnose_training_model_compatibility(
        UAV_PROGRAM_MODE_ID,
        CLASSIFICATION_TASK_REF,
        "mobilenet_v3_small",
    )
    assert unavailable.compatible is False
    assert unavailable.reason_code == "mission_classification_contract_missing"

    unsupported = diagnose_training_model_compatibility(
        GENERAL_PROGRAM_MODE_ID,
        DETECTION_TASK_REF,
        "arbitrary.pt",
    )
    assert unsupported.compatible is False
    assert unsupported.reason_code == "unsupported_training_model"
    with pytest.raises(TrainingModePolicyError, match="unsupported_training_model"):
        require_training_model_allowed(
            GENERAL_PROGRAM_MODE_ID,
            DETECTION_TASK_REF,
            "arbitrary.pt",
        )


def test_profile_identity_and_model_qualification_are_explicit() -> None:
    expected_digests = {
        GENERAL_PROGRAM_MODE_ID: (
            "sha256:9b73e9e0b84aa3b581f3ecc432a71a0544802543baee5b30c0e6764293968a2b"
        ),
        GUI_AUTOMATION_PROGRAM_MODE_ID: (
            "sha256:9ffb65ab919d82a2bcc4cb1dc6d6feeb119a10fd0ea5bff60b530be2a395c6e7"
        ),
        INDUSTRIAL_PROGRAM_MODE_ID: (
            "sha256:6d5678992d6195816135d770018759e6f74f826fa53c28eba7a6a76661bf9425"
        ),
        UAV_PROGRAM_MODE_ID: (
            "sha256:1589386cf87b2c2bc83d325e06bdaa7b1a6e5657e1ac0f7fefa561e52c75aea1"
        ),
        GROUND_ROBOTICS_PROGRAM_MODE_ID: (
            "sha256:50f0e53ffff917304ffc917b2e806057b71f15fbead3aae0a98b6831c3c78885"
        ),
    }

    assert {
        policy.program_mode: policy.canonical_digest
        for policy in training_mode_policies()
    } == expected_digests
    assert all(policy.profile_version == "1.3.0" for policy in training_mode_policies())
    assert all(
        model.qualification is TrainingModelQualification.SOURCE_VERIFIED
        and model.qualification_evidence_ref
        for model in TRAINING_MODEL_DEFINITIONS
    )
    assert all(
        policy.identity_document()["canonical_digest"] == policy.canonical_digest
        for policy in training_mode_policies()
    )
    first_model_identity = training_mode_policy(
        GENERAL_PROGRAM_MODE_ID
    ).identity_document()["task_policies"][0]["model_policies"][0]
    assert first_model_identity["qualification"] == "source_verified"
    assert first_model_identity["qualification_evidence_ref"]
    action_identity = training_mode_policy(GENERAL_PROGRAM_MODE_ID).identity_document()[
        "action_policies"
    ][0]
    assert (
        training_mode_policy(GENERAL_PROGRAM_MODE_ID).identity_document()["format"]
        == "screph.training-mode-policy.v1"
    )
    assert action_identity["authority"] == "current_profile"
    assert action_identity["task_refs"] == list(TRAINING_TASK_REFS)
    assert action_identity["subject_mode_rule"] == ""
