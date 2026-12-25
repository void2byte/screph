from pathlib import Path

from ide_interaction.codegen.agent_core.workspace_actions import (
    get_codegen_llm_status,
    run_codegen_edit_action,
    run_codegen_generation_action,
)
from ide_interaction.codegen.target_files import resolve_codegen_primary_target_path

_SETTINGS_MANAGER = object()


def _available_status(**_kwargs):
    return {
        "available": True,
        "provider": "openai",
        "model": "gpt-test",
        "details": "",
    }


class _FakeBackend:
    backend_name = "openhands"

    def __init__(self, handler):
        self._handler = handler

    def execute_chat(self, *, request, on_progress=None, should_stop=None):
        return self._handler(request=request, on_progress=on_progress, should_stop=should_stop)


def _write_project_json(path: Path, *, name: str = "project") -> None:
    path.write_text(
        '{"project_info":{"name":"' + name + '"},"gui_elements":[]}',
        encoding="utf-8",
    )


def test_get_codegen_llm_status_uses_llm_adapter(monkeypatch):
    captured = {}

    def fake_build_reader(read_secret):
        captured["reader"] = read_secret
        return lambda key, default="": default

    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.workspace_actions.build_codegen_secret_reader",
        fake_build_reader,
    )
    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.workspace_actions.get_codegen_status",
        lambda reader, settings_manager=None, preferred_backend="": {
            "available": True,
            "provider": "openai",
            "model": "gpt-test",
            "details": "",
        },
    )

    status = get_codegen_llm_status(settings_manager=_SETTINGS_MANAGER)

    assert status["available"] is True
    assert status["model"] == "gpt-test"
    assert callable(captured["reader"])


def test_run_codegen_generation_action_reads_primary_target(monkeypatch, tmp_path):
    project_json = tmp_path / "project.json"
    output_dir = tmp_path / "out"
    output_dir.mkdir()
    guide = tmp_path / "guide.md"
    guide.write_text("# guide", encoding="utf-8")
    _write_project_json(project_json)

    target = resolve_codegen_primary_target_path(
        project_json_path=project_json,
        output_dir=output_dir,
        guide_paths=[guide],
    )
    assert target is not None

    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.workspace_actions.get_codegen_llm_status",
        _available_status,
    )

    def handler(*, request, on_progress=None, should_stop=None):
        assert request.output_dir == output_dir
        assert project_json in tuple(request.attachment_paths)
        assert guide in tuple(request.attachment_paths)
        assert "Primary target file:" in request.user_message
        assert target.name in request.user_message
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("print('generated')\n", encoding="utf-8")
        if on_progress is not None:
            on_progress("Builder: terminal")
        return {"success": True, "text": "done", "runtime_backend": "openhands"}

    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.workspace_actions.create_chat_backend",
        lambda **kwargs: _FakeBackend(handler),
    )

    result = run_codegen_generation_action(
        settings_manager=_SETTINGS_MANAGER,
        project_json=project_json,
        output_dir=output_dir,
        user_message="сделай скрипт",
        include_guides=True,
        include_project_json=True,
        extra_guide_paths=[guide],
    )

    assert result.success is True
    assert result.validation_failed is False
    assert result.file_path == target
    assert result.code == "print('generated')\n"
    assert "OpenHands" in result.message


def test_run_codegen_generation_action_marks_validation_failure_without_output(monkeypatch, tmp_path):
    project_json = tmp_path / "project.json"
    output_dir = tmp_path / "out"
    output_dir.mkdir()
    _write_project_json(project_json)

    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.workspace_actions.get_codegen_llm_status",
        _available_status,
    )
    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.workspace_actions.create_chat_backend",
        lambda **kwargs: _FakeBackend(
            lambda **_kwargs: {
                "success": True,
                "text": "Это просто пояснение без файла.",
                "runtime_backend": "openhands",
            }
        ),
    )

    result = run_codegen_generation_action(
        settings_manager=_SETTINGS_MANAGER,
        project_json=project_json,
        output_dir=output_dir,
        user_message="сделай скрипт",
        include_guides=False,
        include_project_json=True,
        extra_guide_paths=[],
    )

    assert result.success is True
    assert result.validation_failed is True
    assert result.code == ""
    assert result.error_info["source"] == "workspace_change_validator"
    assert "OpenHands" in result.details


def test_run_codegen_generation_action_rejects_fenced_code_without_file_change(monkeypatch, tmp_path):
    project_json = tmp_path / "project.json"
    output_dir = tmp_path / "out"
    output_dir.mkdir()
    _write_project_json(project_json)

    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.workspace_actions.get_codegen_llm_status",
        _available_status,
    )
    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.workspace_actions.create_chat_backend",
        lambda **kwargs: _FakeBackend(
            lambda **_kwargs: {
                "success": True,
                "text": "```python\nprint('from final text')\n```",
                "runtime_backend": "openhands",
            }
        ),
    )

    result = run_codegen_generation_action(
        settings_manager=_SETTINGS_MANAGER,
        project_json=project_json,
        output_dir=output_dir,
        user_message="сделай скрипт",
        include_guides=False,
        include_project_json=True,
        extra_guide_paths=[],
    )

    assert result.success is True
    assert result.validation_failed is True
    assert result.code == ""
    assert result.failed_code == "```python\nprint('from final text')\n```"
    assert result.error_info["source"] == "workspace_change_validator"


def test_run_codegen_generation_action_rejects_unchanged_existing_target(monkeypatch, tmp_path):
    project_json = tmp_path / "project.json"
    output_dir = tmp_path / "out"
    output_dir.mkdir()
    _write_project_json(project_json)
    target = resolve_codegen_primary_target_path(
        project_json_path=project_json,
        output_dir=output_dir,
    )
    assert target is not None
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("print('old')\n", encoding="utf-8")

    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.workspace_actions.get_codegen_llm_status",
        _available_status,
    )
    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.workspace_actions.create_chat_backend",
        lambda **kwargs: _FakeBackend(
            lambda **_kwargs: {
                "success": True,
                "text": "done without file edits",
                "runtime_backend": "openhands",
            }
        ),
    )

    result = run_codegen_generation_action(
        settings_manager=_SETTINGS_MANAGER,
        project_json=project_json,
        output_dir=output_dir,
        user_message="обнови скрипт",
        include_guides=False,
        include_project_json=True,
        extra_guide_paths=[],
    )

    assert result.success is True
    assert result.validation_failed is True
    assert result.code == ""
    assert target.read_text(encoding="utf-8") == "print('old')\n"


def test_run_codegen_generation_action_passes_extra_attachments_structurally(
    monkeypatch, tmp_path
):
    project_json = tmp_path / "project.json"
    output_dir = tmp_path / "out"
    output_dir.mkdir()
    attachment = tmp_path / "notes.txt"
    attachment.write_text("external notes", encoding="utf-8")
    _write_project_json(project_json)
    target = resolve_codegen_primary_target_path(
        project_json_path=project_json,
        output_dir=output_dir,
    )
    assert target is not None

    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.workspace_actions.get_codegen_llm_status",
        _available_status,
    )

    captured = {}

    def handler(*, request, on_progress=None, should_stop=None):
        captured["request"] = request
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("print('generated')\n", encoding="utf-8")
        return {"success": True, "text": "done", "runtime_backend": "openhands"}

    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.workspace_actions.create_chat_backend",
        lambda **kwargs: _FakeBackend(handler),
    )

    result = run_codegen_generation_action(
        settings_manager=_SETTINGS_MANAGER,
        project_json=project_json,
        output_dir=output_dir,
        user_message="создай скрипт",
        include_guides=False,
        include_project_json=False,
        extra_guide_paths=[],
        extra_attachment_paths=[attachment],
    )

    request = captured["request"]
    assert result.success is True
    assert request.session_id
    assert request.conversation_id
    assert request.persistence_dir is not None
    assert request.action_request_store_path is not None
    assert attachment in tuple(request.attachment_paths)
    assert request.attachment_contexts[0].path == str(attachment)
    assert "external notes" not in request.user_message


def test_run_codegen_edit_action_dry_run_uses_temp_workspace(monkeypatch, tmp_path):
    project_json = tmp_path / "project.json"
    output_dir = tmp_path / "out"
    output_dir.mkdir()
    _write_project_json(project_json)
    real_target = resolve_codegen_primary_target_path(
        project_json_path=project_json,
        output_dir=output_dir,
    )
    assert real_target is not None
    real_target.parent.mkdir(parents=True, exist_ok=True)
    real_target.write_text("print('disk')\n", encoding="utf-8")

    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.workspace_actions.get_codegen_llm_status",
        _available_status,
    )

    def handler(*, request, on_progress=None, should_stop=None):
        assert request.output_dir != output_dir
        temp_target = Path(str(request.current_file.file_path))
        assert temp_target.exists()
        assert temp_target.read_text(encoding="utf-8") == "print('unsaved')\n"
        assert request.unsaved_buffer.saved_text == "print('disk')\n"
        temp_target.write_text("print('preview')\n", encoding="utf-8")
        return {"success": True, "text": "done", "runtime_backend": "openhands"}

    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.workspace_actions.create_chat_backend",
        lambda **kwargs: _FakeBackend(handler),
    )

    result = run_codegen_edit_action(
        settings_manager=_SETTINGS_MANAGER,
        project_json=project_json,
        output_dir=output_dir,
        current_code="print('unsaved')\n",
        edit_message="добавь лог",
        include_guides=False,
        include_project_json=True,
        extra_guide_paths=[],
        target_file=real_target,
        dry_run=True,
    )

    assert result.success is True
    assert result.validation_failed is False
    assert result.code == "print('preview')\n"
    assert real_target.read_text(encoding="utf-8") == "print('disk')\n"


def test_run_codegen_edit_action_rejects_unchanged_preview_target(monkeypatch, tmp_path):
    project_json = tmp_path / "project.json"
    output_dir = tmp_path / "out"
    output_dir.mkdir()
    _write_project_json(project_json)
    real_target = resolve_codegen_primary_target_path(
        project_json_path=project_json,
        output_dir=output_dir,
    )
    assert real_target is not None
    real_target.parent.mkdir(parents=True, exist_ok=True)
    real_target.write_text("print('disk')\n", encoding="utf-8")

    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.workspace_actions.get_codegen_llm_status",
        _available_status,
    )
    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.workspace_actions.create_chat_backend",
        lambda **kwargs: _FakeBackend(
            lambda **_kwargs: {
                "success": True,
                "text": "done without file edits",
                "runtime_backend": "openhands",
            }
        ),
    )

    result = run_codegen_edit_action(
        settings_manager=_SETTINGS_MANAGER,
        project_json=project_json,
        output_dir=output_dir,
        current_code="print('unsaved')\n",
        edit_message="добавь лог",
        include_guides=False,
        include_project_json=True,
        extra_guide_paths=[],
        target_file=real_target,
        dry_run=True,
    )

    assert result.success is True
    assert result.validation_failed is True
    assert result.code == ""
    assert real_target.read_text(encoding="utf-8") == "print('disk')\n"


def test_run_codegen_edit_action_rejects_final_text_code_without_file_change(monkeypatch, tmp_path):
    project_json = tmp_path / "project.json"
    output_dir = tmp_path / "out"
    output_dir.mkdir()
    _write_project_json(project_json)
    real_target = resolve_codegen_primary_target_path(
        project_json_path=project_json,
        output_dir=output_dir,
    )
    assert real_target is not None
    real_target.parent.mkdir(parents=True, exist_ok=True)
    real_target.write_text("print('disk')\n", encoding="utf-8")

    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.workspace_actions.get_codegen_llm_status",
        _available_status,
    )
    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.workspace_actions.create_chat_backend",
        lambda **kwargs: _FakeBackend(
            lambda **_kwargs: {
                "success": True,
                "text": "```python\nprint('preview from final text')\n```",
                "runtime_backend": "openhands",
            }
        ),
    )

    result = run_codegen_edit_action(
        settings_manager=_SETTINGS_MANAGER,
        project_json=project_json,
        output_dir=output_dir,
        current_code="print('unsaved')\n",
        edit_message="добавь лог",
        include_guides=False,
        include_project_json=True,
        extra_guide_paths=[],
        target_file=real_target,
        dry_run=True,
    )

    assert result.success is True
    assert result.validation_failed is True
    assert result.code == ""
    assert result.failed_code == "```python\nprint('preview from final text')\n```"
    assert real_target.read_text(encoding="utf-8") == "print('disk')\n"
