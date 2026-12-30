from pathlib import Path

from gui.ide_interaction_view_model import IdeInteractionSettingsViewModel
from ide_interaction.settings_access import IdeInteractionSettingsPayload, save_ide_changes
from settings_core.issues import get_settings_issue_reporter


class _FakeSettingsManager:
    def __init__(self, values):
        self.values = dict(values)
        self.calls = []

    def get_setting(self, key, default=None, expected_type=None):
        self.calls.append((key, default, expected_type))
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value

    def set_setting(self, key, value):
        self.calls.append((key, value))
        self.values[key] = value
        return True


class _BrokenSettingsManager:
    def get_setting(self, *_args, **_kwargs):
        raise RuntimeError("settings read failed")

    def set_setting(self, *_args, **_kwargs):
        raise RuntimeError("settings save failed")


def test_ide_interaction_view_model_loads_typed_values_and_exports_payload():
    manager = _FakeSettingsManager(
        {
            "ide.selected_ide": "codex_vscode",
            "ide.send_to_ide_enabled": True,
            "code.mode": "codex_vscode",
            "pearai.executable_path": "C:/PearAI/PearAI.exe",
            "pearai.workspace": "D:/Work/Pear",
            "pearai.extra_args": "--trace",
            "codex_vscode.executable_path": "C:/VSCode/Code.exe",
            "codex_vscode.workspace": "D:/Work/Codex",
            "codex_vscode.extra_args": "--reuse-window",
            "codex_vscode.readiness_strategy": "fixed_delay",
            "codex_vscode.readiness_fixed_delay_ms": 9000,
            "codegen.project_dir": "D:/Codegen/Projects",
            "codegen.output_dir": "D:/Codegen/Out",
        }
    )

    view_model = IdeInteractionSettingsViewModel.load(manager)

    assert view_model.selected_ide == "codex_vscode"
    assert view_model.send_to_ide_enabled is True
    assert view_model.code_mode == "codex_vscode"
    assert view_model.pearai_executable_path.endswith("PearAI.exe")
    assert view_model.codex_vscode_workspace == "D:/Work/Codex"
    assert view_model.codex_vscode_readiness_strategy == "fixed_delay"
    assert view_model.codex_vscode_readiness_fixed_delay_ms == 9000
    assert view_model.retention_settled_age_days == 30
    assert view_model.retention_max_deliveries_per_workspace == 100
    assert view_model.retention_max_workspace_mib == 1024
    assert view_model.retention_generation_age_days == 30
    assert view_model.retention_max_generations_per_project == 20
    assert view_model.retention_background_enabled is True
    assert view_model.to_legacy_config_dict()["IDE_INTERACTION"]["code_mode"] == (
        "codex_vscode"
    )
    assert manager.calls[0] == ("ide.selected_ide", "trae", str)


def test_ide_interaction_view_model_normalizes_invalid_choices_and_guide_json():
    view_model = IdeInteractionSettingsViewModel().from_widget_values(
        selected_ide="unknown",
        send_to_ide_enabled=True,
        code_mode="",
        pearai_executable_path=" C:/PearAI/PearAI.exe ",
        pearai_workspace=" D:/Work/Pear ",
        pearai_extra_args=" --trace ",
        codex_vscode_executable_path=" C:/VSCode/Code.exe ",
        codex_vscode_workspace=" D:/Work/Codex ",
        codex_vscode_extra_args=" --reuse-window ",
        codegen_project_dir=" D:/Codegen/Projects ",
        codegen_output_dir=" D:/Codegen/Out ",
    )

    assert view_model.selected_ide == "trae"
    assert view_model.code_mode == "pearai"
    assert view_model.pearai_workspace == "D:/Work/Pear"


def test_ide_interaction_view_model_persists_via_typed_payload():
    manager = _FakeSettingsManager({})
    previous = IdeInteractionSettingsViewModel()
    view_model = previous.from_widget_values(
        selected_ide="codex_vscode",
        send_to_ide_enabled=True,
        project_file_policy={"copy_categories": ["images"]},
        ask_project_file_policy=False,
        code_mode="codex_vscode",
        pearai_executable_path="C:/PearAI/PearAI.exe",
        pearai_workspace="D:/Work/Pear",
        pearai_extra_args="--trace",
        codex_vscode_executable_path="C:/VSCode/Code.exe",
        codex_vscode_workspace="D:/Work/Codex",
        codex_vscode_extra_args="--reuse-window",
        codex_vscode_readiness_strategy="fixed_delay",
        codex_vscode_readiness_fixed_delay_ms=7000,
        retention_settled_age_days=14,
        retention_max_deliveries_per_workspace=40,
        retention_max_workspace_mib=256,
        retention_generation_age_days=21,
        retention_max_generations_per_project=8,
        retention_background_enabled=False,
        codegen_project_dir="D:/Codegen/Projects",
        codegen_output_dir="D:/Codegen/Out",
    )

    assert view_model.persist(manager, previous=previous)

    assert manager.values["ide.selected_ide"] == "codex_vscode"
    assert manager.values["code.mode"] == "codex_vscode"
    assert "agent_handoff.default_variant" not in manager.values
    assert manager.values["pearai.workspace"] == "D:/Work/Pear"
    assert "codex_vscode.readiness_strategy" not in manager.values
    assert "agent_handoff.project_file_policy" not in manager.values
    assert "agent_handoff.ask_project_file_policy" not in manager.values
    assert manager.values["codex_vscode.readiness_fixed_delay_ms"] == 7000
    assert manager.values["agent_handoff.retention_settled_age_days"] == 14
    assert (
        manager.values[
            "agent_handoff.retention_max_deliveries_per_workspace"
        ]
        == 40
    )
    assert manager.values["agent_handoff.retention_max_workspace_mib"] == 256
    assert manager.values["agent_handoff.retention_generation_age_days"] == 21
    assert (
        manager.values["agent_handoff.retention_max_generations_per_project"]
        == 8
    )
    assert manager.values["agent_handoff.retention_background_enabled"] is False
    manager.calls.clear()
    assert view_model.persist(manager, previous=view_model)
    assert not manager.calls


def test_refresh_project_preferences_reads_only_the_two_dialog_settings():
    manager = _FakeSettingsManager({
        "agent_handoff.project_file_policy": {"copy_categories": ["images"]},
        "agent_handoff.ask_project_file_policy": False,
    })
    previous = IdeInteractionSettingsViewModel(pearai_workspace="local")
    updated = previous.with_current_project_preferences(manager)
    assert updated.pearai_workspace == "local"
    assert updated.project_file_policy == {"copy_categories": ["images"]}
    assert updated.ask_project_file_policy is False
    assert [(key, kind) for key, _, kind in manager.calls] == [
        ("agent_handoff.project_file_policy", dict),
        ("agent_handoff.ask_project_file_policy", bool),
    ]


def test_ide_interaction_settings_payload_reports_read_and_save_errors():
    reporter = get_settings_issue_reporter()
    reporter.clear()

    payload = IdeInteractionSettingsPayload.load(
        _BrokenSettingsManager(),
        context="unit ide payload broken read",
    )
    assert payload.selected_ide == "trae"

    assert (
        save_ide_changes(
            _BrokenSettingsManager(), {"selected_ide": "trae"},
            context="unit ide payload broken save",
        )
        is False
    )
    assert any(
        issue.key == "ide.selected_ide" and issue.reason == "default_fallback"
        for issue in reporter.issues()
    )
    assert any(
        issue.key == "ide.selected_ide" and issue.reason == "save_failed"
        for issue in reporter.issues()
    )


def test_ide_interaction_view_model_uses_typed_settings_boundary():
    source = Path("gui/ide_interaction_view_model.py").read_text(encoding="utf-8")

    assert "get_setting(" not in source
    assert "set_setting(" not in source
