import ast
from pathlib import Path
from types import SimpleNamespace

import pytest

from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.settings_access import CV_APP_MODE_KEY
from screen_selector.program_mode_transition_service import (
    PROGRAM_MODE_TRANSITION_SCHEMA,
    ProgramModeTransitionService,
)
from screen_selector.selector.application.mode_transition_service import (
    ModeTransitionService,
)
from screen_selector.selector.application.selector_mode import SelectorMode
from screen_selector.selector.application.selector_mode_settings import (
    SELECTOR_APP_MODE_KEY,
)


class _Settings:
    def __init__(self, values=None, *, reject_keys=()):
        self.values = dict(
            {
                CV_APP_MODE_KEY: AppMode.GENERAL.value,
                SELECTOR_APP_MODE_KEY: SelectorMode.GENERAL.value,
                **dict(values or {}),
            }
        )
        self.reject_keys = set(reject_keys)
        self.writes = []

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        return expected_type(value) if expected_type and value is not None else value

    def set_setting(self, key, value):
        self.writes.append((key, value))
        if key in self.reject_keys:
            return False
        self.values[key] = value
        return True


class _Canvas:
    def __init__(self):
        self.cancel_calls = 0

    def cancel_active_operation_for_mode_transition(self):
        self.cancel_calls += 1


class _RefreshProbe:
    def __init__(self):
        self.calls = 0

    def refresh_mode_feature_profile(self):
        self.calls += 1

    def refresh_element_tree(self):
        self.calls += 1


class _CvPanel:
    def __init__(self):
        self.enabled = None

    def setEnabled(self, enabled):
        self.enabled = bool(enabled)


class _FakeSelectorTransitionResult:
    ok = True
    status = "applied"
    error = ""

    def as_dict(self):
        return {
            "ok": self.ok,
            "status": self.status,
            "error": self.error,
            "effective_mode": SelectorMode.GENERAL.value,
        }


class _LyingSelectorTransitionService:
    current_mode = SelectorMode.GENERAL

    def __init__(self):
        self.requests = []

    def transition(self, requested_mode):
        self.requests.append(requested_mode)
        return _FakeSelectorTransitionResult()


class _SelectorRollbackFailingService:
    current_mode = SelectorMode.GENERAL

    def __init__(self):
        self.requests = []

    def transition(self, requested_mode):
        self.requests.append(requested_mode)
        requested_value = str(
            getattr(requested_mode, "value", requested_mode) or ""
        ).strip()
        if requested_value == SelectorMode.GENERAL.value:
            self.current_mode = SelectorMode.UAV
            return SimpleNamespace(
                ok=False,
                status="failed",
                previous_mode=SelectorMode.UAV.value,
                requested_mode=SelectorMode.GENERAL.value,
                effective_mode=SelectorMode.UAV.value,
                error="selector_rollback_write_rejected",
            )
        self.current_mode = SelectorMode.UAV
        return SimpleNamespace(
            ok=False,
            status="failed",
            previous_mode=SelectorMode.GENERAL.value,
            requested_mode=requested_value,
            effective_mode=SelectorMode.UAV.value,
            error="selector_apply_failed",
        )


class _SnapshotFailingProgramModeTransitionService(ProgramModeTransitionService):
    def _runtime_snapshots(self):
        return {}, {}, ("program.runtime.snapshot_failed",)


def _owner(settings):
    owner = SimpleNamespace(
        settings_manager=settings,
        canvas_controller=_Canvas(),
        tools_panel=_RefreshProbe(),
        info_panel_controller=_RefreshProbe(),
        cv_panel_widget=_CvPanel(),
        update_status_bar=lambda _message: None,
    )
    owner.mode_transition_service = ModeTransitionService(owner, settings)
    return owner


def test_program_mode_round_trip_checks_alignment_after_both_stages(caplog):
    settings = _Settings()
    owner = _owner(settings)
    service = ProgramModeTransitionService(owner=owner, settings_manager=settings)
    caplog.set_level("ERROR", logger="screen_selector.cv.mode_runtime")

    for mode in (AppMode.GUI_AUTOMATION, AppMode.GENERAL):
        result = service.transition(mode)

        assert result.ok is True
        assert result.status == "applied"
        assert result.effective_mode == mode.value
        assert settings.values[CV_APP_MODE_KEY] == mode.value
        assert settings.values[SELECTOR_APP_MODE_KEY] == mode.value
        assert result.mode_runtime["aligned"] is True
        assert result.mode_runtime_warnings == ()
        # The CV substep does not publish a stale cross-mode snapshot. The
        # enclosing result above is the authoritative combined check.
        assert result.cv_result["mode_runtime"] == {}
        assert result.cv_result["mode_runtime_warnings"] == []

    assert not any("cv.mode_runtime.mode_mismatch" in row.message for row in caplog.records)


def test_standalone_cv_transition_still_reports_cross_mode_mismatch(caplog):
    from screen_selector.cv.app_mode_transition_service import CVAppModeTransitionService

    settings = _Settings()
    owner = _owner(settings)
    service = CVAppModeTransitionService(settings, owner=owner)
    caplog.set_level("ERROR", logger="screen_selector.cv.mode_runtime")

    result = service.transition(AppMode.GUI_AUTOMATION)

    assert result.ok is True
    assert settings.values[CV_APP_MODE_KEY] == AppMode.GUI_AUTOMATION.value
    assert settings.values[SELECTOR_APP_MODE_KEY] == SelectorMode.GENERAL.value
    assert result.mode_runtime["aligned"] is False
    assert result.mode_runtime_warnings == ("cv.selector_mode.mismatch",)
    assert any(
        "cv.mode_runtime.mode_mismatch context=CVAppModeTransitionService.result" in row.message
        for row in caplog.records
    )


def test_program_mode_transition_aligns_industrial_but_not_workflow_ready():
    settings = _Settings()
    owner = _owner(settings)
    service = ProgramModeTransitionService(
        owner=owner,
        settings_manager=settings,
    )

    result = service.transition(AppMode.INDUSTRIAL)

    assert result.ok is True
    assert result.status == "applied"
    assert result.requested_mode == AppMode.INDUSTRIAL.value
    assert result.effective_mode == AppMode.INDUSTRIAL.value
    assert result.cv_result["ok"] is True
    assert result.selector_result["ok"] is True
    assert result.mode_runtime["schema_version"] == "cv-mode-runtime.v1"
    assert result.mode_runtime["cv_mode"] == AppMode.INDUSTRIAL.value
    assert result.mode_runtime["selector_mode"] == SelectorMode.INDUSTRIAL.value
    assert result.mode_runtime["aligned"] is True
    assert result.mode_runtime["ready"] is False
    assert result.mode_runtime_warnings == ()
    assert result.program_runtime["schema_version"] == "program-mode-runtime.v1"
    assert result.program_runtime["program_mode"] == AppMode.INDUSTRIAL.value
    assert result.program_runtime["aligned"] is True
    assert result.program_runtime["mode_runtime_ready"] is False
    assert result.program_runtime["ready"] is False
    assert result.program_runtime["program_mode_profile"]["maturity"] == "foundation"
    assert result.program_runtime["program_mode_profile"]["workflow_ready"] is False
    assert result.mode_profile["mode"] == AppMode.INDUSTRIAL.value
    assert result.mode_profile["maturity"] == "foundation"
    assert result.mode_profile["selectable"] is True
    assert result.mode_profile["workflow_ready"] is False
    assert {
        "source": "cv_mode",
        "code": "industrial_core_workflow_not_ready",
        "mode": AppMode.INDUSTRIAL.value,
        "surface": "industrial_cv_workspace",
        "maturity": "foundation",
        "severity": "error",
    } in result.mode_runtime["blocking_reasons"]
    assert {
        "source": "selector_mode",
        "code": "industrial_core_workflow_not_ready",
        "mode": SelectorMode.INDUSTRIAL.value,
        "surface": "industrial_cv_workspace",
        "maturity": "foundation",
        "severity": "error",
    } in result.mode_runtime["blocking_reasons"]
    assert settings.writes == [
        (CV_APP_MODE_KEY, AppMode.INDUSTRIAL.value),
        (SELECTOR_APP_MODE_KEY, SelectorMode.INDUSTRIAL.value),
    ]
    assert PROGRAM_MODE_TRANSITION_SCHEMA == "program-mode-transition.v6"
    assert result.as_dict()["schema_version"] == PROGRAM_MODE_TRANSITION_SCHEMA
    assert result.as_dict()["mode_runtime"]["ready"] is False
    assert result.as_dict()["program_runtime"]["ready"] is False


def test_program_mode_transition_rejects_deferred_mode_without_writes():
    settings = _Settings()
    owner = _owner(settings)
    service = ProgramModeTransitionService(
        owner=owner,
        settings_manager=settings,
    )

    result = service.transition(AppMode.GROUND_ROBOTICS)

    assert result.ok is False
    assert result.status == "rejected"
    assert result.error == "program_mode_deferred"
    assert result.mode_profile["mode"] == AppMode.GROUND_ROBOTICS.value
    assert result.mode_profile["selectable"] is False
    assert result.mode_profile["maturity"] == "deferred"
    assert result.cv_result == {}
    assert result.selector_result == {}
    assert settings.writes == []
    assert owner.canvas_controller.cancel_calls == 0
    assert result.mode_runtime["cv_mode"] == AppMode.GENERAL.value
    assert result.mode_runtime["selector_mode"] == SelectorMode.GENERAL.value
    assert result.program_runtime["program_mode"] == AppMode.GENERAL.value
    assert result.program_runtime["ready"] is True


def test_program_mode_transition_rolls_back_cv_when_selector_transition_fails(caplog):
    settings = _Settings(reject_keys={SELECTOR_APP_MODE_KEY})
    owner = _owner(settings)
    service = ProgramModeTransitionService(
        owner=owner,
        settings_manager=settings,
    )

    result = service.transition(AppMode.UAV)

    assert result.ok is False
    assert result.status == "failed_rolled_back"
    assert result.error == "selector_mode_apply_failed:selector_mode_settings_write_rejected"
    assert result.cv_result["ok"] is True
    assert result.selector_result["ok"] is False
    assert result.rollback_result["ok"] is True
    assert result.rollback_result["effective_mode"] == AppMode.GENERAL.value
    assert settings.values[CV_APP_MODE_KEY] == AppMode.GENERAL.value
    assert settings.values[SELECTOR_APP_MODE_KEY] == SelectorMode.GENERAL.value
    assert settings.writes == [
        (CV_APP_MODE_KEY, AppMode.UAV.value),
        (SELECTOR_APP_MODE_KEY, SelectorMode.UAV.value),
        (SELECTOR_APP_MODE_KEY, SelectorMode.GENERAL.value),
        (CV_APP_MODE_KEY, AppMode.GENERAL.value),
    ]
    assert result.mode_runtime["cv_mode"] == AppMode.GENERAL.value
    assert result.mode_runtime["selector_mode"] == SelectorMode.GENERAL.value
    assert result.mode_runtime["ready"] is True
    assert result.program_runtime["program_mode"] == AppMode.GENERAL.value
    assert result.program_runtime["ready"] is True
    # The failed Selector stage still diagnoses its own rejected transition.
    # CV substeps must not add snapshots taken before the rollback completes.
    assert not any(
        "cv.mode_runtime.mode_mismatch context=CVAppModeTransitionService.result" in row.message
        for row in caplog.records
    )


def test_program_mode_transition_reports_partial_failure_when_selector_rollback_fails():
    settings = _Settings()
    selector_service = _SelectorRollbackFailingService()
    owner = SimpleNamespace(settings_manager=settings)
    service = ProgramModeTransitionService(
        owner=owner,
        settings_manager=settings,
        selector_transition_service=selector_service,
    )

    result = service.transition(AppMode.UAV)

    assert result.ok is False
    assert result.status == "partial_failed"
    assert result.error == "selector_apply_failed"
    assert result.requested_mode == AppMode.UAV.value
    assert result.effective_mode == ""
    assert result.cv_result["ok"] is True
    assert result.selector_result["ok"] is False
    assert result.selector_result["effective_mode"] == SelectorMode.UAV.value
    assert result.rollback_result["ok"] is False
    assert result.rollback_result["status"] == "partial_failed"
    assert result.rollback_result["error"] == (
        "selector:selector_rollback_write_rejected"
    )
    assert result.rollback_result["cv_result"]["ok"] is True
    assert result.rollback_result["cv_result"]["effective_mode"] == (
        AppMode.GENERAL.value
    )
    assert result.rollback_result["selector_result"]["ok"] is False
    assert result.rollback_result["selector_result"]["effective_mode"] == (
        SelectorMode.UAV.value
    )
    assert result.as_dict()["schema_version"] == PROGRAM_MODE_TRANSITION_SCHEMA
    assert result.as_dict()["rollback_result"]["selector_result"]["error"] == (
        "selector_rollback_write_rejected"
    )
    assert selector_service.requests == [SelectorMode.UAV, SelectorMode.GENERAL.value]
    assert settings.values[CV_APP_MODE_KEY] == AppMode.GENERAL.value
    assert settings.values[SELECTOR_APP_MODE_KEY] == SelectorMode.GENERAL.value
    assert result.mode_runtime["cv_mode"] == AppMode.GENERAL.value
    assert result.mode_runtime["selector_mode"] == SelectorMode.UAV.value
    assert result.program_runtime["program_mode"] == ""
    assert result.program_runtime["ready"] is False


def test_program_mode_transition_rolls_back_when_runtime_post_check_mismatches(caplog):
    settings = _Settings()
    selector_service = _LyingSelectorTransitionService()
    owner = SimpleNamespace(settings_manager=settings)
    service = ProgramModeTransitionService(
        owner=owner,
        settings_manager=settings,
        selector_transition_service=selector_service,
    )

    result = service.transition(AppMode.UAV)

    assert result.ok is False
    assert result.status == "runtime_failed_rolled_back"
    assert result.error == "cv_selector_mode_mismatch"
    assert result.requested_mode == AppMode.UAV.value
    assert result.effective_mode == AppMode.GENERAL.value
    assert result.cv_result["ok"] is True
    assert result.selector_result["ok"] is True
    assert result.rollback_result["ok"] is True
    assert result.rollback_result["effective_mode"] == AppMode.GENERAL.value
    assert result.rollback_result["cv_result"]["ok"] is True
    assert result.rollback_result["cv_result"]["effective_mode"] == (
        AppMode.GENERAL.value
    )
    assert result.rollback_result["selector_result"]["ok"] is True
    assert result.rollback_result["selector_result"]["effective_mode"] == (
        SelectorMode.GENERAL.value
    )
    assert selector_service.requests == [SelectorMode.UAV, SelectorMode.GENERAL.value]
    assert settings.values[CV_APP_MODE_KEY] == AppMode.GENERAL.value
    assert settings.values[SELECTOR_APP_MODE_KEY] == SelectorMode.GENERAL.value
    assert settings.writes == [
        (CV_APP_MODE_KEY, AppMode.UAV.value),
        (CV_APP_MODE_KEY, AppMode.GENERAL.value),
    ]
    assert result.mode_runtime["cv_mode"] == AppMode.GENERAL.value
    assert result.mode_runtime["selector_mode"] == SelectorMode.GENERAL.value
    assert result.program_runtime["program_mode"] == AppMode.GENERAL.value
    assert result.program_runtime["ready"] is True
    assert any(
        "cv.mode_runtime.mode_mismatch context=ProgramModeTransitionService.result" in row.message
        for row in caplog.records
    )


def test_program_mode_transition_rolls_back_selector_when_runtime_snapshot_fails():
    settings = _Settings()
    owner = _owner(settings)
    service = _SnapshotFailingProgramModeTransitionService(
        owner=owner,
        settings_manager=settings,
    )

    result = service.transition(AppMode.UAV)

    assert result.ok is False
    assert result.status == "runtime_failed_rolled_back"
    assert result.error == "program_runtime_snapshot_failed"
    assert result.requested_mode == AppMode.UAV.value
    assert result.effective_mode == ""
    assert result.cv_result["ok"] is True
    assert result.selector_result["ok"] is True
    assert result.rollback_result["ok"] is True
    assert result.rollback_result["effective_mode"] == AppMode.GENERAL.value
    assert result.rollback_result["cv_effective_mode"] == AppMode.GENERAL.value
    assert result.rollback_result["selector_effective_mode"] == (
        SelectorMode.GENERAL.value
    )
    assert result.rollback_result["cv_result"]["ok"] is True
    assert result.rollback_result["selector_result"]["ok"] is True
    assert settings.values[CV_APP_MODE_KEY] == AppMode.GENERAL.value
    assert settings.values[SELECTOR_APP_MODE_KEY] == SelectorMode.GENERAL.value
    assert settings.writes == [
        (CV_APP_MODE_KEY, AppMode.UAV.value),
        (SELECTOR_APP_MODE_KEY, SelectorMode.UAV.value),
        (CV_APP_MODE_KEY, AppMode.GENERAL.value),
        (SELECTOR_APP_MODE_KEY, SelectorMode.GENERAL.value),
    ]
    assert result.mode_runtime == {}
    assert result.program_runtime == {}
    assert result.mode_runtime_warnings == ("program.runtime.snapshot_failed",)


def test_program_mode_transition_requires_selector_transition_service():
    settings = _Settings()
    service = ProgramModeTransitionService(
        owner=SimpleNamespace(settings_manager=settings),
        settings_manager=settings,
    )

    result = service.transition(AppMode.INDUSTRIAL)

    assert result.ok is False
    assert result.status == "failed"
    assert result.error == "selector_mode_transition_service_missing"
    assert result.mode_profile["mode"] == AppMode.INDUSTRIAL.value
    assert result.program_runtime["program_mode"] == AppMode.GENERAL.value
    assert result.program_runtime["ready"] is True
    assert settings.writes == []


def test_program_mode_transition_rejects_unknown_mode_without_writes():
    settings = _Settings()
    owner = _owner(settings)
    service = ProgramModeTransitionService(
        owner=owner,
        settings_manager=settings,
    )

    result = service.transition("unsupported")

    assert result.ok is False
    assert result.status == "rejected"
    assert result.error == "program_mode_invalid"
    assert result.requested_mode == "unsupported"
    assert result.effective_mode == AppMode.GENERAL.value
    assert result.mode_profile["mode"] == AppMode.GENERAL.value
    assert result.program_runtime["program_mode"] == AppMode.GENERAL.value
    assert result.program_runtime["ready"] is True
    assert settings.writes == []


def test_program_mode_publish_current_state_recomputes_external_aligned_mode():
    settings = _Settings()
    owner = _owner(settings)
    service = ProgramModeTransitionService(
        owner=owner,
        settings_manager=settings,
    )
    settings.values[CV_APP_MODE_KEY] = AppMode.INDUSTRIAL.value
    selector_result = owner.mode_transition_service.transition(SelectorMode.INDUSTRIAL)

    result = service.publish_current_state()

    assert selector_result.ok is True
    assert result.ok is True
    assert result.status == "ready"
    assert result.effective_mode == AppMode.INDUSTRIAL.value
    assert result.mode_profile["workflow_ready"] is False
    assert result.mode_profile["maturity"] == "foundation"
    assert result.mode_runtime["cv_mode"] == AppMode.INDUSTRIAL.value
    assert result.mode_runtime["selector_mode"] == SelectorMode.INDUSTRIAL.value
    assert result.program_runtime["program_mode"] == AppMode.INDUSTRIAL.value
    assert result.program_runtime["ready"] is False
    assert result.mode_runtime_warnings == ()
    assert service.last_result is result


def test_program_mode_publish_current_state_blocks_external_mismatch():
    settings = _Settings()
    owner = _owner(settings)
    service = ProgramModeTransitionService(
        owner=owner,
        settings_manager=settings,
    )
    settings.values[CV_APP_MODE_KEY] = AppMode.INDUSTRIAL.value

    result = service.publish_current_state()

    assert result.ok is False
    assert result.status == "blocked"
    assert result.error == "cv_selector_mode_mismatch"
    assert result.effective_mode == ""
    assert result.mode_profile == {}
    assert result.mode_runtime["cv_mode"] == AppMode.INDUSTRIAL.value
    assert result.mode_runtime["selector_mode"] == SelectorMode.GENERAL.value
    assert result.program_runtime["program_mode"] == ""
    assert result.program_runtime["ready"] is False
    assert {
        "source": "program_mode",
        "code": "program_mode_unresolved",
        "cv_mode": AppMode.INDUSTRIAL.value,
        "selector_mode": SelectorMode.GENERAL.value,
        "severity": "error",
    } in result.program_runtime["blocking_reasons"]
    assert result.mode_runtime_warnings == ("cv.selector_mode.mismatch",)
    assert service.last_result is result


def test_program_mode_publish_current_state_reports_snapshot_failure():
    settings = _Settings()
    owner = _owner(settings)
    service = _SnapshotFailingProgramModeTransitionService(
        owner=owner,
        settings_manager=settings,
    )

    result = service.publish_current_state()

    assert result.ok is False
    assert result.status == "blocked"
    assert result.error == "program_runtime_snapshot_failed"
    assert result.effective_mode == ""
    assert result.mode_profile == {}
    assert result.mode_runtime == {}
    assert result.program_runtime == {}
    assert result.mode_runtime_warnings == ("program.runtime.snapshot_failed",)
    assert service.last_result is result


def test_cv_workspace_refreshers_are_statically_discoverable_by_nuitka():
    source_path = (
        Path(__file__).parents[1]
        / "screen_selector"
        / "cv"
        / "panel"
        / "workspace_refresh.py"
    )
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    imported_modules = {
        node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
    }

    assert {
        "screen_selector.cv.panel.method_catalog",
        "screen_selector.cv.panel.video_workspace",
        "screen_selector.cv.panel.general_image_workspace",
        "mode_plugins.qt_host",
    } <= imported_modules
    assert not imported_modules.intersection({
        "screen_selector.cv.panel.industrial_workspace",
        "screen_selector.cv.panel.uav_workspace",
        "cnc_runtime.plugin", "mode_plugins.welding.plugin",
    })
    from mode_plugins.catalog import BUILTIN_MODULES
    assert {"cnc_runtime.plugin", "mode_plugins.welding.plugin"} <= set(BUILTIN_MODULES)
    assert not any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "import_module"
        for node in ast.walk(tree)
    )


def test_cv_workspace_refresh_updates_pipeline_mode_context_without_mutation():
    from screen_selector.cv.panel.workspace_refresh import (
        _refresh_pipeline_draft_context,
    )

    calls = []
    panel = SimpleNamespace(
        pipeline_editor=SimpleNamespace(
            refresh_program_mode_context=lambda: calls.append("refresh")
        )
    )

    _refresh_pipeline_draft_context(panel)

    assert calls == ["refresh"]
