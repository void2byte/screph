import copy
import threading

import pytest

from settings_core import SettingSpec, SettingsRegistry
from settings_core.stores import get_nested, set_nested
from settings_modules.agent_settings import (
    AgentSettingsService,
    AgentSettingError,
    value_revision,
)


class Manager:
    def __init__(self):
        self.settings = {
            "ui": {"scale": 100, "options": {str(i): i for i in range(80)}},
            "ui_extra": {"retries": 2},
        }
        self._save_lock = threading.RLock()
        self.reads = []
        self.writes = []
        self.saved = True

    def get_setting(self, key, default=None):
        self.reads.append(key)
        return copy.deepcopy(get_nested(self.settings, key, default))

    def get_all_settings(self):
        return copy.deepcopy(self.settings)

    def set_setting(self, key, value):
        set_nested(self.settings, key, copy.deepcopy(value))
        self.writes.append(key)
        return self.saved

    def save_settings(self, values):
        self.settings = copy.deepcopy(values)
        self.writes.append("batch")
        return self.saved


def service():
    manager = Manager()
    registry = SettingsRegistry()
    registry.register_many(
        [
            SettingSpec("ui.scale", value_type=int, default=100),
            SettingSpec("ui.options", value_type=dict, default={}),
            SettingSpec(
                "ui_extra.retries", value_type=int, default=0
            ),
            SettingSpec("auth.credential", value_type=str, default="", scope="secret"),
            SettingSpec("ui.layout", value_type=dict, default={}, scope="local_state"),
        ]
    )
    return manager, AgentSettingsService(manager, registry)


@pytest.mark.parametrize("key,value", [
    ("ai_agent.policy.denied_actions", []),
    (" ai_agent.policy.denied_actions ", []),
    ("ai_agent.policy", {}),
    ("ai_agent", {"policy": {"denied_actions": []}}),
    ("ai_agent.competencies.canvas.enabled", True),
    ("ai_agent.competencies", {"canvas": {"enabled": True}}),
    ("codex_agent.permission_mode", "full_access"),
    ("codex_agent", {}),
])
def test_agent_cannot_remove_user_access_restrictions_through_keys_or_parent_aliases(key, value):
    manager = Manager()
    manager.settings.update(ai_agent={"policy": {"denied_actions": ["canvas.delete_elements"]},
                                      "competencies": {"canvas": {"enabled": False}}},
                            codex_agent={"permission_mode": "confirm"})
    registry = SettingsRegistry()
    from ai_agent.settings_schema import iter_ai_agent_specs
    registry.register_many(iter_ai_agent_specs())
    for parent in ("ai_agent", "ai_agent.policy", "ai_agent.competencies", "codex_agent"):
        registry.register(SettingSpec(parent, value_type=dict, default={}))
    registry.register(SettingSpec("codex_agent.permission_mode", value_type=str, default="full_access"))
    owner = AgentSettingsService(manager, registry)
    if key == "ai_agent":
        # This ancestor also contains sensitive settings, so the earlier
        # secret guard rejects even reading the object or preparing a patch.
        with pytest.raises(AgentSettingError, match="secret_mutation_blocked"):
            owner.read(key)
        with pytest.raises(AgentSettingError, match="secret_mutation_blocked"):
            owner.prepare({key: value}, {key: "0" * 64})
        assert manager.writes == []
        return
    snapshot = owner.read(key)
    assert snapshot["editable"] is False
    assert snapshot["editability_reason"] == "permission_preference_requires_user_ui"
    revision = snapshot["revision"]
    for operation in (owner.prepare, owner.apply):
        with pytest.raises(AgentSettingError, match="permission_preference_requires_user_ui"):
            operation({key: value}, {key: revision})
    assert manager.writes == []
    assert manager.settings["ai_agent"]["policy"]["denied_actions"] == ["canvas.delete_elements"]


def test_catalog_paginates_all_user_settings_without_reading_secrets():
    manager, owner = service()
    first = owner.catalog(limit=2)
    second = owner.catalog(offset=first["next_offset"], limit=2)
    assert first["total"] == 3
    assert len(first["settings"]) + len(second["settings"]) == 3
    assert second["next_offset"] is None
    assert "auth.credential" not in manager.reads
    assert "ui.layout" not in manager.reads


def test_secret_and_local_state_never_call_getter():
    manager, owner = service()
    for key in ("auth.credential", "ui.layout"):
        with pytest.raises(AgentSettingError):
            owner.read(key)
    assert manager.reads == []


def test_stale_guard_hashes_entire_structured_value_beyond_projection_limit():
    manager, owner = service()
    observed = owner.read("ui.options")
    assert len(observed["value"]) == 80
    manager.settings["ui"]["options"]["79"] = 99
    with pytest.raises(AgentSettingError, match="revision_stale"):
        owner.apply({"ui.options": {}}, {"ui.options": observed["revision"]})
    assert manager.writes == []


def test_batch_replaces_dict_exactly_and_validates_all_before_writing():
    manager, owner = service()
    revisions = {key: owner.read(key)["revision"] for key in ("ui.scale", "ui.options")}
    with pytest.raises(AgentSettingError, match="value_invalid"):
        owner.apply({"ui.scale": [], "ui.options": {}}, revisions)
    assert manager.writes == []
    result = owner.apply({"ui.scale": 125, "ui.options": {}}, revisions)
    assert result["persisted"] is True
    assert manager.writes == ["batch"]
    assert manager.settings["ui"]["options"] == {}


@pytest.mark.parametrize(
    "value",
    [float("nan"), float("inf"), "x" * 131073],
    ids=["nan", "infinite", "oversize"],
)
def test_nonfinite_or_oversize_values_do_not_write(value):
    manager, owner = service()
    with pytest.raises(AgentSettingError):
        owner.apply(
            {"ui.scale": value}, {"ui.scale": owner.read("ui.scale")["revision"]}
        )
    assert manager.writes == []


def test_save_failure_is_explicit_and_does_not_claim_persisted():
    manager, owner = service()
    manager.saved = False
    result = owner.apply(
        {"ui.scale": 125}, {"ui.scale": owner.read("ui.scale")["revision"]}
    )
    assert result["persisted"] is False
    assert manager.settings["ui"]["scale"] == 125


def test_revision_uses_raw_value_before_coercion():
    manager, owner = service()
    manager.settings["ui"]["scale"] = "100"
    assert owner.read("ui.scale")["revision"] == value_revision("100")
    assert owner.read("ui.scale")["revision"] != value_revision(100)


def test_catalog_reports_oversize_key_without_hiding_remaining_keys():
    manager, owner = service()
    manager.settings["ui"]["options"] = {"large": "x" * 131073}
    catalog = owner.catalog()
    assert catalog["total"] == 3
    invalid = next(s for s in catalog["settings"] if s["key"] == "ui.options")
    assert invalid["available"] is False
    assert invalid["error_code"] == "agent.settings.value_too_large"
    assert (
        next(s for s in catalog["settings"] if s["key"] == "ui.scale")["value"] == 100
    )


def test_sensitive_registered_descendants_block_aggregate_without_getter():
    from voice_control.settings_schema import get_voice_provider
    from ai_agent.adapters.settings_dependencies import SettingsDependenciesAgentAdapter
    from ai_agent.contracts import ActionRequest, ActionSpec

    manager = Manager()
    registry = SettingsRegistry()
    registry.register_provider(get_voice_provider())
    manager._settings_registry = registry
    manager.settings["voice_recognition"] = {
        "openai": {"voice_api_key_override": "private-key-canary"}
    }
    owner = AgentSettingsService(manager, registry)
    for key in ("voice_recognition", "voice_recognition.openai"):
        assert registry.get(key) is not None
        with pytest.raises(AgentSettingError, match="secret_mutation_blocked"):
            owner.read(key)
        adapter = SettingsDependenciesAgentAdapter(settings_manager=manager)
        result = adapter.preview(
            ActionRequest(kind="settings.explain_key", input_payload={"key": key}),
            ActionSpec(
                kind="settings.explain_key",
                competence="settings_dependencies",
                title="Explain",
            ),
        )
        assert result.preview_payload["setting"]["default"] == "***"
        assert result.preview_payload["value"]["current"] == "***"
        assert "private-key-canary" not in repr(result)
    assert manager.reads == []
    catalog = owner.catalog(limit=100)
    assert "voice_recognition.openai" not in {s["key"] for s in catalog["settings"]}


def test_agent_settings_keep_ordinary_names_and_nested_fields_intact():
    manager, owner = service()
    key = "ui.api_key_label"
    owner.registry.register(SettingSpec(key, value_type=str, default="API key"))
    assert owner.read(key)["value"] == "API key"
    options = owner.read("ui.options")
    values = {"password_hint": "Enter a password", "fields": [{"token": "word"}]}
    owner.apply({"ui.options": values}, {"ui.options": options["revision"]})
    assert owner.read("ui.options")["value"] == values


def test_later_registered_sensitive_descendant_blocks_existing_owner_without_reading():
    manager, owner = service()
    assert owner.read("ui.options")["value"]
    manager.reads.clear()
    # A sibling with a shared textual prefix is not a dotted descendant.
    owner.registry.register(SettingSpec("ui.options_extra.secret", scope="secret"))
    assert owner.read("ui.options")["value"]
    manager.reads.clear()
    owner.registry.register(SettingSpec("ui.options.nested.private", scope="secret"))
    with pytest.raises(AgentSettingError, match="secret_mutation_blocked"):
        owner.read("ui.options")
    assert manager.reads == []


def test_aggregate_validates_descendants_and_rejects_overlapping_patch():
    manager, owner = service()
    owner.registry.register_many(
        [
            SettingSpec("ui.options.flag", value_type=bool, default=False),
            SettingSpec(
                "ui.options.limit",
                value_type=int,
                default=10,
                validator=lambda v: v >= 0,
            ),
        ]
    )
    revision = owner.read("ui.options")["revision"]
    with pytest.raises(AgentSettingError, match="value_invalid"):
        owner.apply({"ui.options": {"limit": -1}}, {"ui.options": revision})
    with pytest.raises(AgentSettingError, match="patch_overlapping_keys"):
        owner.apply(
            {"ui.options": {}, "ui.options.flag": True},
            {"ui.options": revision, "ui.options.flag": value_revision(False)},
        )
    assert manager.writes == []


def test_autotune_owner_rejects_incoherent_values_and_accepts_reviewed_joint_patch():
    from settings_modules.settings_registry import build_settings_registry

    manager = Manager()
    owner = AgentSettingsService(manager, build_settings_registry())
    mode_metadata = owner.read("cv.autotune.mode")
    assert "cv.autotune.llm.enabled" in mode_metadata["related_settings"]
    assert mode_metadata["constraints"][0]["requires_coherent_joint_patch"]
    token_metadata = owner.read("cv.autotune.llm.max_tokens")
    assert (
        "cv.autotune.llm.use_global_generation_params"
        in token_metadata["related_settings"]
    )

    def revisions(patch):
        return {key: owner.read(key)["revision"] for key in patch}

    patch = {"cv.autotune.llm.max_tokens": 1234}
    with pytest.raises(AgentSettingError, match="dependent_settings_required"):
        owner.apply(patch, revisions(patch))
    assert not manager.writes
    patch["cv.autotune.llm.use_global_generation_params"] = True
    receipt = owner.apply(patch, revisions(patch))
    assert receipt["after"] == patch
    assert manager.get_setting("cv.autotune.llm.max_tokens") == 1234
    disable = {"cv.autotune.llm.use_global_generation_params": False}
    with pytest.raises(AgentSettingError, match="dependent_settings_required"):
        owner.prepare(disable, revisions(disable))
    disable["cv.autotune.llm.max_tokens"] = None
    owner.apply(disable, revisions(disable))
    mode = {"cv.autotune.mode": "heuristic"}
    with pytest.raises(AgentSettingError, match="dependent_settings_required"):
        owner.prepare(mode, revisions(mode))
    mode["cv.autotune.llm.enabled"] = False
    owner.apply(mode, revisions(mode))
    assert manager.get_setting("cv.autotune.mode") == "heuristic"
    assert manager.get_setting("cv.autotune.llm.enabled") is False


def test_structured_profiles_and_runtime_policy_are_validated_without_loaded_gui():
    from settings_modules.settings_registry import build_settings_registry

    manager = Manager()
    owner = AgentSettingsService(manager, build_settings_registry())
    for key, value, code in (
        (
            "llm.profiles",
            {"broken": {"kind": "unknown", "model": "m"}},
            "profile_invalid",
        ),
        (
            "runtime_dependencies.components",
            {"unknown.component": {}},
            "runtime_policy_invalid",
        ),
    ):
        with pytest.raises(AgentSettingError, match=code):
            owner.prepare({key: value}, {key: owner.read(key)["revision"]})
    assert not manager.writes
    key = "runtime_dependencies.components"
    defaults = owner.read(key)["value"]
    owner.prepare({key: defaults}, {key: owner.read(key)["revision"]})
    profile = {
        "ordinary": {
            "kind": "direct",
            "model": "openai/model",
            "label": "ordinary",
            "enabled": True,
        }
    }
    key = "llm.profiles"
    owner.prepare({key: profile}, {key: owner.read(key)["revision"]})
    assert not manager.writes


def test_catalog_reports_finite_owner_controlled_preferences_and_token_file_path_is_ordinary():
    from settings_modules.settings_registry import build_settings_registry

    manager = Manager()
    owner = AgentSettingsService(manager, build_settings_registry())
    for key in (
        "voice_recognition.google.use_backend",
        "voice_recognition.yandex.use_backend",
        "voice_recognition.vosk.punctuation_enabled",
        "voice_recognition.vosk.punctuation_model_path",
        "voice_recognition.streaming.interim_results",
    ):
        value = owner.read(key)
        assert value["editable"] is False and value["editability_reason"]
        assert value["apply_boundary"] == "next_voice_session"
        with pytest.raises(AgentSettingError, match="owner_controlled_preference"):
            owner.prepare({key: value["value"]}, {key: value["revision"]})
    key = "training.execution.ray.auth_token_path"
    value = owner.read(key)
    assert value["editable"] is True
    owner.prepare({key: "C:/local/ray-token.txt"}, {key: value["revision"]})
    assert owner.read("llm.roles.agent.profile_id")["apply_boundary"] == "next_request"
    assert not manager.writes


def test_agent_can_inspect_launch_paths_and_endpoint_without_redirecting_them():
    from settings_modules.settings_registry import build_settings_registry

    manager = Manager()
    owner = AgentSettingsService(manager, build_settings_registry())
    settings = {
        "codex_agent.opencodex.base_url": "https://proxy.example/v1",
        "ros_integration.python_executable": "C:/ROS/python.exe",
        "ros_integration.screph_executable": "C:/apps/Screph.exe",
        "ros_integration.screph_arguments": ["--project", "C:/projects/example.json"],
        "ros_integration.project_path": "C:/projects/example.json",
        "ros_integration.node_input": owner.registry.get("ros_integration.node_input").default_value(),
    }
    for key, value in settings.items():
        set_nested(manager.settings, key, value)
        snapshot = owner.read(key)
        assert snapshot["value"] == value
        assert snapshot["editable"] is False
        with pytest.raises(AgentSettingError, match="owner_controlled_preference"):
            owner.prepare({key: value}, {key: snapshot["revision"]})
    assert not manager.writes


def test_capture_window_hint_requires_owner_even_without_loaded_gui():
    from settings_modules.settings_registry import build_settings_registry

    manager = Manager()
    owner = AgentSettingsService(manager, build_settings_registry())
    key = "capture.scope.window_hint"
    snapshot = owner.read(key)
    assert snapshot["editable"] is False
    assert snapshot["editability_reason"] == "window_choice_requires_capture_owner"
    with pytest.raises(AgentSettingError, match="owner_controlled_preference"):
        owner.prepare({key: snapshot["value"]}, {key: snapshot["revision"]})
    assert not manager.writes
