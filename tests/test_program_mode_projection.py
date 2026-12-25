from types import SimpleNamespace

import pytest

from screen_selector.cv.settings_access import CV_APP_MODE_KEY
from screen_selector.program_mode_transition_service import ProgramModeTransitionService
from screen_selector.selector.application.program_mode_workspace_refresh import ProgramModeWorkspaceProjection
from screen_selector.selector.application.selector_mode_settings import SELECTOR_APP_MODE_KEY
from tests.test_program_mode_transition import _Settings, _owner


def composed(monkeypatch):
    settings = _Settings()
    owner = _owner(settings)
    calls = []
    monkeypatch.setattr(
        "screen_selector.selector.application.program_mode_workspace_refresh.refresh_cv_mode_workspaces",
        lambda panel, *, context: calls.append((settings.values[CV_APP_MODE_KEY], settings.values[SELECTOR_APP_MODE_KEY])) or (),
    )
    owner.learning_workspace = SimpleNamespace(
        program_mode_transition_blocker=lambda: None,
        validate_program_mode_projection=lambda mode: None,
        refresh_program_mode_context=lambda **context: calls.append(context),
    )
    service = ProgramModeTransitionService(
        owner=owner, settings_manager=settings,
        workspace_projection=ProgramModeWorkspaceProjection(owner),
    )
    return settings, owner, service, calls


def test_all_projections_share_committed_revision_and_round_trip(monkeypatch):
    settings, owner, service, calls = composed(monkeypatch)
    for revision, mode in enumerate(("gui_automation", "industrial", "uav", "general"), 1):
        result = service.transition(mode)
        assert result.ok
        assert result.projection_revision == revision
        assert calls[-2:] == [(mode, mode), {"program_mode": mode, "projection_revision": revision}]
        assert owner.program_mode_projection_revision == revision
        assert owner.cv_panel_widget.program_mode_projection_revision == revision
        assert owner.learning_workspace.program_mode_projection_revision == revision
    assert owner.canvas_controller.cancel_calls == 0


@pytest.mark.parametrize("busy_owner", ["canvas", "cv", "industrial", "uav", "sequence", "learning", "auto_tune", "export", "queued_preview", "preview_timer"])
def test_busy_preflight_never_mutates_or_cancels(monkeypatch, busy_owner):
    settings, owner, service, calls = composed(monkeypatch)
    running = SimpleNamespace(is_running=True)
    if busy_owner == "canvas":
        owner.canvas_controller.program_mode_transition_blocker = lambda: "canvas_creation_active"
    elif busy_owner == "cv":
        owner.cv_panel_widget._cv_apply_jobs = running
    elif busy_owner in {"industrial", "uav"}:
        owner.cv_panel_widget.extension_host = SimpleNamespace(transition_blocker=lambda: busy_owner + ":operation_active")
    elif busy_owner == "sequence":
        owner.cv_panel_widget.video_cv_workspace = SimpleNamespace(controller=running)
    elif busy_owner == "auto_tune":
        owner.cv_panel_widget._auto_tune_request_dispatcher = SimpleNamespace(active_count=0, queued_count=1)
    elif busy_owner == "export":
        owner.cv_panel_widget.video_cv_workspace = SimpleNamespace(_export_thread=object())
    elif busy_owner == "queued_preview":
        owner.cv_panel_widget.video_cv_workspace = SimpleNamespace(_pending_window_preview=True)
    elif busy_owner == "preview_timer":
        owner.cv_panel_widget.video_cv_workspace = SimpleNamespace(_preview_timer=SimpleNamespace(isActive=lambda: True))
    else:
        owner.learning_workspace.program_mode_transition_blocker = lambda: "learning_operation_active"
    result = service.transition("uav")
    assert not result.ok and result.status == "busy"
    assert result.effective_mode == "general"
    assert not settings.writes and not calls
    assert service.projection_revision == 0


def test_incomplete_projection_stays_blocked_until_successful_refresh(monkeypatch):
    settings, owner, service, calls = composed(monkeypatch)
    monkeypatch.setattr(
        "screen_selector.selector.application.program_mode_workspace_refresh.refresh_cv_mode_workspaces",
        lambda panel, *, context: ("broken.refresh",),
    )
    assert service.transition("uav").status == "partial_failed"
    current = service.publish_current_state()
    assert not current.ok
    assert not current.program_runtime["projection_ready"]
    assert current.program_runtime["errors"]
    monkeypatch.setattr(
        "screen_selector.selector.application.program_mode_workspace_refresh.refresh_cv_mode_workspaces",
        lambda panel, *, context: (),
    )
    result = service.transition("general")
    assert result.ok and not service.projection_error
    assert result.program_runtime["projection_ready"]
    assert result.program_runtime["projection_revision"] == result.projection_revision == 1


def test_stage_exceptions_return_exact_failure_and_rollback(monkeypatch):
    settings, owner, service, calls = composed(monkeypatch)
    transition = owner.mode_transition_service.transition
    def fail_target(mode):
        if str(getattr(mode, "value", mode)) == "uav":
            raise RuntimeError("selector_refresh_broken")
        return transition(mode)
    monkeypatch.setattr(owner.mode_transition_service, "transition", fail_target)
    result = service.transition("uav")
    assert result.status == "failed_rolled_back"
    assert result.error == "selector_mode_stage_failed:selector_refresh_broken"
    assert settings.values[CV_APP_MODE_KEY] == settings.values[SELECTOR_APP_MODE_KEY] == "general"


def test_rollback_exception_is_partial_and_cannot_publish_ready(monkeypatch):
    settings, owner, service, calls = composed(monkeypatch)
    def fail(mode):
        raise RuntimeError("selector_unavailable")
    monkeypatch.setattr(owner.mode_transition_service, "transition", fail)
    result = service.transition("uav")
    assert result.status == "partial_failed"
    assert "selector_mode_stage_failed" in result.rollback_result["error"]
    assert not service.publish_current_state().ok
    assert owner.canvas_controller.cancel_calls == 0


def test_projection_dependency_failure_precedes_settings_and_canvas(monkeypatch):
    settings, owner, service, calls = composed(monkeypatch)
    def fail(mode):
        raise RuntimeError("registry_unavailable")
    owner.cv_panel_widget.video_cv_workspace = SimpleNamespace(_provider_registry_builder=fail)
    result = service.transition("uav")
    assert result.status == "failed"
    assert result.error == "program_mode_preflight_failed:registry_unavailable"
    assert not settings.writes and not calls
    assert owner.canvas_controller.cancel_calls == 0


def test_refresh_failure_rolls_back_every_projection_and_revision(monkeypatch):
    settings, owner, service, calls = composed(monkeypatch)
    def learning_refresh(**context):
        calls.append(context)
        if context["program_mode"] == "uav":
            raise RuntimeError("learning_refresh_failed")
    owner.learning_workspace.refresh_program_mode_context = learning_refresh
    result = service.transition("uav")
    assert not result.ok and result.status == "failed_rolled_back"
    assert result.rollback_result["ok"]
    assert result.effective_mode == "general"
    assert calls == [("uav", "uav"), {"program_mode": "uav", "projection_revision": 1},
                     ("general", "general"), {"program_mode": "general", "projection_revision": 0}]
    assert owner.program_mode_projection_revision == service.projection_revision == 0
    assert owner.canvas_controller.cancel_calls == 0


def test_refresh_rollback_failure_is_reported_with_actual_state(monkeypatch):
    settings, owner, service, calls = composed(monkeypatch)
    monkeypatch.setattr(
        "screen_selector.selector.application.program_mode_workspace_refresh.refresh_cv_mode_workspaces",
        lambda panel, *, context: ("broken.refresh",),
    )
    result = service.transition("uav")
    assert result.status == "partial_failed"
    assert not result.rollback_result["ok"]
    assert result.rollback_result["error"] == "projection_rollback_failed:broken.refresh"
    assert settings.values[CV_APP_MODE_KEY] == settings.values[SELECTOR_APP_MODE_KEY] == "general"
    assert service.projection_revision == 0


@pytest.mark.parametrize("mode,error", [("unknown", "program_mode_invalid"), ("ground_robotics", "program_mode_deferred")])
def test_unavailable_projection_never_refreshes(monkeypatch, mode, error):
    settings, owner, service, calls = composed(monkeypatch)
    result = service.transition(mode)
    assert not result.ok and result.error == error
    assert not settings.writes and not calls


def test_reentrant_transition_is_busy_without_mutation(monkeypatch):
    settings, owner, service, calls = composed(monkeypatch)
    nested = []
    def refresh(**context):
        nested.append(service.transition("gui_automation"))
    owner.learning_workspace.refresh_program_mode_context = refresh
    result = service.transition("industrial")
    assert result.ok and result.effective_mode == "industrial"
    assert nested[0].status == "busy"
    assert settings.writes == [(CV_APP_MODE_KEY, "industrial"), (SELECTOR_APP_MODE_KEY, "industrial")]


def test_final_snapshot_failure_rolls_back_projection_before_publication(monkeypatch):
    settings, owner, service, calls = composed(monkeypatch)
    snapshots = service._runtime_snapshots
    count = 0

    def fail_after_refresh():
        nonlocal count
        count += 1
        if count == 2:
            return {}, {}, ("program.runtime.snapshot_failed",)
        return snapshots()

    monkeypatch.setattr(service, "_runtime_snapshots", fail_after_refresh)
    result = service.transition("uav")
    assert not result.ok and result.status == "runtime_failed_rolled_back"
    assert result.error == "program_runtime_snapshot_failed"
    assert result.effective_mode == "general"
    assert settings.values[CV_APP_MODE_KEY] == settings.values[SELECTOR_APP_MODE_KEY] == "general"
    assert result.projection_revision == service.projection_revision == 0
    assert owner.program_mode_projection_revision == owner.learning_workspace.program_mode_projection_revision == 0
    assert calls[-1] == {"program_mode": "general", "projection_revision": 0}
