"""Dataset profile of the current draft for the training assistant."""

from __future__ import annotations

from learning_data.training_draft_projection import project_training_draft
from training_experiments.autotuning import (
    DRAFT_DATASET_CONTEXT,
    TrainingDatasetIdentity,
    TrainingDatasetProfile,
    TrainingRecipeSnapshot,
    build_training_dataset_profile,
)


def capture_training_agent_dataset_profile(
    store, *, recipe: TrainingRecipeSnapshot
) -> TrainingDatasetProfile:
    """Aggregate the train/validation rows that the dataset owner projected."""
    draft = project_training_draft(
        store,
        validation_fraction=recipe.validation_fraction,
        test_fraction=recipe.test_fraction,
        seed=recipe.seed,
    )
    return build_training_dataset_profile(
        task_ref=draft.task_ref,
        identity=TrainingDatasetIdentity(
            context_kind=DRAFT_DATASET_CONTEXT,
            dataset_id=draft.draft_id,
            draft_revision=draft.revision,
        ),
        class_ids=draft.class_ids,
        rows=draft.rows,
    )
