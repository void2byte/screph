"""Learning-owned read-only context and entrypoint for the common Agent UI."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QToolButton

from ai_agent.adapters.model_training import ModelTrainingAgentPort
from ai_agent.settings_access import agent_refusal, agent_refusal_text
from ai_agent.ui.model_training_workspace import open_model_training_agent_workspace_window
from ai_agent.ui.selector_integration import ensure_selector_agent_runtime
from llm.core.errors import LLMNotConfiguredError
from llm.core.profiles import LLMProfileService
from project_core import canonical_json_digest
from training_experiments.autotuning import (
    AUGMENTATION_OFF_REF,
    AUGMENTATION_STANDARD_REF,
    TrainingAgentContext,
    TrainingAgentReadiness,
    TrainingRecipeAdviceRequest,
    TrainingRecipeSnapshot,
    build_training_agent_context,
)
from training_experiments.model_catalog import training_backend_for_model
from training_experiments.training_mode_policy import training_mode_policy

from .training_agent_profile import capture_training_agent_dataset_profile


class ModelTrainingAgentLauncher(QToolButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("learningModelTrainingAgentButton")
        self.retranslate_ui()

    def retranslate_ui(self):
        self.setText(self.tr("Агент"))
        self.setAccessibleName(self.tr("Открыть помощника обучения моделей"))
        self.setToolTip(self.tr("Обсудить текущий датасет и настройки обучения с агентом."))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()


def capture_context(workspace) -> TrainingAgentContext:
    store = workspace._store
    if store is None:
        raise ValueError(QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Сначала выберите датасет для обсуждения обучения.",
        ))
    panel = workspace.training_panel
    execution = panel.execution_request()
    recipe = TrainingRecipeSnapshot(
        pretrained=panel.pretrained_checkbox.isChecked(),
        epochs=panel.epochs_spin.value(),
        batch_size=panel.batch_spin.value(),
        learning_rate=float(panel.learning_rate_spin.value()),
        image_size=panel.image_size_spin.value(),
        validation_fraction=float(panel.validation_spin.value()),
        test_fraction=float(panel.test_fraction_spin.value()),
        seed=panel.seed_spin.value(),
        augmentation_recipe_ref=(
            AUGMENTATION_STANDARD_REF
            if panel.augmentation_checkbox.isChecked() else AUGMENTATION_OFF_REF
        ),
        requested_device=str(panel.device_combo.currentData()),
        executor_id=execution.executor,
        world_size=execution.ray_num_workers if execution.executor == "ray" else 1,
    )
    program_mode = workspace._current_program_mode()
    workspace._require_mode_action("training.recipe.advise", task_ref=panel.training_task_ref)
    policy = training_mode_policy(program_mode)
    profile = capture_training_agent_dataset_profile(store, recipe=recipe)
    architecture = panel.training_architecture
    request = TrainingRecipeAdviceRequest(
        task_ref=profile.task_ref,
        architecture=architecture,
        backend_ref=training_backend_for_model(profile.task_ref, architecture).backend_ref,
        model_family=architecture,
        program_mode=program_mode,
        mode_policy_digest=policy.canonical_digest,
        search_policy_revision="1.0.0",
        dataset_profile=profile,
        current_recipe=recipe,
    )
    ready = panel.readiness().can_start
    runtime_status = {
        "valid": "ready", "missing": "missing", "broken": "failed",
        "skipped": "missing", "unknown": "unknown",
    }.get(workspace._ml_runtime_status, "unknown")
    runtime_ready = runtime_status == "ready"
    return build_training_agent_context(
        project_ref="project:" + canonical_json_digest({"scope": workspace._scope_identity}).split(":")[-1],
        subject_ref="draft:" + canonical_json_digest({"id": store.draft_id}).split(":")[-1],
        stale_token=canonical_json_digest({
            "request": request.canonical_digest, "ready": ready, "runtime": runtime_status,
        }),
        request=request,
        readiness=TrainingAgentReadiness(
            status="ready" if ready else "blocked",
            next_step_code="training.start" if ready else "training.review_readiness",
            blocker_codes=() if ready else ("training.readiness_blocked",),
            runtime_status=runtime_status,
            runtime_blocker_codes=() if runtime_ready else ("ml.runtime_not_ready",),
        ),
    )


def open_workspace(workspace):
    try:
        # Role validation happens before opening or sending anything. No other
        # configured role becomes a fallback for this specialized competence.
        try:
            LLMProfileService(workspace._settings_manager).resolve_profile_and_model(
                feature="model_training"
            )
        except LLMNotConfiguredError:
            raise ValueError(QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Настройте подключение и модель для роли «Помощник обучения» в настройках LLM.",
            )) from None
        runtime = ensure_selector_agent_runtime(workspace._main_window)
        if code := agent_refusal(runtime.settings_access.load(), reading=True):  # it only opens the window
            raise ValueError(agent_refusal_text(code))
        port = ModelTrainingAgentPort(lambda: capture_context(workspace))
        return open_model_training_agent_workspace_window(
            workspace.learning_page, runtime=runtime, port=port
        )
    except Exception as error:
        workspace._show_operation_failure(QCoreApplication.translate(
            "LearningWorkspaceCoordinator", "Не удалось открыть помощника обучения: {error}"
        ).format(error=str(error)))
        return None
