"""Canonical save success must not fabricate code-tool launch evidence."""

import json
import shutil
from pathlib import Path
from dataclasses import replace
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QMainWindow

from screen_selector.selector.application import code_tool_service
from screen_selector.selector.application import project_save_flow_service as save_flow
from screen_selector.selector.application.save_profile_service import get_default_save_profile
from screen_selector.selector.persistence.project_python_environment_adapter import (
    ProjectPythonEnvironmentPreparation,
)
from tests.project_state_test_double import ProjectStateRecorder


class _SavedProject:
    def set_current_save_profile_payload(self, payload):
        self.profile = payload

    def save_annotations(self, *, filepath, project_name):
        self.saved_path = Path(filepath)
        self.saved_path.parent.mkdir(parents=True, exist_ok=True)
        self.saved_path.write_text(json.dumps({"project_name": project_name}), "utf-8")
        return True

    def get_current_save_diagnostics(self):
        return {}


class _SaveWindow(QMainWindow):
    project_path_changed = Signal(str, str, bool)

    def __init__(self):
        super().__init__()
        self.project_state = ProjectStateRecorder()

    def refresh_project_identity(self):
        self.shown_name = self.canvas_controller.current_project_name

    def mark_clean(self):
        self.cleaned = True

    def update_status_bar(self, message):
        self.status_message = message
        self.statusBar().showMessage(message)


@pytest.mark.parametrize("backend_available", [False, True])
def test_cv_save_retains_commit_and_cancelled_environment_without_claiming_launch(
    qtbot, tmp_path, monkeypatch, backend_available
):
    """Reproduce the save preference + missing Pro Agent + Cancel pathway."""
    window = _SaveWindow()
    qtbot.addWidget(window)
    data_manager = _SavedProject()
    window.canvas_controller = type("CanvasOwner", (), {"data_manager": data_manager})()
    window.selection_manager = SimpleNamespace(get_all_elements_flat=lambda: [])
    window.translation_manager = SimpleNamespace(get_current_language=lambda: "en_US")
    window.settings_manager = SimpleNamespace(get_setting=lambda key, default=None, **_: (
        False if key == "agent_handoff.ask_project_file_policy" else default))
    handler = SimpleNamespace(
        main_window_ref=window,
        _validate_elements=lambda: True,
        _current_program_mode=lambda: "general",
        get_save_profile=get_default_save_profile,
        _copy_guide=lambda directory, source, output_name: shutil.copyfile(
            source, Path(directory) / output_name,
        ),
    )
    guide = tmp_path / "guide.md"
    guide.write_text("Screph CV guide", "utf-8")
    monkeypatch.setattr(save_flow, "_agent_guide_path_for_save", lambda **_: str(guide))
    monkeypatch.setattr(save_flow, "migrate_existing_project", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(save_flow, "_build_cv_documents_after_save", lambda *_args: None)
    monkeypatch.setattr(save_flow, "_build_agent_documents_after_save", lambda *_args: None)
    monkeypatch.setattr(save_flow, "_rebuild_result_after_save", lambda *_args: None)
    monkeypatch.setattr(save_flow, "_cv_delivery_matches_live_project", lambda *_args: True)
    cancelled = ProjectPythonEnvironmentPreparation(
        status="cancelled", message="Python preparation cancelled; project files saved.",
    )
    monkeypatch.setattr(save_flow, "_prepare_python_environment_after_save", lambda *_args, **_kwargs: cancelled)
    opened, paths = [], []
    window.project_path_changed.connect(lambda *change: paths.append(change))
    request_path = tmp_path / "request.json"

    def send_generation_request(**_kwargs):
        request_path.write_text("{}", "utf-8")
        return request_path

    backend = SimpleNamespace(
        mode="codegen", display_name="Screph Code", is_enabled=lambda: True,
        open=lambda workspace: opened.append(workspace) or True,
        send_generation_request=send_generation_request,
    ) if backend_available else None
    monkeypatch.setattr(code_tool_service, "create_backend", lambda *_args, **_kwargs: backend)
    project_dir = tmp_path / "project"

    assert save_flow.save_with_current_profile(
        handler, default_project_dir=str(tmp_path),
        destination=(str(project_dir), "project", str(project_dir / "project.json")),
        explicit_handoff=True,
    ) is True

    assert paths == [("", str(project_dir / "project.json"), True)]
    assert data_manager.saved_path.is_file()
    assert json.loads(data_manager.saved_path.read_text("utf-8")) == {"project_name": "project"}
    assert window.cleaned is True
    assert window.shown_name == "project"
    assert window.project_state.reports == ["started", "finished"]
    assert (data_manager.saved_path.parent / "AGENT_INSTRUCTIONS.md").is_file()
    assert "Project saved for Screph CV:" in window.status_message
    assert "Python preparation cancelled" in window.status_message
    assert "Screph Code launched" not in window.status_message
    result = handler._last_code_tool_dispatch_result
    assert result.message in window.status_message
    assert handler._code_tool_handoff_status_button.isHidden() is False
    if backend_available:
        assert opened == []
        assert result.status == "queued"
        assert result.code == "request_materialized"
    else:
        assert opened == []
        assert result.status == "failed"
        assert result.code == "backend_unavailable"
        assert "backend_unavailable" in window.status_message
        assert "требуется действие" in handler._code_tool_handoff_status_button.text()


@pytest.mark.parametrize("former,left,same", [
    ("", "C:/p/menu.json", True),
    ("C:/p/menu.json", "C:/p/menu.json", None),
    ("C:/p/{source}/menu.json", "C:/p/menu.json", True),
    ("C:/p/menu.json", "C:/p/{source}/menu.json", True),
    ("C:/p/menu.json", "C:/copy/menu.json", False),
    ("C:/p/menu.json", "C:/p/{source}/copy.json", False),
])
@pytest.mark.parametrize("fails", [False, True])
def test_a_save_tells_once_where_the_project_is_now(former, left, same, fails):
    former, left = (path.format(source=save_flow.SOURCE_PROJECT_DIR_NAME) for path in (former, left))
    told = []
    canvas = SimpleNamespace(current_project_file_path=former or None)
    window = SimpleNamespace(canvas_controller=canvas, project_path_changed=SimpleNamespace(
        emit=lambda *change: told.append(change)))

    @save_flow._tells_the_new_project_file
    def save(handler):
        canvas.current_project_file_path = "C:/on/the/way.json"
        canvas.current_project_file_path = left
        if fails:
            raise OSError("a later stage")
        return True

    if fails:
        with pytest.raises(OSError):
            save(SimpleNamespace(main_window_ref=window))
    else:
        assert save(SimpleNamespace(main_window_ref=window))
    assert told == ([] if same is None else [(former, left, same)])


@pytest.mark.parametrize("status,code", [
    ("failed", "backend_unavailable"),
    ("skipped", "backend_disabled"),
    ("starting", "dispatch_scheduled"),
    ("queued", "request_materialized"),
    ("preparing", "sending_to_codex"),
    ("prepared", "context_attached_prompt_copied_for_user"),
    ("cancelled", "cancelled"),
    ("attention", "bridge_status_stale"),
    ("blocked", "windows_ui_automation_mode_disabled"),
])
def test_save_status_preserves_actual_dispatch_state(status, code):
    messages = []
    handler = SimpleNamespace(main_window_ref=SimpleNamespace(update_status_bar=messages.append))
    result = code_tool_service.CodeToolDispatchResult(
        status=status, code=code, message="Actual handoff outcome.",
    )

    save_flow._update_project_diagnostics_after_save(
        handler, None, "Project saved.", dispatch_result=result, language_code="en_US",
    )

    assert messages[-1].startswith("Project saved.")
    assert result.message in messages[-1]
    assert "launched" not in messages[-1]


@pytest.mark.parametrize("code", ["autostart_disabled", "mode_disabled"])
def test_save_status_omits_intentional_dispatch_skip(code):
    messages = []
    handler = SimpleNamespace(main_window_ref=SimpleNamespace(update_status_bar=messages.append))
    result = code_tool_service.CodeToolDispatchResult(
        status="skipped", code=code, message="Intentional skip.",
    )
    save_flow._update_project_diagnostics_after_save(
        handler, None, "Project saved.", dispatch_result=result, language_code="en_US",
    )
    assert messages == ["Project saved."]


def test_no_selected_code_mode_is_skipped_without_error_indicator(qtbot, tmp_path, monkeypatch):
    window = _SaveWindow()
    qtbot.addWidget(window)
    handler = SimpleNamespace(
        main_window_ref=window,
        get_save_profile=lambda: replace(get_default_save_profile(), code_tool_mode="none"),
    )
    monkeypatch.setattr(code_tool_service, "create_backend", lambda *_args, **_kwargs: pytest.fail("No backend expected"))

    result = code_tool_service.send_code_context(handler, str(tmp_path), "", explicit_request=True)

    assert result.status == "skipped" and result.code == "mode_disabled"
    assert not result.accepted
    assert handler._code_tool_handoff_status_button.isHidden() is True
