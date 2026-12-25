from types import SimpleNamespace

from screen_selector.cv.pipeline.settings_access import (
    COLLAPSED_STEPS_KEY,
    CVPipelineSettingsViewModel,
    load_pipeline_settings_for_panel,
    save_pipeline_collapsed_steps_for_panel,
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

    def set_setting(self, key, value):
        self.values[key] = value


def test_cv_pipeline_settings_access_loads_and_persists_typed_state():
    manager = _FakeSettingsManager(
        {
            COLLAPSED_STEPS_KEY: {" step-a ": 1, "step-b": 0, "": True},
        }
    )

    view_model = CVPipelineSettingsViewModel.load(manager)

    assert view_model.collapsed_steps == {"step-a": True, "step-b": False}

    updated = view_model.with_collapsed_steps(
        {"step-a": False, "step-c": True}
    )

    assert updated.persist(manager) is True
    assert manager.values[COLLAPSED_STEPS_KEY] == {
        "step-a": False,
        "step-c": True,
    }


def test_cv_pipeline_settings_access_reports_load_failure_before_default():
    reporter = get_settings_issue_reporter()
    reporter.clear()

    class _FailingSettingsManager:
        def get_setting(self, key, default=None, expected_type=None):
            raise RuntimeError(f"boom:{key}")

        def set_setting(self, key, value):
            raise AssertionError("not used")

    view_model = CVPipelineSettingsViewModel.load(
        _FailingSettingsManager(),
        context="test load failure",
    )

    assert view_model.collapsed_steps == {}
    issues = reporter.issues()
    assert {issue.key for issue in issues} >= {COLLAPSED_STEPS_KEY}
    assert all(issue.reason == "default_fallback" for issue in issues)


def test_cv_pipeline_settings_access_reports_missing_backend_before_defaults():
    reporter = get_settings_issue_reporter()
    reporter.clear()

    view_model = CVPipelineSettingsViewModel.load(
        None,
        context="unit missing cv pipeline backend",
    )

    issues = [
        issue
        for issue in reporter.issues()
        if issue.key == "cv_panel.pipeline.settings_backend_missing"
    ]
    assert len(issues) == 1
    assert issues[0].reason == "settings_backend_missing"
    assert issues[0].store == "CVPipelineSettings"


def test_cv_pipeline_panel_helpers_use_host_settings_manager():
    manager = _FakeSettingsManager({COLLAPSED_STEPS_KEY: {"step-a": 0}})
    panel = SimpleNamespace(mw=SimpleNamespace(settings_manager=manager))

    view_model = load_pipeline_settings_for_panel(panel)

    assert view_model.collapsed_steps == {"step-a": False}

    assert save_pipeline_collapsed_steps_for_panel(panel, {"step-a": True}) is True
    assert manager.values[COLLAPSED_STEPS_KEY] == {"step-a": True}
