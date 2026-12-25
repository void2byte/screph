"""Desktop projection owned by the whole-program transition coordinator."""

from __future__ import annotations

import logging

from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.panel.workspace_refresh import refresh_cv_mode_workspaces
from screen_selector.program_mode import program_mode_profile

logger = logging.getLogger(__name__)


class ProgramModeWorkspaceProjection:
    """Validate before mutation and refresh existing workspace owners together.

    This adapter never owns a run, cancels work or changes persisted recipes.
    Operation readiness (weights, calibration, devices) belongs to each run.
    """

    def __init__(self, owner: object) -> None:
        self.owner = owner

    def preflight(self, requested_mode: object) -> str | None:
        profile = program_mode_profile(requested_mode)
        panel = getattr(self.owner, "cv_panel_widget", None)
        if panel is None:
            raise RuntimeError("cv_panel_missing")
        calibration = getattr(self.owner, "camera_calibration_workspace", None)
        if calibration is not None:
            reason = calibration.program_mode_transition_blocker()
            if reason:
                return str(reason)
            calibration.validate_program_mode_projection(profile.mode.value)
        canvas = getattr(self.owner, "canvas_controller", None)
        blocker = getattr(canvas, "program_mode_transition_blocker", None)
        if callable(blocker):
            reason = blocker()
            if reason:
                return str(reason)
        jobs = getattr(panel, "_cv_apply_jobs", None)
        if bool(getattr(jobs, "is_running", False)):
            return "cv_operation_active"
        dispatcher = getattr(panel, "_auto_tune_request_dispatcher", None)
        if (getattr(dispatcher, "active_count", 0) or getattr(dispatcher, "queued_count", 0)
                or bool(getattr(getattr(panel, "auto_tune_tasks", None), "busy", False))):
            return "cv_auto_tune_active"
        from mode_plugins.qt_host import panel_extension_blocker

        reason = panel_extension_blocker(panel)
        if reason:
            return reason
        video = getattr(panel, "video_cv_workspace", None)
        if bool(getattr(getattr(video, "controller", None), "is_running", False)):
            return "sequence_operation_active"
        if getattr(video, "_export_thread", None) is not None:
            return "sequence_export_active"
        timer = getattr(video, "_preview_timer", None)
        if (bool(getattr(video, "_pending_window_preview", False))
                or (timer is not None and timer.isActive())):
            return "sequence_preview_pending"
        learning = getattr(self.owner, "learning_workspace", None)
        if learning is not None:
            reason = learning.program_mode_transition_blocker()
            if reason:
                return str(reason)
            learning.validate_program_mode_projection(profile.mode.value)
        # Passive target catalog construction happens before any settings write.
        # Missing assets remain operation-level blockers in the catalog.
        builder = getattr(video, "_provider_registry_builder", None)
        if callable(builder):
            builder(AppMode(profile.cv_mode))
        return None

    def refresh(self, program_mode: str, revision: int) -> None:
        panel = self.owner.cv_panel_widget
        selector = getattr(self.owner, "mode_transition_service", None)
        refresh_selector = getattr(selector, "refresh_current_mode_consumers", None)
        if callable(refresh_selector):
            # Recovery clears the previous projection error immediately before
            # this phase; re-enable the existing tools through their owner.
            refresh_selector()
        failures = list(refresh_cv_mode_workspaces(panel, context="ProgramModeTransitionService"))
        calibration = getattr(self.owner, "camera_calibration_workspace", None)
        if calibration is not None:
            try:
                calibration.refresh_program_mode_context(
                    program_mode=program_mode, projection_revision=revision,
                )
            except Exception:
                logger.exception("Camera calibration program mode projection refresh failed")
                failures.append("camera_calibration_program_mode_refresh")
        recording = getattr(self.owner, "action_recording_workspace", None)
        if recording is not None:
            recording.refresh_program_mode_context()
        sequence = getattr(self.owner, "sequence_workspace", None)
        if sequence is not None:
            try:
                sequence.refresh_program_mode_context()
            except Exception:
                logger.exception("Sequence program mode projection refresh failed")
                failures.append("sequence_program_mode_refresh")
        learning = getattr(self.owner, "learning_workspace", None)
        if learning is not None:
            try:
                learning.refresh_program_mode_context(
                    program_mode=program_mode, projection_revision=revision,
                )
            except Exception:
                logger.exception("Learning program mode projection refresh failed")
                failures.append("learning_program_mode_refresh")
        if failures:
            raise RuntimeError(",".join(failures))
        # Publish one observation after every dependent owner refreshed.
        # Policy versions and immutable run origins stay module-owned.
        for consumer in (self.owner, panel, sequence, learning, calibration):
            if consumer is not None:
                consumer.program_mode_projection_revision = revision

    def refresh_action_admission(self) -> None:
        """Project the final failure latch without refreshing catalogs or starting work."""
        calibration = getattr(self.owner, "camera_calibration_workspace", None)
        if calibration is not None:
            calibration.refresh_action_admission()
        recording = getattr(self.owner, "action_recording_workspace", None)
        if recording is not None:
            recording.refresh_program_mode_context()
        learning = getattr(self.owner, "learning_workspace", None)
        if learning is not None:
            learning._sync_canvas_annotation_actions()
