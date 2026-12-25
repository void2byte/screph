from types import SimpleNamespace

import pytest

from ide_interaction.codegen import settings as codegen_settings_module
from ide_interaction.codegen.gui.settings_dependencies_controller import (
    CodegenSettingsDependenciesController,
)
from ide_interaction.codegen.editor_host import (
    ExternalLspProvider,
    bundled_language_service_capabilities,
)


class _DummyTextControl:
    def __init__(self):
        self.value = ""
        self.enabled = True

    def setText(self, value):
        self.value = str(value)

    def text(self):
        return self.value

    def setEnabled(self, enabled):
        self.enabled = bool(enabled)


class _DummyComboControl:
    def __init__(self, values):
        self.values = list(values)
        self.index = 0

    def findData(self, value):
        try:
            return self.values.index(value)
        except ValueError:
            return -1

    def setCurrentIndex(self, index):
        self.index = int(index)

    def currentData(self):
        return self.values[self.index]


class _DummyValueControl:
    def __init__(self):
        self.current = 0
        self.enabled = True

    def setValue(self, value):
        self.current = int(value)

    def value(self):
        return self.current

    def setEnabled(self, enabled):
        self.enabled = bool(enabled)


class _DummyCheckControl:
    def __init__(self):
        self.checked = False

    def setChecked(self, checked):
        self.checked = bool(checked)

    def isChecked(self):
        return self.checked


class _FakeSettingsManager:
    def __init__(self, values):
        self.values = dict(values)

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value

    def set_setting(self, key, value):
        self.values[key] = value
        return True


def _controller(
    *,
    manager,
    dependency_service_factory=None,
    applied_settings=None,
):
    return CodegenSettingsDependenciesController(
        parent=object(),
        settings_manager=manager,
        translate=lambda text: text,
        apply_editor_settings=(
            (lambda settings: applied_settings.append(dict(vars(settings))))
            if applied_settings is not None
            else (lambda _settings: None)
        ),
        language_service_capabilities=bundled_language_service_capabilities,
        dependency_service_factory=dependency_service_factory,
    )


def _bind(controller):
    project = _DummyTextControl()
    output = _DummyTextControl()
    status = _DummyTextControl()
    theme = _DummyComboControl(["auto", "light", "dark", "high_contrast"])
    font_size = _DummyValueControl()
    tab_size = _DummyValueControl()
    insert_spaces = _DummyCheckControl()
    word_wrap = _DummyComboControl(["off", "on", "wordWrapColumn", "bounded"])
    minimap = _DummyCheckControl()
    whitespace = _DummyComboControl(
        ["none", "boundary", "selection", "trailing", "all"]
    )
    brackets = _DummyCheckControl()
    language_status = _DummyTextControl()
    workspace_mode = _DummyComboControl(["local", "remote_shared"])
    remote_host = _DummyTextControl()
    remote_working_dir = _DummyTextControl()
    remote_secret_id = _DummyTextControl()
    remote_timeout = _DummyValueControl()
    workspace_status = _DummyTextControl()
    controller.bind_view(
        project_dir_edit=project,
        output_dir_edit=output,
        dependencies_status_label=status,
        editor_theme_combo=theme,
        editor_font_size_spin=font_size,
        editor_tab_size_spin=tab_size,
        editor_insert_spaces_checkbox=insert_spaces,
        editor_word_wrap_combo=word_wrap,
        editor_minimap_checkbox=minimap,
        editor_render_whitespace_combo=whitespace,
        editor_bracket_colorization_checkbox=brackets,
        language_services_status_label=language_status,
        openhands_workspace_mode_combo=workspace_mode,
        openhands_remote_host_edit=remote_host,
        openhands_remote_working_dir_edit=remote_working_dir,
        openhands_remote_api_key_secret_id_edit=remote_secret_id,
        openhands_remote_timeout_spin=remote_timeout,
        openhands_workspace_status_label=workspace_status,
    )
    return SimpleNamespace(
        project=project,
        output=output,
        status=status,
        theme=theme,
        font_size=font_size,
        tab_size=tab_size,
        insert_spaces=insert_spaces,
        word_wrap=word_wrap,
        minimap=minimap,
        whitespace=whitespace,
        brackets=brackets,
        language_status=language_status,
        workspace_mode=workspace_mode,
        remote_host=remote_host,
        remote_working_dir=remote_working_dir,
        remote_secret_id=remote_secret_id,
        remote_timeout=remote_timeout,
        workspace_status=workspace_status,
    )


def test_codegen_settings_controller_loads_codegen_paths(monkeypatch):
    manager = _FakeSettingsManager({})
    settings = codegen_settings_module.CodegenSettings(settings_manager=manager)
    settings.paths.default_project_dir = "C:/tmp/projects"
    settings.paths.default_output_dir = "C:/tmp/output"
    monkeypatch.setattr(
        "ide_interaction.codegen.gui.settings_dependencies_controller.get_codegen_settings",
        lambda *, settings_manager: settings,
    )
    controller = _controller(manager=manager)
    view = _bind(controller)

    controller.load_settings()

    assert view.project.value == "C:/tmp/projects"
    assert view.output.value == "C:/tmp/output"


def test_codegen_settings_controller_requires_explicit_view_binding():
    controller = _controller(manager=_FakeSettingsManager({}))

    with pytest.raises(RuntimeError, match="view is not bound"):
        controller.load_settings()


def test_codegen_dependency_status_only_lists_codegen_components():
    snapshot = SimpleNamespace(
        components=[
            SimpleNamespace(
                id="python.automation",
                title="Python runtime",
                status="valid",
                selected_source="local",
                path="C:/runtime/python.exe",
                global_status="missing",
                estimated_saved_mb_if_global=0,
                last_error="",
            ),
            SimpleNamespace(
                id="voice.local",
                title="Voice runtime",
                status="missing",
                selected_source="local",
                path="",
                global_status="missing",
                estimated_saved_mb_if_global=0,
                last_error="",
            ),
        ]
    )
    controller = _controller(
        manager=_FakeSettingsManager({}),
        dependency_service_factory=lambda: SimpleNamespace(
            refresh_status=lambda: snapshot
        ),
    )
    view = _bind(controller)

    controller.check_all_dependencies()

    assert "Python runtime: готово" in view.status.value
    assert "C:/runtime/python.exe" in view.status.value
    assert "Voice runtime" not in view.status.value


def test_codegen_settings_default_load_save_uses_settings_manager():
    manager = _FakeSettingsManager(
        {
            "codegen.project_dir": "C:/projects",
            "codegen.output_dir": "C:/output",
            "codegen.editor.theme_mode": "dark",
            "codegen.editor.font_size": 15,
            "codegen.editor.tab_size": 2,
            "codegen.editor.insert_spaces": False,
            "codegen.editor.word_wrap": "bounded",
            "codegen.editor.minimap_enabled": True,
            "codegen.editor.render_whitespace": "all",
            "codegen.editor.bracket_pair_colorization": False,
            "codegen.openhands.workspace_mode": "remote_shared",
            "codegen.openhands.remote_host": "https://agent.example.test",
            "codegen.openhands.remote_working_dir": "/screph-workspace",
            "codegen.openhands.remote_api_key_secret_id": "secret.openhands",
            "codegen.openhands.remote_read_timeout_s": 180,
        }
    )
    settings = codegen_settings_module.CodegenSettings(settings_manager=manager)

    assert settings.load() is True
    assert settings.paths.default_project_dir == "C:/projects"
    assert settings.paths.default_output_dir == "C:/output"
    assert settings.editor.theme_mode == "dark"
    assert settings.editor.font_size == 15
    assert settings.editor.tab_size == 2
    assert settings.editor.insert_spaces is False
    assert settings.editor.word_wrap == "bounded"
    assert settings.editor.minimap_enabled is True
    assert settings.editor.render_whitespace == "all"
    assert settings.editor.bracket_pair_colorization is False
    assert settings.openhands.workspace_mode == "remote_shared"
    assert settings.openhands.remote_host == "https://agent.example.test"
    assert settings.openhands.remote_working_dir == "/screph-workspace"
    assert settings.openhands.remote_api_key_secret_id == "secret.openhands"
    assert settings.openhands.remote_read_timeout_s == 180

    settings.paths.default_output_dir = "D:/generated"

    assert settings.save() is True
    assert manager.values["codegen.output_dir"] == "D:/generated"
    assert manager.values["codegen.openhands.workspace_mode"] == "remote_shared"
    assert "codegen.prompt_template" not in manager.values
    assert not any(key.startswith("codegen.validation.") for key in manager.values)


def test_codegen_settings_controller_loads_and_applies_monaco_settings(monkeypatch):
    manager = _FakeSettingsManager({})
    settings = codegen_settings_module.CodegenSettings(settings_manager=manager)
    settings.editor.theme_mode = "light"
    settings.editor.font_size = 17
    settings.editor.tab_size = 2
    settings.editor.insert_spaces = False
    settings.editor.word_wrap = "on"
    settings.editor.minimap_enabled = True
    settings.editor.render_whitespace = "all"
    settings.editor.bracket_pair_colorization = False
    monkeypatch.setattr(
        "ide_interaction.codegen.gui.settings_dependencies_controller.get_codegen_settings",
        lambda *, settings_manager: settings,
    )
    applied = []
    controller = _controller(manager=manager, applied_settings=applied)
    view = _bind(controller)

    controller.load_settings()

    assert view.theme.currentData() == "light"
    assert view.font_size.value() == 17
    assert view.tab_size.value() == 2
    assert view.insert_spaces.isChecked() is False
    assert view.word_wrap.currentData() == "on"
    assert view.minimap.isChecked() is True
    assert view.whitespace.currentData() == "all"
    assert view.brackets.isChecked() is False
    assert applied[-1]["theme_mode"] == "light"
    assert "javascript" in view.language_status.value
    assert "python" in view.language_status.value
    assert "External LSP transport is not configured" in view.language_status.value


def test_codegen_settings_controller_reports_production_external_lsp(monkeypatch):
    manager = _FakeSettingsManager({})
    settings = codegen_settings_module.CodegenSettings(settings_manager=manager)
    monkeypatch.setattr(
        "ide_interaction.codegen.gui.settings_dependencies_controller.get_codegen_settings",
        lambda *, settings_manager: settings,
    )
    provider = ExternalLspProvider(
        provider_id="python",
        display_name="python-lsp-server",
        languages=("python",),
        features=("completion", "diagnostics"),
        command=("python", "-m", "pylsp"),
    )
    controller = CodegenSettingsDependenciesController(
        parent=object(),
        settings_manager=manager,
        translate=lambda text: text,
        apply_editor_settings=lambda _settings: None,
        language_service_capabilities=lambda: (
            provider.capability,
        ),
    )
    view = _bind(controller)

    controller.load_settings()

    assert "External LSP: python" in view.language_status.value
    assert "python-lsp-server" in view.language_status.value
    assert "Только подсветка синтаксиса: —" in view.language_status.value


def test_codegen_settings_controller_exposes_fail_closed_remote_workspace(monkeypatch):
    manager = _FakeSettingsManager({})
    settings = codegen_settings_module.CodegenSettings(settings_manager=manager)
    settings.openhands.workspace_mode = "remote_shared"
    settings.openhands.remote_host = "https://agent.example.test"
    settings.openhands.remote_working_dir = "/workspace"
    settings.openhands.remote_api_key_secret_id = "secret.openhands"
    settings.openhands.remote_read_timeout_s = 240
    monkeypatch.setattr(
        "ide_interaction.codegen.gui.settings_dependencies_controller.get_codegen_settings",
        lambda *, settings_manager: settings,
    )
    controller = _controller(manager=manager)
    view = _bind(controller)

    controller.load_settings()

    assert view.workspace_mode.currentData() == "remote_shared"
    assert view.remote_host.value == "https://agent.example.test"
    assert view.remote_working_dir.value == "/workspace"
    assert view.remote_secret_id.value == "secret.openhands"
    assert view.remote_timeout.value() == 240
    assert view.remote_host.enabled is True
    assert "fail-closed" in view.workspace_status.value
    assert "fallback" in view.workspace_status.value

    view.workspace_mode.setCurrentIndex(0)
    controller.refresh_openhands_workspace_status()

    assert view.remote_host.enabled is False
    assert "Local workspace" in view.workspace_status.value


def test_codegen_settings_rejects_missing_central_manager():
    with pytest.raises(ValueError, match="injected settings_manager"):
        codegen_settings_module.CodegenSettings(settings_manager=None)
