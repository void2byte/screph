from __future__ import annotations

from dataclasses import replace
import json

import pytest

from project_core import canonical_json_digest
from training_experiments.autotuning import (
    AUGMENTATION_OFF_REF,
    DRAFT_DATASET_CONTEXT,
    RuntimeCapabilityEvidence,
    TrainingAgentActivity,
    TrainingAgentContext,
    TrainingAgentContextError,
    TrainingAgentMetric,
    TrainingAgentReadiness,
    TrainingDatasetIdentity,
    TrainingRecipeAdviceRequest,
    TrainingRecipeAdviceStaleError,
    TrainingRecipeSnapshot,
    advise_training_recipe,
    build_training_dataset_profile,
)
from training_experiments.model_catalog import (
    CLASSIFICATION_TASK_REF,
    training_backend_for_model,
)
from training_experiments.training_mode_policy import (
    GENERAL_PROGRAM_MODE_ID,
    training_mode_policy,
)


def _request(
    *,
    dataset_id: str = "dataset:assistant-context",
    runtime_capability: RuntimeCapabilityEvidence | None = None,
) -> TrainingRecipeAdviceRequest:
    profile = build_training_dataset_profile(
        task_ref=CLASSIFICATION_TASK_REF,
        identity=TrainingDatasetIdentity(
            context_kind=DRAFT_DATASET_CONTEXT,
            dataset_id=dataset_id,
            draft_revision=4,
        ),
        class_ids=("class-a", "class-b"),
        rows=tuple(
            {
                "sample_id": f"private-sample-{index}",
                "group_id": f"private-group-{index}",
                "split": "train" if index < 8 else "validation",
                "width": 224,
                "height": 224,
                "class_id": "class-a" if index % 2 == 0 else "class-b",
            }
            for index in range(10)
        ),
    )
    architecture = "mobilenet_v3_small"
    return TrainingRecipeAdviceRequest(
        task_ref=CLASSIFICATION_TASK_REF,
        architecture=architecture,
        backend_ref=training_backend_for_model(
            CLASSIFICATION_TASK_REF,
            architecture,
        ).backend_ref,
        model_family=architecture,
        program_mode=GENERAL_PROGRAM_MODE_ID,
        mode_policy_digest=training_mode_policy(
            GENERAL_PROGRAM_MODE_ID
        ).canonical_digest,
        search_policy_revision="1.0.0",
        dataset_profile=profile,
        current_recipe=TrainingRecipeSnapshot(
            pretrained=True,
            epochs=12,
            batch_size=8,
            learning_rate=0.002,
            image_size=224,
            validation_fraction=0.2,
            test_fraction=0.1,
            seed=42,
            augmentation_recipe_ref=AUGMENTATION_OFF_REF,
            requested_device="cpu",
            executor_id="local",
            world_size=1,
        ),
        runtime_capability=runtime_capability,
    )


def _context(
    request: TrainingRecipeAdviceRequest | None = None,
) -> TrainingAgentContext:
    request = request or _request()
    return TrainingAgentContext(
        project_ref="project:assistant-context",
        subject_ref="draft:assistant-context",
        stale_token="sha256:" + "a" * 64,
        request=request,
        readiness=TrainingAgentReadiness(
            status="ready",
            next_step_code="training.start",
            runtime_status="ready",
        ),
        advice=advise_training_recipe(request),
        activities=(
            TrainingAgentActivity(
                kind="run",
                ref="run:assistant-context",
                state="completed",
                terminal=True,
                metrics=(
                    TrainingAgentMetric(
                        metric_ref="accuracy",
                        split="validation",
                        value=0.875,
                    ),
                ),
            ),
        ),
    )


def test_training_agent_context_is_deterministic_and_sanitized() -> None:
    private_dataset_path = r"C:\private\datasets\training.sqlite"
    context = _context(_request(dataset_id=private_dataset_path))

    first = context.to_document()
    second = context.to_document()
    encoded = json.dumps(first, ensure_ascii=False, sort_keys=True)

    assert first == second
    assert context.canonical_digest == canonical_json_digest(first)
    assert first["format"] == "screph.agent-model-training-context.v1"
    assert first["policy"]["allowed_actions"] == []
    assert first["privacy"]["raw_content_access"] == "denied"
    assert first["privacy"]["test_access"] == "denied"
    assert first["privacy"]["omitted_reference_fields"] == ["dataset_id"]
    assert first["dataset"]["identity"]["dataset_id"] == ""
    assert first["dataset"]["train_sample_count"] == 8
    assert first["dataset"]["validation_sample_count"] == 2
    assert first["activities"][0]["metrics"] == [
        {"metric_ref": "accuracy", "split": "validation", "value": 0.875}
    ]
    assert private_dataset_path not in encoded
    assert "private-sample" not in encoded
    assert "private-group" not in encoded


def test_training_agent_context_rejects_locked_test_metrics_and_paths() -> None:
    with pytest.raises(TrainingAgentContextError, match="train or validation"):
        TrainingAgentMetric(
            metric_ref="accuracy",
            split="test",
            value=0.9,
        )

    request = _request()
    with pytest.raises(TrainingAgentContextError, match="path-free"):
        replace(_context(request), subject_ref=r"C:\private\dataset")

    with pytest.raises(TrainingAgentContextError, match="path-free"):
        replace(_context(request), project_ref="project/private")


def test_training_agent_context_rejects_stale_advice_and_runtime_mismatch() -> None:
    request = _request()
    advice = advise_training_recipe(request)
    changed_request = replace(
        request,
        current_recipe=replace(request.current_recipe, epochs=13),
    )

    with pytest.raises(TrainingRecipeAdviceStaleError, match="stale"):
        replace(_context(request), request=changed_request, advice=advice)

    runtime = RuntimeCapabilityEvidence(
        capability_digest="sha256:" + "b" * 64,
        evidence_ref="runtime-probe:assistant-context",
        resolved_device="cpu",
        max_safe_batch_size=8,
        max_safe_image_size=224,
    )
    with pytest.raises(TrainingAgentContextError, match="requires ready"):
        TrainingAgentContext(
            project_ref="project:assistant-context",
            subject_ref="draft:assistant-context",
            stale_token="sha256:" + "c" * 64,
            request=_request(runtime_capability=runtime),
            readiness=TrainingAgentReadiness(
                status="blocked",
                next_step_code="runtime.prepare",
                blocker_codes=("runtime.missing",),
                runtime_status="missing",
                runtime_blocker_codes=("runtime.pack_missing",),
            ),
        )
