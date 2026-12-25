from types import SimpleNamespace

from screen_selector.selector.application.mode_transition_service import (
    ModeTransitionService,
)
from screen_selector.selector.application.selector_mode import (
    SelectorCapability,
    SelectorMode,
    selector_mode_profile,
)
from screen_selector.selector.application.selector_mode_settings import (
    SELECTOR_APP_MODE_KEY,
)
from screen_selector.selector.application.mode_feature_profiles import (
    feature_profile_for_owner,
)
from screen_selector.settings_schema import iter_screen_selector_specs


class _Settings:
    def __init__(self, mode="general", *, reject_write=False):
        self.values = {SELECTOR_APP_MODE_KEY: mode}
        self.reject_write = reject_write
        self.writes = []

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        return expected_type(value) if expected_type else value

    def set_setting(self, key, value):
        self.writes.append((key, value))
        if self.reject_write:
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


def _owner(settings):
    tools = _RefreshProbe()
    info = _RefreshProbe()
    statuses = []
    owner = SimpleNamespace(
        canvas_controller=_Canvas(),
        tools_panel=tools,
        info_panel_controller=info,
        cv_panel_widget=_CvPanel(),
        update_status_bar=statuses.append,
    )
    return owner, tools, info, statuses


def test_deferred_transition_is_fail_closed_and_preserves_previous_mode():
    settings = _Settings("general")
    owner, tools, info, statuses = _owner(settings)
    service = ModeTransitionService(owner, settings)
    published = []
    service.transition_completed.connect(published.append)

    result = service.transition(SelectorMode.GROUND_ROBOTICS)

    assert result.ok is False
    assert result.status == "rejected"
    assert result.error == "selector_mode_deferred"
    assert result.previous_mode == "general"
    assert result.effective_mode == "general"
    assert service.current_mode is SelectorMode.GENERAL
    assert settings.writes == []
    assert owner.canvas_controller.cancel_calls == 0
    assert tools.calls == 0
    assert info.calls == 0
    assert published == [result]
    assert "активен=general" in statuses[-1]


def test_selector_transition_applies_capabilities_and_refreshes_consumers():
    settings = _Settings("general")
    owner, tools, info, statuses = _owner(settings)
    service = ModeTransitionService(owner, settings)

    result = service.transition(SelectorMode.INDUSTRIAL)

    assert result.ok is True
    assert result.status == "applied"
    assert result.previous_mode == "general"
    assert result.effective_mode == "industrial"
    assert settings.writes == [(SELECTOR_APP_MODE_KEY, "industrial")]
    assert owner.canvas_controller.cancel_calls == 0
    assert tools.calls == 1
    assert info.calls == 1
    assert owner.cv_panel_widget.enabled is True
    assert SelectorCapability.FEATURE_VIEW.value in result.capabilities
    assert SelectorCapability.FEATURE_APPLY.value in result.capabilities
    assert SelectorCapability.FEATURE_AUTHOR.value not in result.capabilities
    assert SelectorCapability.FEATURE_EDIT.value in result.capabilities
    assert result.profile["allowed_feature_kinds"] == ["region"]
    industrial_profile = selector_mode_profile(SelectorMode.INDUSTRIAL)
    assert industrial_profile.allows_feature_kind("region") is False
    assert industrial_profile.allows_applied_feature_kind("region") is True
    assert result.profile["surface"] == "industrial_cv_workspace"
    assert result.profile["maturity"] == "foundation"
    assert result.profile["workflow_ready"] is False
    assert result.profile["blocked_reason"] == "industrial_core_workflow_not_ready"
    assert "core task/preview/candidate workflow is incomplete" in (
        result.profile["safety_note"]
    )
    assert result.as_dict()["profile"]["workflow_ready"] is False
    assert result.mode_runtime["schema_version"] == "cv-mode-runtime.v1"
    assert result.mode_runtime["cv_mode"] == "general"
    assert result.mode_runtime["selector_mode"] == "industrial"
    assert result.mode_runtime["aligned"] is False
    assert result.mode_runtime["alignment"]["reason"] == "cv_selector_mode_mismatch"
    assert result.mode_runtime["ready"] is False
    assert {
        "source": "alignment",
        "code": "cv_selector_mode_mismatch",
        "cv_mode": "general",
        "selector_mode": "industrial",
        "severity": "error",
    } in result.mode_runtime["blocking_reasons"]
    assert {
        "source": "selector_mode",
        "code": "industrial_core_workflow_not_ready",
        "mode": "industrial",
        "surface": "industrial_cv_workspace",
        "maturity": "foundation",
        "severity": "error",
    } in result.mode_runtime["blocking_reasons"]
    assert result.mode_runtime_warnings == ("cv.selector_mode.mismatch",)
    assert result.as_dict()["mode_runtime"]["aligned"] is False
    assert result.as_dict()["mode_runtime_warnings"] == ["cv.selector_mode.mismatch"]
    assert (
        "Режим селектора: industrial (applied); runtime не готов: "
        "cv_selector_mode_mismatch"
    ) in statuses[-1]


def test_selector_transition_mode_runtime_uses_current_mode_not_last_result():
    settings = _Settings("general")
    settings.values["cv.app_mode"] = "industrial"
    owner, _tools, _info, statuses = _owner(settings)
    service = ModeTransitionService(owner, settings)
    owner.mode_transition_service = service

    result = service.transition(SelectorMode.INDUSTRIAL)

    assert result.ok is True
    assert result.mode_runtime["cv_mode"] == "industrial"
    assert result.mode_runtime["selector_mode"] == "industrial"
    assert result.mode_runtime["aligned"] is True
    assert result.mode_runtime["alignment"]["status"] == "aligned"
    assert result.mode_runtime["ready"] is False
    assert {
        "source": "cv_mode",
        "code": "industrial_core_workflow_not_ready",
        "mode": "industrial",
        "surface": "industrial_cv_workspace",
        "maturity": "foundation",
        "severity": "error",
    } in result.mode_runtime["blocking_reasons"]
    assert {
        "source": "selector_mode",
        "code": "industrial_core_workflow_not_ready",
        "mode": "industrial",
        "surface": "industrial_cv_workspace",
        "maturity": "foundation",
        "severity": "error",
    } in result.mode_runtime["blocking_reasons"]
    assert result.mode_runtime_warnings == ()
    assert (
        "Режим селектора: industrial (applied); runtime не готов: "
        "industrial_core_workflow_not_ready"
    ) in statuses[-1]


def test_selector_transition_rolls_back_when_setting_write_is_rejected():
    settings = _Settings("general", reject_write=True)
    owner, _tools, _info, _statuses = _owner(settings)
    service = ModeTransitionService(owner, settings)

    result = service.transition(SelectorMode.UAV)

    assert result.ok is False
    assert result.status == "failed"
    assert result.effective_mode == "general"
    assert service.current_mode is SelectorMode.GENERAL
    assert owner.canvas_controller.cancel_calls == 0


def test_uav_profile_allows_only_applied_region_features():
    profile = selector_mode_profile(SelectorMode.UAV)

    assert profile.allows(SelectorCapability.FEATURE_APPLY) is True
    assert profile.allows(SelectorCapability.FEATURE_EDIT) is True
    assert profile.allows(SelectorCapability.FEATURE_VIEW) is True
    assert profile.allows(SelectorCapability.FEATURE_AUTHOR) is False
    assert profile.allows_applied_feature_kind("region") is True
    assert profile.allows_feature_kind("region") is False
    assert profile.allows_applied_feature_kind("target") is False


def test_deferred_mode_loaded_from_settings_stays_fail_closed():
    settings = _Settings("ground_robotics")
    owner, _tools, _info, _statuses = _owner(settings)

    service = ModeTransitionService(owner, settings)

    assert service.current_mode is SelectorMode.GROUND_ROBOTICS
    assert service.last_result.status == "blocked"
    assert service.last_result.effective_mode == ""
    assert service.last_result.profile["maturity"] == "deferred"
    assert service.last_result.profile["workflow_ready"] is False
    assert service.last_result.profile["blocked_reason"] == (
        "ground_robotics_mode_deferred"
    )
    assert "selector_mode_deferred" in service.last_result.mode_runtime["errors"]
    assert service.last_result.mode_runtime["ready"] is False
    assert {
        "source": "mode_runtime",
        "code": "selector_mode_deferred",
        "severity": "error",
    } in service.last_result.mode_runtime["blocking_reasons"]
    assert "selector.app_mode.deferred" in service.last_result.mode_runtime_warnings
    assert (
        service.last_result.mode_runtime["selector_profile"]["workflow_ready"]
        is False
    )
    assert service.capability_enabled(SelectorCapability.FEATURE_VIEW) is False
    assert (
        selector_mode_profile(service.current_mode).capabilities
        == frozenset()
    )


def test_invalid_startup_mode_is_reported_without_general_fallback():
    settings = _Settings("unknown")
    owner, _tools, _info, statuses = _owner(settings)

    service = ModeTransitionService(owner, settings)
    result = service.publish_current_state()

    assert service.current_mode is SelectorMode.GROUND_ROBOTICS
    assert result.ok is False
    assert result.error == "selector_mode_startup_invalid"
    assert "ошибка=selector_mode_startup_invalid" in statuses[-1]


def test_selector_profile_is_independent_from_cv_app_mode():
    settings = _Settings(SelectorMode.GENERAL.value)
    settings.values["cv.app_mode"] = "ground_robotics"
    owner = SimpleNamespace(settings_manager=settings)

    profile = feature_profile_for_owner(owner, context="test.cv_independence")

    assert profile.mode is SelectorMode.GENERAL
    assert profile.allows(SelectorCapability.FEATURE_AUTHOR) is True
    assert profile.allows(SelectorCapability.SELECTION_AREA_AUTO_OWNER) is True


def test_selector_mode_setting_declares_deferred_value_without_activating_it():
    specs = {spec.key: spec for spec in iter_screen_selector_specs()}

    assert specs[SELECTOR_APP_MODE_KEY].default == SelectorMode.GENERAL.value
    choices = specs[SELECTOR_APP_MODE_KEY].choices
    assert SelectorMode.GROUND_ROBOTICS.value in choices
