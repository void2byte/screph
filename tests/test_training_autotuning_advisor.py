from __future__ import annotations

from dataclasses import replace

import pytest

from training_experiments.autotuning import (
    AUGMENTATION_OFF_REF,
    DRAFT_DATASET_CONTEXT,
    RUNTIME_CAPACITY_UNCONFIRMED_WARNING,
    RuntimeCapabilityEvidence,
    TrainingDatasetIdentity,
    TrainingRecipeAdvice,
    TrainingRecipeAdviceRequest,
    TrainingRecipeAdviceStaleError,
    TrainingRecipeAdvisorError,
    TrainingRecipeSnapshot,
    advise_training_recipe,
    build_training_dataset_profile,
    recipe_advice_rationale_text,
    require_training_recipe_advice_applicable,
)
from training_experiments.model_catalog import (
    CLASSIFICATION_TASK_REF,
    DETECTION_TASK_REF,
    training_backend_for_model,
)
from training_experiments.training_mode_policy import (
    GENERAL_PROGRAM_MODE_ID,
    training_mode_policy,
)


def _identity() -> TrainingDatasetIdentity:
    return TrainingDatasetIdentity(
        context_kind=DRAFT_DATASET_CONTEXT,
        dataset_id="dataset:advisor-test",
        draft_revision=3,
    )


def _recipe(**changes: object) -> TrainingRecipeSnapshot:
    values: dict[str, object] = {
        "pretrained": True,
        "epochs": 12,
        "batch_size": 8,
        "learning_rate": 0.002,
        "image_size": 224,
        "validation_fraction": 0.2,
        "test_fraction": 0.1,
        "seed": 42,
        "augmentation_recipe_ref": AUGMENTATION_OFF_REF,
        "requested_device": "cpu",
        "executor_id": "local",
        "world_size": 1,
    }
    values.update(changes)
    return TrainingRecipeSnapshot(**values)  # type: ignore[arg-type]


def _classification_request(
    *,
    recipe: TrainingRecipeSnapshot | None = None,
    runtime: RuntimeCapabilityEvidence | None = None,
) -> TrainingRecipeAdviceRequest:
    rows = tuple(
        {
            "sample_id": f"sample-{index}",
            "group_id": f"group-{index}",
            "split": "train" if index < 10 else "validation",
            "width": 224,
            "height": 224,
            "class_id": "class-a" if index % 2 == 0 else "class-b",
        }
        for index in range(12)
    )
    profile = build_training_dataset_profile(
        task_ref=CLASSIFICATION_TASK_REF,
        identity=_identity(),
        class_ids=("class-a", "class-b"),
        rows=rows,
    )
    architecture = "mobilenet_v3_small"
    return TrainingRecipeAdviceRequest(
        task_ref=CLASSIFICATION_TASK_REF,
        architecture=architecture,
        backend_ref=training_backend_for_model(
            CLASSIFICATION_TASK_REF, architecture
        ).backend_ref,
        model_family=architecture,
        program_mode=GENERAL_PROGRAM_MODE_ID,
        mode_policy_digest=training_mode_policy(
            GENERAL_PROGRAM_MODE_ID
        ).canonical_digest,
        search_policy_revision="1.0.0",
        dataset_profile=profile,
        current_recipe=recipe or _recipe(),
        runtime_capability=runtime,
    )


def _detection_request(
    *, runtime: RuntimeCapabilityEvidence | None
) -> TrainingRecipeAdviceRequest:
    rows = tuple(
        {
            "sample_id": f"detect-{index}",
            "group_id": f"detect-group-{index}",
            "split": "train" if index < 4 else "validation",
            "width": 1000,
            "height": 1000,
            "objects": (
                {
                    "class_id": "target",
                    "bbox": {"x": 10, "y": 10, "w": 50, "h": 50},
                },
            ),
        }
        for index in range(6)
    )
    profile = build_training_dataset_profile(
        task_ref=DETECTION_TASK_REF,
        identity=_identity(),
        class_ids=("target",),
        rows=rows,
    )
    architecture = "fasterrcnn_mobilenet_v3_large_320_fpn"
    return TrainingRecipeAdviceRequest(
        task_ref=DETECTION_TASK_REF,
        architecture=architecture,
        backend_ref=training_backend_for_model(
            DETECTION_TASK_REF, architecture
        ).backend_ref,
        model_family=architecture,
        program_mode=GENERAL_PROGRAM_MODE_ID,
        mode_policy_digest=training_mode_policy(
            GENERAL_PROGRAM_MODE_ID
        ).canonical_digest,
        search_policy_revision="1.0.0",
        dataset_profile=profile,
        current_recipe=_recipe(batch_size=8, image_size=320),
        runtime_capability=runtime,
    )


def test_advice_is_byte_deterministic_and_does_not_claim_batch_capacity() -> None:
    request = _classification_request()

    first = advise_training_recipe(request)
    second = advise_training_recipe(request)

    assert first.canonical_bytes == second.canonical_bytes
    assert first.canonical_digest == second.canonical_digest
    assert TrainingRecipeAdvice.from_document(first.to_document()) == first
    assert first.advisor_policy_ref == "recipe-advisor:deterministic-heuristics"
    assert first.advisor_policy_revision == "1.0.0"
    assert first.changed_dimensions == tuple(
        item.field for item in first.proposed_patch
    )
    assert "batch_size" not in {item.field for item in first.proposed_patch}
    assert {item.field: item.reason_code for item in first.unchanged_reasons}[
        "batch_size"
    ] == "recipe_advisor.batch_size.runtime_capacity_unconfirmed"
    assert RUNTIME_CAPACITY_UNCONFIRMED_WARNING in first.warnings
    assert require_training_recipe_advice_applicable(first, request) is first
    for item in first.proposed_patch:
        assert recipe_advice_rationale_text(item.rationale_code)
    for item in first.unchanged_reasons:
        assert recipe_advice_rationale_text(item.reason_code)


def test_confirmed_runtime_allows_bounded_batch_and_small_object_image_advice() -> None:
    runtime = RuntimeCapabilityEvidence(
        capability_digest="sha256:" + "1" * 64,
        evidence_ref="runtime-probe:advisor-test",
        resolved_device="cpu",
        max_safe_batch_size=4,
        max_safe_image_size=512,
    )
    advice = advise_training_recipe(_detection_request(runtime=runtime))
    patch = {item.field: item for item in advice.proposed_patch}

    assert patch["batch_size"].after == 4
    assert (
        patch["batch_size"].rationale_code
        == "recipe_advisor.batch_size.exceeds_confirmed_capacity"
    )
    assert patch["image_size"].after == 512
    assert (
        patch["image_size"].rationale_code
        == "recipe_advisor.image_size.small_annotations"
    )
    assert "runtime-probe:advisor-test" in patch["image_size"].evidence_refs
    assert RUNTIME_CAPACITY_UNCONFIRMED_WARNING not in advice.warnings


def test_small_object_image_increase_is_skipped_without_runtime_evidence() -> None:
    advice = advise_training_recipe(_detection_request(runtime=None))
    patch_fields = {item.field for item in advice.proposed_patch}
    unchanged = {item.field: item.reason_code for item in advice.unchanged_reasons}

    assert "batch_size" not in patch_fields
    assert "image_size" not in patch_fields
    assert (
        unchanged["image_size"]
        == "recipe_advisor.image_size.runtime_capacity_unconfirmed"
    )
    assert RUNTIME_CAPACITY_UNCONFIRMED_WARNING in advice.warnings


def test_advice_stale_guard_rejects_recipe_or_policy_changes() -> None:
    original = _classification_request()
    advice = advise_training_recipe(original)
    changed_recipe = replace(original.current_recipe, learning_rate=0.001)
    changed_request = replace(original, current_recipe=changed_recipe)

    with pytest.raises(TrainingRecipeAdviceStaleError, match="stale"):
        require_training_recipe_advice_applicable(advice, changed_request)

    stale_policy_request = replace(
        original,
        mode_policy_digest="sha256:" + "f" * 64,
    )
    with pytest.raises(TrainingRecipeAdvisorError, match="digest differs"):
        advise_training_recipe(stale_policy_request)
    with pytest.raises(TrainingRecipeAdviceStaleError, match="policy context"):
        require_training_recipe_advice_applicable(advice, stale_policy_request)
