"""Project the shared training policy without owning program or dataset state."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from learning_data import CLASSIFICATION_TASK_REF

from training_experiments.training_mode_policy import (
    TrainingActionDecision,
    diagnose_training_action,
    require_current_profile_action_allowed,
    training_mode_policy,
)


ACTION_BINDINGS = {
    "new_dataset_action": "dataset.create",
    "import_files_action": "dataset.import.files",
    "add_data_files_menu_action": "dataset.import.files",
    "import_folder_action": "dataset.import.folder",
    "add_data_folder_menu_action": "dataset.import.folder",
    "selector_import_action": "dataset.import.canvas",
    "add_data_canvas_menu_action": "dataset.import.canvas",
    "capture_import_action": "dataset.import.capture_timeline",
    "add_data_capture_menu_action": "dataset.import.capture_timeline",
    "demo_dataset_action": "dataset.demo.open",
    "demo_training_suite_action": "training.demo_suite.run",
    "training_environment_menu_action": "training.environment.prepare",
    "annotate_dataset_action": "annotation.manual",
    "generate_dataset_action": "dataset.import.files",
}


def current_program_mode(workspace) -> str:
    service = getattr(workspace._main_window, "program_mode_transition_service", None)
    projection_error = str(getattr(service, "projection_error", "") or "")
    if projection_error:
        raise ValueError(projection_error)
    injected = getattr(workspace, "_program_mode_context", None)
    if injected is not None:
        return training_mode_policy(injected).program_mode
    publish = getattr(service, "publish_current_state", None)
    result = publish() if callable(publish) else None
    mode = str(getattr(result, "effective_mode", "") or "")
    # Validate before handing a context to any consumer; no General fallback.
    return training_mode_policy(mode).program_mode


def require_action(workspace, action_id: str, *, task_ref: str = "") -> None:
    require_current_profile_action_allowed(
        current_program_mode(workspace), action_id, task_ref=task_ref,
    )


def dataset_creation_available(workspace) -> bool:
    """A new draft chooses its task; the retained draft supplies no task gate."""
    try:
        workspace._require_dataset_mutation("dataset.create")
    except ValueError:
        return False
    return not bool(getattr(getattr(workspace, "demo_training_suite", None), "is_running", False))


def refresh(workspace, *, program_mode=None, projection_revision=None) -> None:
    try:
        mode = training_mode_policy(program_mode).program_mode if program_mode is not None else current_program_mode(workspace)
    except ValueError:
        mode = ""
    workspace._program_mode_context = mode
    if projection_revision is not None:
        workspace._program_mode_projection_revision = projection_revision
    workspace.training_panel.set_program_mode(mode)
    workspace._sync_canvas_annotation_actions(program_mode=mode)


def project_actions(workspace, *, program_mode=None) -> None:
    """Final action availability: current policy intersected with owner state.

    Does not refresh the training panel or invoke presentation, so activation,
    dataset binding and runtime snapshots can use the same projection safely.
    """
    try:
        mode = training_mode_policy(program_mode).program_mode if program_mode is not None else current_program_mode(workspace)
    except ValueError:
        mode = ""
    task_ref = workspace.training_panel.training_task_ref
    unlocked = not workspace._training_data_locked()
    has_store = getattr(workspace, "_store", None) is not None
    demo_running = bool(getattr(getattr(workspace, "demo_training_suite", None), "is_running", False))
    for name, action_id in ACTION_BINDINGS.items():
        action = getattr(workspace, name, None)
        if action is None:
            continue
        if action.property("learningModeBaseTooltip") is None:
            action.setProperty("learningModeBaseTooltip", action.toolTip())
        try:
            # Creating a draft chooses its own task in the wizard. The opened
            # draft only supplies task context for actions that operate on it.
            action_task = "" if action_id == "dataset.create" else task_ref
            # Flowers owns its classification task; the currently opened draft
            # does not supply task authority for opening or running that demo.
            if action_id in {"dataset.demo.open", "training.demo_suite.run"}:
                action_task = CLASSIFICATION_TASK_REF
            decision = diagnose_training_action(mode, action_id, task_ref=action_task)
            allowed = decision.decision is TrainingActionDecision.ALLOWED
            reason = decision.reason_code
        except ValueError:
            allowed, reason = False, "program_mode_unresolved"
        state_available = unlocked
        if action_id in {"dataset.create", "dataset.demo.open", "training.demo_suite.run"}:
            state_available = state_available and not demo_running
        elif action_id.startswith("dataset.import."):
            state_available = state_available and has_store
            if action_id == "dataset.import.canvas":
                state_available = state_available and getattr(workspace._canvas_controller, "image_source", None) is not None
        elif action_id == "training.environment.prepare":
            state_available = state_available and getattr(workspace, "_ml_runtime_status", "unknown") != "valid"
        elif action_id == "annotation.manual":
            state_available = state_available and has_store
        action.setEnabled(allowed and state_available)
        if not allowed:
            action.setToolTip(QCoreApplication.translate("LearningWorkspaceCoordinator",
                "Действие недоступно в текущем режиме: {reason}"
            ).format(reason=reason))
        else:
            action.setToolTip(str(action.property("learningModeBaseTooltip") or ""))
    for name in ("classification_panel", "detection_panel", "segmentation_panel"):
        panel = getattr(workspace, name, None)
        if panel is None:
            continue
        panel.set_creation_guard(lambda: dataset_creation_available(workspace))
        try:
            decision = diagnose_training_action(mode, "annotation.manual", task_ref=task_ref)
            editable = unlocked and decision.decision is TrainingActionDecision.ALLOWED and workspace._dataset_mutation_available()
        except ValueError:
            editable = False
        panel.set_mode_editable(editable)


def transition_blocker(workspace) -> str | None:
    # Current training artifacts predate the durable mode-context cutover.
    # Do not detach a run by silently interpreting it in a different profile.
    controller = workspace._training_controller
    if controller is not None and (
        controller.is_running or controller.is_probing_environment
    ):
        return "learning_operation_active"
    if workspace._job_controller.is_running or workspace.dataset_assistant.is_busy:
        return "learning_operation_active"
    if workspace.demo_training_suite.is_running:
        return "learning_demo_suite_active"
    if any(getattr(getattr(workspace, name, None), "has_pending_annotation", False) for name in ("detection_canvas", "segmentation_canvas")):
        return "learning_annotation_gesture_active"
    if workspace._inference_result is not None or workspace._pending_prompt_segmentation is not None:
        return "learning_canvas_operation_active"
    return None
