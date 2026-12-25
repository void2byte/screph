from types import SimpleNamespace

from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.settings_access import CV_APP_MODE_KEY
from screen_selector.program_mode import ProgramMode
from screen_selector.program_mode_runtime import (
    build_program_mode_runtime_snapshot,
    program_mode_runtime_primary_blocking_code,
    program_mode_runtime_ready,
)
from screen_selector.selector.application.selector_mode import SelectorMode
from screen_selector.selector.application.selector_mode_settings import (
    SELECTOR_APP_MODE_KEY,
)


class _Settings:
    def __init__(self, values):
        self.values = dict(values)

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        return expected_type(value) if expected_type and value is not None else value


def _owner(cv_mode: AppMode | str, selector_mode: SelectorMode | str):
    return SimpleNamespace(
        settings_manager=_Settings(
            {
                CV_APP_MODE_KEY: getattr(cv_mode, "value", cv_mode),
                SELECTOR_APP_MODE_KEY: getattr(selector_mode, "value", selector_mode),
            }
        )
    )


def test_program_mode_runtime_general_is_ready_when_modes_are_aligned():
    warnings: list[str] = []

    snapshot = build_program_mode_runtime_snapshot(
        _owner(AppMode.GENERAL, SelectorMode.GENERAL),
        warnings=warnings,
        context="unit program general",
    )

    assert snapshot["schema_version"] == "program-mode-runtime.v1"
    assert snapshot["program_mode"] == ProgramMode.GENERAL.value
    assert snapshot["cv_mode"] == AppMode.GENERAL.value
    assert snapshot["selector_mode"] == SelectorMode.GENERAL.value
    assert snapshot["aligned"] is True
    assert snapshot["mode_runtime_ready"] is True
    assert snapshot["ready"] is True
    assert snapshot["program_mode_profile"]["workflow_ready"] is True
    assert snapshot["blocking_reasons"] == []
    assert snapshot["errors"] == []
    assert warnings == []
    assert program_mode_runtime_ready(snapshot) is True
    assert program_mode_runtime_primary_blocking_code(snapshot) == ""


def test_program_mode_runtime_industrial_aligned_but_not_workflow_ready():
    snapshot = build_program_mode_runtime_snapshot(
        _owner(AppMode.INDUSTRIAL, SelectorMode.INDUSTRIAL),
        context="unit program industrial",
    )

    assert snapshot["program_mode"] == ProgramMode.INDUSTRIAL.value
    assert snapshot["aligned"] is True
    assert snapshot["mode_runtime_ready"] is False
    assert snapshot["ready"] is False
    assert snapshot["program_mode_profile"]["maturity"] == "foundation"
    assert snapshot["program_mode_profile"]["workflow_ready"] is False
    assert {
        "source": "cv_mode",
        "code": "industrial_core_workflow_not_ready",
        "mode": AppMode.INDUSTRIAL.value,
        "surface": "industrial_cv_workspace",
        "maturity": "foundation",
        "severity": "error",
    } in snapshot["blocking_reasons"]
    assert {
        "source": "selector_mode",
        "code": "industrial_core_workflow_not_ready",
        "mode": SelectorMode.INDUSTRIAL.value,
        "surface": "industrial_cv_workspace",
        "maturity": "foundation",
        "severity": "error",
    } in snapshot["blocking_reasons"]
    assert (
        program_mode_runtime_primary_blocking_code(snapshot)
        == "industrial_core_workflow_not_ready"
    )


def test_program_mode_runtime_mismatch_has_no_effective_program_mode():
    warnings: list[str] = []

    snapshot = build_program_mode_runtime_snapshot(
        _owner(AppMode.INDUSTRIAL, SelectorMode.GENERAL),
        warnings=warnings,
        context="unit program mismatch",
    )

    assert snapshot["program_mode"] == ""
    assert snapshot["program_mode_profile"] == {}
    assert snapshot["aligned"] is False
    assert snapshot["ready"] is False
    assert {
        "source": "alignment",
        "code": "cv_selector_mode_mismatch",
        "cv_mode": AppMode.INDUSTRIAL.value,
        "selector_mode": SelectorMode.GENERAL.value,
        "severity": "error",
    } in snapshot["blocking_reasons"]
    assert {
        "source": "program_mode",
        "code": "program_mode_unresolved",
        "cv_mode": AppMode.INDUSTRIAL.value,
        "selector_mode": SelectorMode.GENERAL.value,
        "severity": "error",
    } in snapshot["blocking_reasons"]
    assert (
        program_mode_runtime_primary_blocking_code(snapshot)
        == "cv_selector_mode_mismatch"
    )
    assert warnings == ["cv.selector_mode.mismatch"]


def test_program_mode_runtime_deferred_settings_have_no_effective_mode():
    warnings: list[str] = []

    snapshot = build_program_mode_runtime_snapshot(
        _owner(AppMode.GROUND_ROBOTICS, SelectorMode.GROUND_ROBOTICS),
        warnings=warnings,
        context="unit deferred startup",
    )

    assert snapshot["program_mode"] == ""
    assert snapshot["cv_mode"] == ""
    assert snapshot["selector_mode"] == ""
    assert snapshot["aligned"] is False
    assert snapshot["ready"] is False
    assert "cv_app_mode_not_selectable" in snapshot["errors"]
    assert "selector_mode_deferred" in snapshot["errors"]
