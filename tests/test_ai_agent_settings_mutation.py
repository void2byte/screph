from ai_agent.adapters.settings_dependencies import (
    SETTINGS_RESET_VALUE_TO_DEFAULT_ACTION,
    SETTINGS_SET_NON_SECRET_VALUE_ACTION,
    SettingsDependenciesAgentAdapter,
)
from ai_agent.contracts import ActionRequest, ActionSpec, ActionStatus
from dataclasses import replace
from ai_agent import AIAgentRuntime, AgentContextSnapshot
from settings_core import SettingSpec, SettingsRegistry


class _SettingsManager:
    def __init__(self, specs, values):
        self._settings_registry = SettingsRegistry()
        self._settings_registry.register_many(specs)
        self.values = {"ai_agent.enabled": True, **values}
        self.writes = []

    def get_setting(self, key, default=None, **_kwargs):
        return self.values.get(key, default)

    def set_setting(self, key, value):
        self.writes.append((key, value))
        self.values[key] = value
        return True


def _request(manager, **kwargs):
    from settings_modules.agent_settings import value_revision
    payload = dict(kwargs.get("input_payload", {}))
    if "key" in payload:
        setting = manager._settings_registry.get(payload["key"])
        if setting is not None:
            payload.setdefault("expected_revision", value_revision(manager.values.get(setting.key, setting.default_value())))
    return ActionRequest(**{**kwargs, "input_payload": payload})


def _spec(kind):
    return ActionSpec(
        kind=kind,
        competence="settings_dependencies",
        title=kind,
        adapter_key="settings_dependencies",
        permission_required=True,
    )


def test_set_non_secret_previews_coerced_value_without_writing():
    manager = _SettingsManager(
        [SettingSpec("ui.scale", value_type=int, default=100, owner="gui")],
        {"ui.scale": 100},
    )
    adapter = SettingsDependenciesAgentAdapter(settings_manager=manager)

    result = adapter.preview(
        _request(manager, kind=SETTINGS_SET_NON_SECRET_VALUE_ACTION, input_payload={"key": "ui.scale", "value": "125"}),
        _spec(SETTINGS_SET_NON_SECRET_VALUE_ACTION),
    )

    assert result.status is ActionStatus.PREVIEW
    assert result.requires_confirmation is True
    assert result.preview_payload["before"] == 100
    assert result.preview_payload["after"] == 125
    assert manager.writes == []


def test_set_non_secret_requires_confirmation_then_applies():
    manager = _SettingsManager(
        [SettingSpec("ui.compact", value_type=bool, default=False)],
        {"ui.compact": False},
    )
    adapter = SettingsDependenciesAgentAdapter(settings_manager=manager)
    request = _request(manager,
        kind=SETTINGS_SET_NON_SECRET_VALUE_ACTION,
        input_payload={"key": "ui.compact", "value": True},
    )

    blocked = adapter.apply(request, _spec(SETTINGS_SET_NON_SECRET_VALUE_ACTION))
    preview = adapter.preview(request, _spec(request.kind))
    applied = adapter.apply(
        replace(request, confirmed=True, preview_token=preview.preview_token),
        _spec(SETTINGS_SET_NON_SECRET_VALUE_ACTION),
    )

    assert blocked.error_code == "agent.settings.confirmation_required"
    assert manager.writes == [("ui.compact", True)]
    assert applied.status is ActionStatus.APPLIED
    assert applied.output_payload["current"]["current"] is True


def test_reset_writes_declared_default_after_confirmation():
    manager = _SettingsManager(
        [SettingSpec("ui.scale", value_type=int, default=100)],
        {"ui.scale": 150},
    )
    adapter = SettingsDependenciesAgentAdapter(settings_manager=manager)

    request = _request(manager, kind=SETTINGS_RESET_VALUE_TO_DEFAULT_ACTION, input_payload={"key": "ui.scale"})
    preview = adapter.preview(request, _spec(request.kind))
    result = adapter.apply(
        replace(request, confirmed=True, preview_token=preview.preview_token),
        _spec(SETTINGS_RESET_VALUE_TO_DEFAULT_ACTION),
    )

    assert result.status is ActionStatus.APPLIED
    assert result.output_payload["before"] == 150
    assert result.output_payload["after"] == 100
    assert manager.writes == [("ui.scale", 100)]


def test_secret_detection_blocks_redacted_scope_and_key_markers():
    specs = [
        SettingSpec("provider.api_key", default="", redact=True),
        SettingSpec("auth.credential", default="", scope="secret"),
        SettingSpec("voice.backend.user_token", default=""),
    ]
    manager = _SettingsManager(specs, {})
    adapter = SettingsDependenciesAgentAdapter(settings_manager=manager)

    for setting in specs:
        result = adapter.preview(
            _request(manager, kind=SETTINGS_SET_NON_SECRET_VALUE_ACTION, input_payload={"key": setting.key, "value": "new"}),
            _spec(SETTINGS_SET_NON_SECRET_VALUE_ACTION),
        )
        assert result.error_code == "agent.settings.secret_mutation_blocked"
    assert manager.writes == []


def test_invalid_value_and_missing_default_fail_explicitly():
    manager = _SettingsManager(
        [
            SettingSpec("ui.mode", value_type=str, choices=("simple", "full"), default="simple"),
            SettingSpec("ui.transient", value_type=int),
        ],
        {"ui.mode": "simple", "ui.transient": 4},
    )
    adapter = SettingsDependenciesAgentAdapter(settings_manager=manager)

    invalid = adapter.preview(
        _request(manager, kind=SETTINGS_SET_NON_SECRET_VALUE_ACTION, input_payload={"key": "ui.mode", "value": "unknown"}),
        _spec(SETTINGS_SET_NON_SECRET_VALUE_ACTION),
    )
    no_default = adapter.preview(
        _request(manager, kind=SETTINGS_RESET_VALUE_TO_DEFAULT_ACTION, input_payload={"key": "ui.transient"}),
        _spec(SETTINGS_RESET_VALUE_TO_DEFAULT_ACTION),
    )

    assert invalid.error_code == "agent.settings.value_invalid"
    assert no_default.error_code == "agent.settings.default_unavailable"
    assert manager.writes == []


def test_runtime_routes_explicit_setting_assignment():
    manager = _SettingsManager(
        [SettingSpec("ui.scale", value_type=int, default=100)],
        {"ui.scale": 100},
    )
    runtime = AIAgentRuntime(settings_manager=manager)
    context = AgentContextSnapshot(
        source="settings",
        competence="settings_dependencies",
    )

    response = runtime.accept_user_task(
        "установи ui.scale=125",
        source="settings",
        context=context,
    )

    assert response.proposed_actions[0].kind == SETTINGS_SET_NON_SECRET_VALUE_ACTION
    assert response.proposed_actions[0].input_payload["key"] == "ui.scale"
    assert response.proposed_actions[0].input_payload["value"] == 125
    from settings_modules.agent_settings import value_revision
    assert response.proposed_actions[0].input_payload["expected_revision"] == value_revision(100)


def test_settings_preview_is_exact_and_one_use():
    manager = _SettingsManager([SettingSpec("ui.scale", value_type=int, default=100)], {"ui.scale": 100})
    adapter = SettingsDependenciesAgentAdapter(settings_manager=manager)
    request = _request(manager, kind=SETTINGS_SET_NON_SECRET_VALUE_ACTION,
        input_payload={"key": "ui.scale", "value": 125}, request_id="turn:1")
    spec = _spec(request.kind)
    preview = adapter.preview(request, spec)
    assert preview.preview_token
    tampered = replace(request, confirmed=True, preview_token=preview.preview_token,
        input_payload={**request.input_payload, "value": 150})
    assert adapter.apply(tampered, spec).error_code == "agent.settings.preview_stale"
    assert manager.writes == []
    preview = adapter.preview(request, spec)
    approved = replace(request, confirmed=True, preview_token=preview.preview_token)
    assert adapter.apply(approved, spec).status is ActionStatus.APPLIED
    # Even if revisions are reset to the previous value, a consumed token cannot be replayed.
    manager.values["ui.scale"] = 100
    assert adapter.apply(approved, spec).error_code == "agent.settings.preview_stale"
    assert manager.writes == [("ui.scale", 125)]


def test_changed_owner_value_after_preview_cannot_apply():
    manager = _SettingsManager([SettingSpec("ui.scale", value_type=int, default=100)], {"ui.scale": 100})
    adapter = SettingsDependenciesAgentAdapter(settings_manager=manager)
    request = _request(manager, kind=SETTINGS_SET_NON_SECRET_VALUE_ACTION,
        input_payload={"key": "ui.scale", "value": 125})
    preview = adapter.preview(request, _spec(request.kind))
    manager.values["ui.scale"] = 110
    result = adapter.apply(replace(request, confirmed=True, preview_token=preview.preview_token), _spec(request.kind))
    assert result.error_code == "agent.settings.revision_stale"
    assert manager.writes == []
