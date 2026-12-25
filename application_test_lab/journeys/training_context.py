"""Small real Learning domain projection; no ML runtime or training required."""


def training_context():
    from training_experiments.autotuning import (
        AUGMENTATION_OFF_REF, DRAFT_DATASET_CONTEXT, TrainingAgentContext,
        TrainingAgentReadiness, TrainingDatasetIdentity, TrainingRecipeAdviceRequest,
        TrainingRecipeSnapshot, advise_training_recipe, build_training_dataset_profile,
    )
    from training_experiments.model_catalog import CLASSIFICATION_TASK_REF, training_backend_for_model
    from training_experiments.training_mode_policy import GENERAL_PROGRAM_MODE_ID, training_mode_policy

    profile = build_training_dataset_profile(
        task_ref=CLASSIFICATION_TASK_REF,
        identity=TrainingDatasetIdentity(context_kind=DRAFT_DATASET_CONTEXT, dataset_id="synthetic", draft_revision=1),
        class_ids=("a", "b"), rows=tuple(dict(sample_id=str(i), group_id=str(i),
            split="train" if i < 8 else "validation", width=224, height=224, class_id="a" if i % 2 else "b")
            for i in range(10)))
    architecture = "mobilenet_v3_small"
    request = TrainingRecipeAdviceRequest(
        task_ref=CLASSIFICATION_TASK_REF, architecture=architecture,
        backend_ref=training_backend_for_model(CLASSIFICATION_TASK_REF, architecture).backend_ref,
        model_family=architecture, program_mode=GENERAL_PROGRAM_MODE_ID,
        mode_policy_digest=training_mode_policy(GENERAL_PROGRAM_MODE_ID).canonical_digest,
        search_policy_revision="1.0.0", dataset_profile=profile,
        current_recipe=TrainingRecipeSnapshot(pretrained=True, epochs=12, batch_size=8,
            learning_rate=0.002, image_size=224, validation_fraction=0.2, test_fraction=0.1, seed=42,
            augmentation_recipe_ref=AUGMENTATION_OFF_REF, requested_device="cpu", executor_id="local", world_size=1))
    return TrainingAgentContext(project_ref="project:synthetic", subject_ref="draft:synthetic",
        stale_token="sha256:" + "a" * 64, request=request,
        readiness=TrainingAgentReadiness(status="blocked", next_step_code="runtime.prepare", runtime_status="missing",
            blocker_codes=("runtime.missing",), runtime_blocker_codes=("runtime.missing",)),
        advice=advise_training_recipe(request))
