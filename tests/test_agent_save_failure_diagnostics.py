from types import SimpleNamespace
import json

from ai_agent.adapters.project_workflow import ProjectWorkflowAgentAdapter, project_workflow_specs
from ai_agent.contracts import ActionRequest, ActionStatus, AgentContextSnapshot
from screen_selector.selector.application import project_save_flow_service as owner
from tests.project_state_test_double import ProjectStateRecorder


def test_failed_owner_save_returns_current_report_and_clears_it_before_next_attempt(tmp_path, monkeypatch):
    report = {"artifact_validation_report": {"status": "failed", "asset_state_errors": [
        {"message": "feature_asset_source_hash_mismatch", "feature_id": "feature-1",
         "asset_ref": "features/feature-1/source_crop.png", "expected": "a" * 64,
         "actual": "b" * 64, "path": "C:/private/source.png"}
    ]}}
    manager = SimpleNamespace(
        set_current_save_profile_payload=lambda _: None,
        save_annotations=lambda **_: False,
        get_current_save_diagnostics=lambda: report,
    )
    canvas = SimpleNamespace(current_project_file_path="", data_manager=manager)
    window = SimpleNamespace(canvas_controller=canvas, project_state=ProjectStateRecorder())
    handler = SimpleNamespace(main_window_ref=window, _current_program_mode=lambda: "general")
    window.action_handler = handler
    canvas.main_window_ref = window
    commands = SimpleNamespace(capture_turn_revision=lambda: SimpleNamespace(digest="a" * 64))
    adapter = ProjectWorkflowAgentAdapter(canvas, element_commands=commands)
    context = AgentContextSnapshot(source="test", metadata={"delegated_output_root": str(tmp_path)})
    monkeypatch.setattr(owner, "has_project_content", lambda _: True)
    monkeypatch.setattr(owner, "_selected_ui_language", lambda _: "en_US")
    monkeypatch.setattr(owner, "_agent_guide_path_for_save", lambda **_: "unused.md")
    monkeypatch.setattr(owner, "migrate_existing_project", lambda *_args, **_kwargs: None)
    spec = project_workflow_specs()[0]
    args = {"name": "sample", "expected_revision": "a" * 64}

    def save():
        preview = adapter.preview(ActionRequest(kind=spec.kind, input_payload=args, context=context), spec)
        return adapter.apply(ActionRequest(kind=spec.kind, input_payload=args, context=context,
                                           preview_token=preview.preview_token), spec)

    failed = save()
    assert failed.status is ActionStatus.FAILED
    assert failed.error_code == "agent.project_workflow.save_failed"
    assert failed.output_payload["canonical_committed"] is False
    error = failed.output_payload["save_diagnostics"]["artifact_validation_report"]["asset_state_errors"][0]
    assert error["feature_id"] == "feature-1"
    assert error["expected"] == "a" * 64
    assert error["actual"] == "b" * 64
    assert error["asset_ref"] == "features/feature-1/source_crop.png"
    assert error["path"].startswith("[REDACTED_ABSOLUTE_PATH")
    assert report["artifact_validation_report"]["asset_state_errors"][0]["path"] == "C:/private/source.png"

    monkeypatch.setattr(owner, "has_project_content", lambda _: False)
    early_failure = save()
    assert early_failure.status is ActionStatus.FAILED
    assert early_failure.output_payload["save_diagnostics"] is None


def test_failed_save_of_open_flat_project_keeps_source_artifacts_available(tmp_path, monkeypatch):
    project = tmp_path / "sample"
    project.mkdir()
    source = project / "sample.json"
    original = json.dumps({"json_role": "canonical_project", "project_info": {"name": "sample"}})
    source.write_text(original, encoding="utf-8")
    artifacts = project / "sample_artifacts"
    artifacts.mkdir()
    image = artifacts / "source.png"
    image.write_bytes(b"original source material")
    attempts = []

    def fail_save(**kwargs):
        # Both the current Save and an already frozen autosave resolve these
        # paths until the canonical commit accepts a new source location.
        assert source.read_text("utf-8") == original
        assert image.read_bytes() == b"original source material"
        attempts.append(kwargs)
        return False

    manager = SimpleNamespace(set_current_save_profile_payload=lambda _: None,
                              save_annotations=fail_save,
                              get_auto_save_filepath=lambda: str(tmp_path / "autosave" / "autosave_session.json"),
                              get_current_save_diagnostics=lambda: {"error": "deliberate failure"})
    canvas = SimpleNamespace(current_project_file_path=str(source), data_manager=manager)
    window = SimpleNamespace(canvas_controller=canvas, project_state=ProjectStateRecorder())
    handler = SimpleNamespace(main_window_ref=window, _current_program_mode=lambda: "general")
    window.action_handler = handler
    canvas.main_window_ref = window
    commands = SimpleNamespace(capture_turn_revision=lambda: SimpleNamespace(digest="a" * 64))
    adapter = ProjectWorkflowAgentAdapter(canvas, element_commands=commands)
    context = AgentContextSnapshot(source="test", metadata={"delegated_output_root": str(tmp_path)})
    monkeypatch.setattr(owner, "has_project_content", lambda _: True)
    monkeypatch.setattr(owner, "_selected_ui_language", lambda _: "en_US")
    monkeypatch.setattr(owner, "_agent_guide_path_for_save", lambda **_: "unused.md")
    spec = project_workflow_specs()[0]
    args = {"name": "sample", "expected_revision": "a" * 64}
    preview = adapter.preview(ActionRequest(kind=spec.kind, input_payload=args, context=context), spec)
    result = adapter.apply(ActionRequest(kind=spec.kind, input_payload=args, context=context,
                                        preview_token=preview.preview_token), spec)
    assert result.status is ActionStatus.FAILED
    assert len(attempts) == 1
    assert source.read_text("utf-8") == original
    assert image.read_bytes() == b"original source material"
