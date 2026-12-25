import pytest
from PySide6.QtWidgets import QWidget

from ide_interaction.codegen.gui.codex_desktop_controller import (
    CodexDesktopController,
    DesktopDraftRequest,
    DesktopSwitchBlocked,
)
from ide_interaction.codegen.gui.ui_settings_tab import setup_settings_tab


class Settings:
    def __init__(self, **values):
        self.values = values
        self.writes = []

    def get_setting(self, key, default=None, **_kwargs):
        return self.values.get(key, default)

    def set_setting(self, key, value):
        self.writes.append((key, value))
        self.values[key] = value
        return True


class Host(QWidget):
    def __init__(self, settings):
        super().__init__()
        self.settings_manager = settings

    def __getattr__(self, name):
        if name.startswith("_"):
            return lambda *args, **kwargs: None
        raise AttributeError(name)


def test_target_setting_preserves_other_mode_until_explicit_selection(qtbot, monkeypatch):
    from ide_interaction.codegen.gui import ui_settings_tab as module

    monkeypatch.setattr(module, "refresh_codegen_llm_section", lambda *_a, **_kw: None)
    settings = Settings(**{"code.mode": "pearai", "codex_agent.use_desktop_ui": False})
    host, container = Host(settings), QWidget()
    qtbot.addWidget(host)
    qtbot.addWidget(container)
    setup_settings_tab(host, container, "C:/projects", embedded=True)
    combo = host.new_code_task_target_combo
    assert combo.currentData() == "current_mode"
    assert settings.writes == []

    combo.setCurrentIndex(combo.findData("codex_desktop"))
    assert not host.new_code_task_target_info.isHidden()
    assert host.new_code_task_target_info.wordWrap()
    assert "выберите модель" in host.new_code_task_target_info.text()
    assert "сообщения вручную" in host.new_code_task_target_info.text()
    assert "автоматически в Screph не возвращаются" in host.new_code_task_target_info.text()
    assert settings.values["code.mode"] == "codex_cli"
    assert settings.values["codex_agent.use_desktop_ui"] is True
    combo.setCurrentIndex(combo.findData("codegen"))
    assert settings.values["code.mode"] == "codegen"
    assert "Codex Desktop" not in host.new_code_task_target_info.text()


def test_target_setting_reverts_when_mode_save_is_rejected(qtbot, monkeypatch):
    from ide_interaction.codegen.gui import ui_settings_tab as module

    monkeypatch.setattr(module, "refresh_codegen_llm_section", lambda *_a, **_kw: None)
    settings = Settings(**{"code.mode": "pearai", "codex_agent.use_desktop_ui": False})
    original_set = settings.set_setting

    def reject_mode(key, value):
        if key == "code.mode":
            return False
        return original_set(key, value)

    settings.set_setting = reject_mode
    host, container = Host(settings), QWidget()
    qtbot.addWidget(host)
    qtbot.addWidget(container)
    setup_settings_tab(host, container, "C:/projects", embedded=True)
    combo = host.new_code_task_target_combo
    combo.setCurrentIndex(combo.findData("codex_desktop"))
    assert settings.values == {"code.mode": "pearai", "codex_agent.use_desktop_ui": False}
    assert combo.currentData() == "current_mode"


def test_desktop_controller_opens_workspace_draft_in_worker(qtbot, tmp_path, monkeypatch):
    from ide_interaction.codegen.gui import codex_desktop_controller as module

    settings = Settings()
    seen = []
    monkeypatch.setattr(module, "check_desktop_admission", lambda _settings: seen.append("admitted"))
    monkeypatch.setattr(module.desktop, "open_workspace", lambda workspace, *, prompt: seen.append((workspace, prompt)))
    controller = CodexDesktopController(settings=settings)
    qtbot.addWidget(QWidget())
    opened = []
    controller.launch_accepted.connect(opened.append)
    controller.open_new_draft(DesktopDraftRequest(workspace=tmp_path, draft="Fix the screen"))
    qtbot.waitUntil(lambda: bool(opened), timeout=5000)
    assert seen == ["admitted", (tmp_path.resolve(), "Fix the screen")]
    assert opened[0].turn_submitted is False
    assert opened[0].composer_verified is False
    assert opened[0].prompt_path == ""


def test_desktop_controller_uses_handoff_for_saved_project(qtbot, tmp_path, monkeypatch):
    from ide_interaction.codegen.gui import codex_desktop_controller as module

    project = tmp_path / "project.json"
    project.write_text("{}", encoding="utf-8")
    seen = []

    def send(**kwargs):
        seen.append(kwargs)
        return tmp_path / "handoff.md"

    monkeypatch.setattr(module, "send_desktop_task", send)
    controller = CodexDesktopController(settings=Settings())
    opened = []
    controller.launch_accepted.connect(opened.append)
    controller.open_new_draft(DesktopDraftRequest(
        workspace=tmp_path, draft="Change one button", project_json_path=project,
    ))
    qtbot.waitUntil(lambda: bool(opened), timeout=5000)
    assert seen[0]["objective"] == "Change one button"
    assert seen[0]["project_json_path"] == project.resolve()
    assert opened[0].prompt_path == str(tmp_path / "handoff.md")


def test_empty_draft_with_project_opens_workspace_without_handoff(qtbot, tmp_path, monkeypatch):
    from ide_interaction.codegen.gui import codex_desktop_controller as module

    seen = []
    monkeypatch.setattr(module, "check_desktop_admission", lambda _settings: None)
    monkeypatch.setattr(module, "send_desktop_task", lambda **_kwargs: pytest.fail("no task to publish"))
    monkeypatch.setattr(module.desktop, "open_workspace", lambda workspace, *, prompt: seen.append((workspace, prompt)))
    controller = CodexDesktopController(settings=Settings())
    opened = []
    controller.launch_accepted.connect(opened.append)
    controller.open_new_draft(DesktopDraftRequest(
        workspace=tmp_path, draft="", project_json_path=tmp_path / "project.json",
    ))
    qtbot.waitUntil(lambda: bool(opened), timeout=5000)
    assert seen == [(tmp_path.resolve(), "")]
    assert opened[0].prompt_path == ""


def test_changed_source_before_worker_admission_fails_closed(qtbot, tmp_path, monkeypatch):
    from ide_interaction.codegen.gui import codex_desktop_controller as module

    settings = Settings(**{"codex_agent.source": "chatgpt"})
    calls = []
    original_selected_source = module.selected_source

    def source(current_settings):
        calls.append(1)
        if len(calls) == 2:
            settings.values["codex_agent.source"] = "opencodex"
        return original_selected_source(current_settings)

    monkeypatch.setattr(module, "selected_source", source)
    monkeypatch.setattr(module.desktop, "open_workspace", lambda *_a, **_kw: pytest.fail("route changed"))
    controller = CodexDesktopController(settings=settings)
    errors = []
    controller.failed.connect(errors.append)
    controller.open_new_draft(DesktopDraftRequest(tmp_path, "draft"))
    qtbot.waitUntil(lambda: bool(errors), timeout=5000)
    assert "Подключение Codex изменилось" in errors[0]


def test_desktop_launch_failure_is_reported_without_fallback(qtbot, tmp_path, monkeypatch):
    from ide_interaction.codegen.gui import codex_desktop_controller as module

    monkeypatch.setattr(module, "check_desktop_admission", lambda _settings: None)
    launches = []

    def fail(_workspace, *, prompt):
        launches.append(prompt)
        raise OSError("Desktop unavailable")

    monkeypatch.setattr(module.desktop, "open_workspace", fail)
    controller = CodexDesktopController(settings=Settings())
    errors, accepted = [], []
    controller.failed.connect(errors.append)
    controller.launch_accepted.connect(accepted.append)
    controller.open_new_draft(DesktopDraftRequest(tmp_path, "keep this draft"))
    qtbot.waitUntil(lambda: bool(errors), timeout=5000)
    assert launches == ["keep this draft"]
    assert "Desktop unavailable" in errors[0]
    assert accepted == []


def test_workspace_only_launch_respects_existing_workspace_lock(qtbot, tmp_path, monkeypatch):
    from ide_interaction.codegen.gui import codex_desktop_controller as module
    from project_core.locking import AdvisoryFileLock

    monkeypatch.setattr(module, "check_desktop_admission", lambda _settings: None)
    monkeypatch.setattr(module.desktop, "open_workspace", lambda *_a, **_kw: pytest.fail("lock bypassed"))
    controller = CodexDesktopController(settings=Settings())
    errors = []
    controller.failed.connect(errors.append)
    with AdvisoryFileLock(tmp_path / ".screph-codex-session.lock", timeout_seconds=0):
        controller.open_new_draft(DesktopDraftRequest(tmp_path, "draft"))
        qtbot.waitUntil(lambda: bool(errors), timeout=5000)
    assert not controller.is_running


@pytest.mark.parametrize("state", ["busy", "dirty", "attachments"])
def test_desktop_controller_rejects_unrepresented_local_state(tmp_path, state):
    kwargs = {
        "local_worker_busy": state == "busy",
        "dirty_editor_paths": (tmp_path / "unsaved.py",) if state == "dirty" else (),
        "attachments": (object(),) if state == "attachments" else (),
    }
    controller = CodexDesktopController(settings=Settings())
    with pytest.raises(DesktopSwitchBlocked):
        controller.open_new_draft(DesktopDraftRequest(tmp_path, "draft", **kwargs))
    assert not controller.is_running
