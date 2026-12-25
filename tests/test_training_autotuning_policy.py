from __future__ import annotations

import subprocess
import sys

import pytest

from training_experiments.autotuning import (
    TRAINING_SEARCH_SPACE_POLICY_REVISION,
    TrainingSearchSpacePolicy,
    TrainingSearchSpacePolicyError,
    training_search_space_policies,
    training_search_space_policy,
)
from training_experiments.training_mode_policy import (
    GROUND_ROBOTICS_PROGRAM_MODE_ID,
    training_mode_policies,
)


def test_autotuning_foundation_imports_without_gui_dataset_or_ml_runtimes() -> None:
    script = """
import sys
import training_experiments.autotuning

for root in (
    "PySide6",
    "learning_data",
    "screen_selector",
    "torch",
    "torchvision",
    "ultralytics",
    "optuna",
    "ray",
):
    assert root not in sys.modules
    assert not any(name.startswith(root + ".") for name in sys.modules)
"""
    subprocess.run([sys.executable, "-c", script], check=True)


def test_registry_contains_only_exact_mode_default_families() -> None:
    policies = training_search_space_policies()
    expected = {
        (
            task.task_ref,
            task.default_model_architecture,
            mode.program_mode,
        )
        for mode in training_mode_policies()
        if mode.program_mode != GROUND_ROBOTICS_PROGRAM_MODE_ID
        for task in mode.task_policies
        if task.default_model_architecture is not None
    }

    assert len(policies) == 11
    assert {
        (policy.task_ref, policy.architecture, policy.program_mode)
        for policy in policies
    } == expected
    assert all(policy.model_family == policy.architecture for policy in policies)
    assert all(policy.policy_revision == "1.0.0" for policy in policies)
    assert all(policy.study_qualified is False for policy in policies)
    assert all(policy.study_evidence_refs == () for policy in policies)


def test_policy_codec_is_exact_and_registry_has_no_general_fallback() -> None:
    first = training_search_space_policies()[0]
    restored = TrainingSearchSpacePolicy.from_document(first.to_document())
    assert restored == first
    assert restored.canonical_digest == first.canonical_digest

    with pytest.raises(TrainingSearchSpacePolicyError, match="No exact qualified"):
        training_search_space_policy(
            task_ref=first.task_ref,
            backend_ref=first.backend_ref,
            model_family="resnet18",
            program_mode=first.program_mode,
        )
    with pytest.raises(TrainingSearchSpacePolicyError, match="No exact qualified"):
        training_search_space_policy(
            task_ref=first.task_ref,
            backend_ref=first.backend_ref,
            model_family=first.model_family,
            program_mode=GROUND_ROBOTICS_PROGRAM_MODE_ID,
        )
    with pytest.raises(TrainingSearchSpacePolicyError, match="No exact qualified"):
        training_search_space_policy(
            task_ref=first.task_ref,
            backend_ref=first.backend_ref,
            model_family=first.model_family,
            program_mode=first.program_mode,
            policy_revision="999.0.0",
        )

    assert TRAINING_SEARCH_SPACE_POLICY_REVISION == "1.0.0"
