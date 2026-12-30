from pathlib import Path
from types import SimpleNamespace

from screen_selector.cv.settings_access import (
    CV_APP_MODE_KEY,
    CV_SAVE_OCR_IMAGES_KEY,
    CV_SAVE_RESULTS_DATA_KEY,
    CVSaveSettings,
    cv_app_mode_for_settings_manager,
    cv_app_mode_for_panel,
    cv_save_settings_for_panel,
)
from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.app_mode_transition_service import (
    CVAppModeTransitionService,
    transition_cv_app_mode,
)
from screen_selector.cv.app_mode_profile import cv_app_mode_profile
from screen_selector.cv.mode_runtime import (
    build_mode_runtime_snapshot,
    mode_runtime_blocking_reasons,
    mode_runtime_primary_blocking_code,
    mode_runtime_ready,
)
from settings_core.issues import get_settings_issue_reporter


class _FakeSettingsManager:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value


class _BrokenSettingsManager:
    def get_setting(self, *_args, **_kwargs):
        raise RuntimeError("settings read failed")


class _RawSettingsManager:
    def __init__(self, values=None):
        self.values = dict(values or {})
        self.writes = []

    def get_setting(self, key, default=None, expected_type=None):
        return self.values.get(key, default)

    def set_setting(self, key, value):
        self.writes.append((key, value))
        self.values[key] = value
        return True


class _RejectingSettingsManager(_RawSettingsManager):
    def set_setting(self, key, value):
        self.writes.append((key, value))
        return False


def test_cv_save_settings_loads_typed_flags():
    settings = CVSaveSettings.load(
        _FakeSettingsManager(
            {
                CV_SAVE_RESULTS_DATA_KEY: 0,
                CV_SAVE_OCR_IMAGES_KEY: 1,
            }
        )
    )

    assert settings.save_results_data is False
    assert settings.save_ocr_images is True


def test_cv_save_settings_for_panel_reports_fallback_issue_before_default():
    reporter = get_settings_issue_reporter()
    reporter.clear()
    panel = SimpleNamespace(
        mw=SimpleNamespace(settings_manager=_BrokenSettingsManager())
    )

    settings = cv_save_settings_for_panel(panel)

    assert settings.save_results_data is True
    assert settings.save_ocr_images is False
    issue_keys = {issue.key for issue in reporter.issues()}
    assert CV_SAVE_RESULTS_DATA_KEY in issue_keys
    assert CV_SAVE_OCR_IMAGES_KEY in issue_keys


def test_cv_save_settings_reports_invalid_bool_before_default():
    reporter = get_settings_issue_reporter()
    reporter.clear()

    settings = CVSaveSettings.load(
        _RawSettingsManager({CV_SAVE_RESULTS_DATA_KEY: object()}),
        context="unit invalid cv save bool",
    )

    assert settings.save_results_data is True
    issues = [
        issue
        for issue in reporter.issues()
        if issue.key == CV_SAVE_RESULTS_DATA_KEY
    ]
    assert len(issues) == 1
    assert issues[0].reason == "default_fallback"
    assert issues[0].store == "CVRuntimeSettings"


def test_cv_app_mode_rejects_disabled_ground_robotics_selection():
    reporter = get_settings_issue_reporter()
    reporter.clear()
    panel = SimpleNamespace(
        mw=SimpleNamespace(
            settings_manager=_RawSettingsManager({CV_APP_MODE_KEY: "ground_robotics"})
        )
    )

    mode = cv_app_mode_for_panel(panel, context="unit disabled app mode")

    assert mode is None
    issues = [
        issue
        for issue in reporter.issues()
        if issue.key == CV_APP_MODE_KEY and issue.reason == "mode_deferred"
    ]
    assert len(issues) == 1
    assert issues[0].fallback_value is None
    assert "будет реализован позже" in issues[0].message


def test_cv_app_mode_read_error_does_not_select_an_untyped_mode():
    reads = []

    def read(key, default=None, expected_type=None):
        reads.append((key, expected_type))
        if expected_type is not None:
            raise TypeError("cannot decode mode")
        return "general"

    reporter = get_settings_issue_reporter()
    reporter.clear()
    try:
        manager = SimpleNamespace(get_setting=read)
        assert cv_app_mode_for_settings_manager(manager, context="failed decode") is None
        assert reads == [(CV_APP_MODE_KEY, str)]
        issue, = reporter.issues()
        assert (issue.key, issue.reason) == (CV_APP_MODE_KEY, "mode_read_failed")
        assert "cannot decode mode" in issue.details
    finally:
        reporter.clear()


def test_cv_app_mode_loads_from_injected_settings_manager():
    mode = cv_app_mode_for_settings_manager(
        _RawSettingsManager({CV_APP_MODE_KEY: AppMode.GUI_AUTOMATION.value}),
        context="unit direct settings manager",
    )

    assert mode is AppMode.GUI_AUTOMATION


def test_cv_app_mode_profile_marks_industrial_foundation_not_ready():
    profile = cv_app_mode_profile(AppMode.INDUSTRIAL)

    assert profile.mode is AppMode.INDUSTRIAL
    assert profile.surface == "industrial_cv_workspace"
    assert profile.maturity == "foundation"
    assert profile.workflow_ready is False
    assert profile.blocked_reason == "industrial_core_workflow_not_ready"


def test_mode_runtime_snapshot_reports_cv_selector_mismatch_without_syncing():
    warnings: list[str] = []
    owner = SimpleNamespace(
        settings_manager=_RawSettingsManager(
            {
                CV_APP_MODE_KEY: AppMode.INDUSTRIAL.value,
                "selector.app_mode": AppMode.GENERAL.value,
            }
        )
    )

    snapshot = build_mode_runtime_snapshot(
        owner,
        warnings=warnings,
        context="unit mode mismatch",
    )

    assert snapshot["schema_version"] == "cv-mode-runtime.v1"
    assert snapshot["cv_mode"] == AppMode.INDUSTRIAL.value
    assert snapshot["selector_mode"] == AppMode.GENERAL.value
    assert snapshot["aligned"] is False
    assert snapshot["alignment"]["status"] == "mismatch"
    assert snapshot["alignment"]["reason"] == "cv_selector_mode_mismatch"
    assert snapshot["ready"] is False
    assert snapshot["blocking_reasons"] == [
        {
            "source": "alignment",
            "code": "cv_selector_mode_mismatch",
            "cv_mode": AppMode.INDUSTRIAL.value,
            "selector_mode": AppMode.GENERAL.value,
            "severity": "error",
        },
        {
            "source": "cv_mode",
            "code": "industrial_core_workflow_not_ready",
            "mode": AppMode.INDUSTRIAL.value,
            "surface": "industrial_cv_workspace",
            "maturity": "foundation",
            "severity": "error",
        },
    ]
    assert snapshot["cv_mode_profile"]["workflow_ready"] is False
    assert snapshot["selector_profile"]["workflow_ready"] is True
    assert snapshot["errors"] == []
    assert warnings == ["cv.selector_mode.mismatch"]
    assert mode_runtime_ready(snapshot) is False
    assert (
        mode_runtime_primary_blocking_code(snapshot)
        == "cv_selector_mode_mismatch"
    )
    assert len(mode_runtime_blocking_reasons(snapshot)) == 2


def test_cv_app_mode_transition_applies_without_selector_syncing():
    settings = _RawSettingsManager(
        {
            CV_APP_MODE_KEY: AppMode.GENERAL.value,
            "selector.app_mode": AppMode.GENERAL.value,
        }
    )
    service = CVAppModeTransitionService(settings)

    result = service.transition(AppMode.INDUSTRIAL)

    assert result.ok is True
    assert result.status == "applied"
    assert result.previous_mode == AppMode.GENERAL.value
    assert result.requested_mode == AppMode.INDUSTRIAL.value
    assert result.effective_mode == AppMode.INDUSTRIAL.value
    assert settings.writes == [(CV_APP_MODE_KEY, AppMode.INDUSTRIAL.value)]
    assert result.profile["maturity"] == "foundation"
    assert result.profile["workflow_ready"] is False
    assert result.profile["blocked_reason"] == "industrial_core_workflow_not_ready"
    assert result.mode_runtime["schema_version"] == "cv-mode-runtime.v1"
    assert result.mode_runtime["cv_mode"] == AppMode.INDUSTRIAL.value
    assert result.mode_runtime["selector_mode"] == AppMode.GENERAL.value
    assert result.mode_runtime["aligned"] is False
    assert result.mode_runtime["ready"] is False
    assert mode_runtime_primary_blocking_code(result.mode_runtime) == (
        "cv_selector_mode_mismatch"
    )
    assert {
        "source": "alignment",
        "code": "cv_selector_mode_mismatch",
        "cv_mode": AppMode.INDUSTRIAL.value,
        "selector_mode": AppMode.GENERAL.value,
        "severity": "error",
    } in result.mode_runtime["blocking_reasons"]
    assert {
        "source": "cv_mode",
        "code": "industrial_core_workflow_not_ready",
        "mode": AppMode.INDUSTRIAL.value,
        "surface": "industrial_cv_workspace",
        "maturity": "foundation",
        "severity": "error",
    } in result.mode_runtime["blocking_reasons"]
    assert result.mode_runtime_warnings == ("cv.selector_mode.mismatch",)
    assert result.as_dict()["mode_runtime"]["ready"] is False
    assert result.as_dict()["mode_runtime_warnings"] == [
        "cv.selector_mode.mismatch"
    ]


def test_cv_app_mode_transition_aligned_industrial_remains_not_workflow_ready():
    settings = _RawSettingsManager(
        {
            CV_APP_MODE_KEY: AppMode.GENERAL.value,
            "selector.app_mode": AppMode.INDUSTRIAL.value,
        }
    )

    result = transition_cv_app_mode(settings, AppMode.INDUSTRIAL)

    assert result.ok is True
    assert result.mode_runtime["cv_mode"] == AppMode.INDUSTRIAL.value
    assert result.mode_runtime["selector_mode"] == AppMode.INDUSTRIAL.value
    assert result.mode_runtime["aligned"] is True
    assert result.mode_runtime["alignment"]["status"] == "aligned"
    assert result.mode_runtime["ready"] is False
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
        "mode": AppMode.INDUSTRIAL.value,
        "surface": "industrial_cv_workspace",
        "maturity": "foundation",
        "severity": "error",
    } in result.mode_runtime["blocking_reasons"]
    assert result.mode_runtime_warnings == ()


def test_cv_app_mode_transition_rejects_deferred_mode_without_write():
    settings = _RawSettingsManager(
        {
            CV_APP_MODE_KEY: AppMode.GENERAL.value,
            "selector.app_mode": AppMode.GENERAL.value,
        }
    )
    service = CVAppModeTransitionService(settings)

    result = service.transition(AppMode.GROUND_ROBOTICS)

    assert result.ok is False
    assert result.status == "rejected"
    assert result.error == "cv_app_mode_deferred"
    assert result.previous_mode == AppMode.GENERAL.value
    assert result.effective_mode == AppMode.GENERAL.value
    assert settings.writes == []


def test_cv_app_mode_transition_reports_rejected_settings_write():
    settings = _RejectingSettingsManager(
        {
            CV_APP_MODE_KEY: AppMode.GENERAL.value,
            "selector.app_mode": AppMode.GENERAL.value,
        }
    )
    service = CVAppModeTransitionService(settings)

    result = service.transition(AppMode.UAV)

    assert result.ok is False
    assert result.status == "failed"
    assert result.error == "cv_app_mode_persist_failed"
    assert result.effective_mode == AppMode.GENERAL.value
    assert settings.writes == [(CV_APP_MODE_KEY, AppMode.UAV.value)]


def test_cv_app_mode_transition_reports_deferred_startup_mode():
    settings = _RawSettingsManager(
        {
            CV_APP_MODE_KEY: AppMode.GROUND_ROBOTICS.value,
            "selector.app_mode": AppMode.GENERAL.value,
        }
    )

    service = CVAppModeTransitionService(settings)

    assert service.last_result.ok is False
    assert service.last_result.status == "blocked"
    assert service.last_result.error == "cv_app_mode_deferred"
    assert service.last_result.effective_mode == ""
    assert service.last_result.mode_runtime["requested_cv_mode"] == (
        AppMode.GROUND_ROBOTICS.value
    )
    assert "cv_app_mode_not_selectable" in service.last_result.mode_runtime["errors"]
    assert "cv.app_mode.not_selectable" in service.last_result.mode_runtime_warnings


def test_cv_app_mode_transition_allows_explicit_general_reset_from_blocked_startup():
    settings = _RawSettingsManager(
        {
            CV_APP_MODE_KEY: AppMode.GROUND_ROBOTICS.value,
            "selector.app_mode": AppMode.GENERAL.value,
        }
    )
    service = CVAppModeTransitionService(settings)

    result = service.transition(AppMode.GENERAL)

    assert result.ok is True
    assert result.status == "applied"
    assert result.effective_mode == AppMode.GENERAL.value
    assert settings.values[CV_APP_MODE_KEY] == AppMode.GENERAL.value


def test_cv_apply_and_save_runtime_use_settings_access_boundary():
    apply_source = Path("screen_selector/cv/panel/apply_handler.py").read_text(
        encoding="utf-8"
    )
    saver_source = Path("screen_selector/cv/results/cv_saver.py").read_text(
        encoding="utf-8"
    )

    assert "get_setting(" not in apply_source
    for key in (
        "cv_save_ocr_images",
        "cv_save_results_data",
        CV_SAVE_OCR_IMAGES_KEY,
        CV_SAVE_RESULTS_DATA_KEY,
    ):
        assert key not in apply_source
        assert key not in saver_source


def test_selector_features_do_not_enter_cv_panel_or_method_flow_contracts():
    forbidden_tokens = (
        "screen_selector.selector.domain.features",
        "ImagePrimitiveFeature",
        "FeatureKind",
        "image_features",
        "feature_matches",
    )
    checked_files = [
        path
        for root in (
            Path("screen_selector/cv/panel"),
            Path("screen_selector/cv/pipeline"),
        )
        for path in root.rglob("*.py")
    ]

    assert checked_files
    offenders = []
    for path in checked_files:
        source = path.read_text(encoding="utf-8")
        for token in forbidden_tokens:
            if token in source:
                offenders.append(f"{path}:{token}")

    assert offenders == []
