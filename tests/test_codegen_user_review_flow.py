from pathlib import Path

from ide_interaction.codegen.agent_core.workspace_actions import run_codegen_generation_action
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


def _write_project_json(path: Path, *, name: str = "project"):
    path.write_text(
        '{"project_info":{"name":"' + name + '"},"gui_elements":[]}',
        encoding="utf-8",
    )


def test_generation_with_unrecognized_openhands_result_goes_to_user_review(monkeypatch, tmp_path):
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
                "text": "Это пояснение без готового кода.",
                "runtime_backend": "openhands",
            }
        ),
    )

    result = run_codegen_generation_action(
        settings_manager=_SETTINGS_MANAGER,
        project_json=project_json,
        output_dir=output_dir,
        user_message="создай скрипт",
        include_guides=False,
        include_project_json=True,
    )

    assert result.success is True
    assert result.validation_failed is True
    assert result.error_info["source"] == "workspace_change_validator"
    assert "workspace file" in result.error_info["error"].lower()
    assert result.failed_code == "Это пояснение без готового кода."


def test_generation_reads_openhands_created_primary_target(monkeypatch, tmp_path):
    project_json = tmp_path / "my_project.json"
    output_dir = tmp_path / "out"
    output_dir.mkdir()
    _write_project_json(project_json, name="my_project")

    target = resolve_codegen_primary_target_path(
        project_json_path=project_json,
        output_dir=output_dir,
    )
    assert target is not None

    script = "print('STATE: running')\nprint('STEP: complete')\n"

    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.workspace_actions.get_codegen_llm_status",
        _available_status,
    )

    def handler(**_kwargs):
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(script, encoding="utf-8")
        return {"success": True, "text": "done", "runtime_backend": "openhands"}

    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.workspace_actions.create_chat_backend",
        lambda **kwargs: _FakeBackend(lambda **handler_kwargs: handler(**handler_kwargs)),
    )

    result = run_codegen_generation_action(
        settings_manager=_SETTINGS_MANAGER,
        project_json=project_json,
        output_dir=output_dir,
        user_message="создай скрипт",
        include_guides=False,
        include_project_json=True,
    )

    assert result.success is True
    assert not result.validation_failed
    assert result.file_path == target
    assert result.code == script
