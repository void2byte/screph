from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from ide_interaction.agent_handoff_v2 import prepare_agent_handoff
from ide_interaction.agent_handoff_v2.adapters import load_and_validate_delivery_bundle
from ide_interaction.agent_handoff_v2.capture_resources import (
    CAPTURE_CONTEXT_ROLE, build_recording_delivery_resources,
)
from ide_interaction.agent_handoff_v2.control_store import ControlStore
from ide_interaction.agent_handoff_v2.errors import InvalidContractError
from screen_selector.capture.application.automation_context_exporter import AutomationContextExporter
from ide_interaction.code_mode_settings import InMemoryCodeModeSettingsAdapter
from tests.test_agent_handoff_v2 import _write_project


def _recording(root, mode="unfiltered"):
    root.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema_version": 1, "mode": "action_sequence",
        "recording_strategy": "action_sequence", "storage_mode": "disk",
        "session_started_at": "2026-09-22T10:00:00+00:00",
        "session_ended_at": "2026-09-22T10:01:00+00:00",
    }
    result = AutomationContextExporter().export(
        root, events=[{
            "event_id": "event-1", "action_id": "action-1", "type": "mouse_click",
            "time_ms": 123, "x": 40, "y": 50,
            "uia": {"source_event_id": "event-1", "status": "ok",
                    "ancestor_path_complete": True,
                    "target": {"name": "PRIVATE TITLE", "automation_id": "private-id",
                               "control_type": "ControlType.Button", "is_password": False},
                    "ancestors": [{"control_type": "ControlType.Window", "name": "Main Window"}]},
        }], frame_records=[], session_manifest=manifest, agent_export_mode=mode,
    )
    manifest["artifacts"] = {"automation_context": result.to_manifest_ref(root)}
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return result


def _edit(path, mutate):
    payload = json.loads(path.read_bytes())
    mutate(payload)
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_selected_recording_reaches_verified_startup_bundle(tmp_path):
    recording = tmp_path / "recording"
    result = _recording(recording)
    resources = build_recording_delivery_resources(recording)
    resource = resources[0]
    assert b"PRIVATE TITLE" in resource.data
    assert resource.availability == "startup" and resource.necessity == "required"
    # The queued resource is immutable even when its original export changes.
    result.agent_context_path.write_text("changed after freeze", encoding="utf-8")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    project = _write_project(workspace)
    preparation = prepare_agent_handoff(
        workspace=workspace, canonical_project_path=project, guide_paths=[],
        adapter_profile_id="generic_manual_bundle", objective="Implement the recorded actions",
        control_store=ControlStore(tmp_path / "control.sqlite"),
        projection_strategy_id="minimal_contract", delivery_resources=resources,
    )
    load_and_validate_delivery_bundle(transport_path=preparation.bundle.transport_path, workspace=workspace)
    paths = preparation.bundle.resource_paths(CAPTURE_CONTEXT_ROLE)
    assert len(paths) == 1 and paths[0] in preparation.bundle.attachment_paths
    assert paths[0].read_bytes() == resource.data
    assert "semantic_role=recorded_automation_context" in preparation.composer_message
    data = json.loads(paths[0].read_bytes())
    assert data["steps"][0]["event"]["uia"]["source_event_id"] == "event-1"
    assert data["frames_included"] is False
    assert "source_sha256" in data
    readiness = data["windows_ui_analysis"]["steps"][0]
    assert readiness["status"] == "candidate" and readiness["locator"]
    guides = preparation.bundle.resource_paths("windows_ui_runtime_guide")
    assert len(guides) == 1 and guides[0] in preparation.bundle.attachment_paths
    assert "WindowsUiClient" in guides[0].read_text(encoding="utf-8")
    assert not any("raw/events" in str(path) for path in preparation.bundle.attachment_paths)


def test_disabled_export_cannot_fall_back_to_stale_agent_or_raw(tmp_path):
    old = _recording(tmp_path, "unfiltered")
    _recording(tmp_path, "disabled")
    assert old.agent_context_path.is_file()  # exporter leaves local old files
    with pytest.raises(ValueError, match="no permitted"):
        build_recording_delivery_resources(tmp_path)


def test_context_from_another_export_is_rejected(tmp_path):
    first = _recording(tmp_path / "first")
    second = _recording(tmp_path / "second")
    first.agent_context_path.write_bytes(second.agent_context_path.read_bytes())
    with pytest.raises(ValueError, match="another export"):
        build_recording_delivery_resources(tmp_path / "first")


@pytest.mark.parametrize("mutation", [
    lambda p: p.update(agent_export_mode="disabled"),
    lambda p: p.update(recording_session={}),
    lambda p: p["steps"][0]["event"]["uia"].update(source_event_id="another-event"),
    lambda p: p["steps"].append(p["steps"][0].copy()),
])
def test_invalid_context_policy_or_identity_is_rejected(tmp_path, mutation):
    result = _recording(tmp_path)
    _edit(result.agent_context_path, mutation)
    with pytest.raises(ValueError):
        build_recording_delivery_resources(tmp_path)


def test_downstream_enrichment_keeps_titles_and_paths(tmp_path):
    result = _recording(tmp_path)
    _edit(result.agent_context_path, lambda p: p["steps"][0].update(
        action_cv={"target": {"name": "NEW PRIVATE TITLE", "path": "C:/private/file"}},
    ))
    raw = build_recording_delivery_resources(tmp_path)[0].data
    assert b"NEW PRIVATE TITLE" in raw and b"C:/private/file" in raw


def test_reference_escape_and_reparse_are_rejected(tmp_path, monkeypatch):
    from ide_interaction.agent_handoff_v2 import capture_resources as reader
    _recording(tmp_path)
    _edit(tmp_path / "manifest.json", lambda p: p["artifacts"]["automation_context"].update(
        agent_context="../private.json"))
    with pytest.raises(ValueError, match="no permitted"):
        reader.build_recording_delivery_resources(tmp_path)
    _recording(tmp_path)
    monkeypatch.setattr(reader, "_is_reparse_point", lambda path: path == tmp_path)
    with pytest.raises(ValueError, match="reparse"):
        reader.build_recording_delivery_resources(tmp_path)


def test_concurrent_export_update_is_rejected(tmp_path, monkeypatch):
    from ide_interaction.agent_handoff_v2 import capture_resources as reader
    result = _recording(tmp_path)
    original = reader.project_agent_context

    def change_after_read(*args):
        projected = original(*args)
        _edit(result.agent_context_path, lambda p: p.update(export_id="changed"))
        return projected

    monkeypatch.setattr(reader, "project_agent_context", change_after_read)
    with pytest.raises(ValueError):
        reader.build_recording_delivery_resources(tmp_path)


def test_oversized_context_rejected_without_reading_raw(tmp_path):
    result = _recording(tmp_path)
    result.agent_context_path.write_bytes(b" " * (8 * 1024 * 1024 + 1))
    with pytest.raises(InvalidContractError, match="byte limit"):
        build_recording_delivery_resources(tmp_path)


def test_explicit_command_bypasses_only_autostart_and_forwards_frozen_context(tmp_path, monkeypatch):
    from screen_selector.selector.application import code_tool_service as service
    _recording(tmp_path)
    resources = build_recording_delivery_resources(tmp_path)
    calls = []
    backend = SimpleNamespace(mode="generic_manual", display_name="Manual", is_enabled=lambda: True,
                              send_generation_request=lambda **kw: calls.append(kw) or tmp_path / "task.json")
    monkeypatch.setattr(service, "_resolve_backend", lambda h, *, selection=None: backend)
    monkeypatch.setattr(service, "_publish_dispatch_result", lambda *a: None)
    settings = InMemoryCodeModeSettingsAdapter()
    settings.set_setting("code.mode", "generic_manual")
    handler = SimpleNamespace(
        code_tool_autostart_enabled=False,
        main_window_ref=SimpleNamespace(
            settings_manager=settings,
            mode_transition_service=SimpleNamespace(current_mode="general"),
        ),
    )
    assert service.send_code_context(handler, str(tmp_path), "project.json").status == "skipped"
    result = service.send_code_context(handler, str(tmp_path), "project.json", explicit_request=True,
                                      delivery_resources=resources, objective="Recorded task", project_file_policy={"copy_categories": []})
    assert result.accepted
    assert calls[0]["delivery_resources"] == resources
    assert calls[0]["objective"] == "Recorded task"


@pytest.mark.parametrize(
    "mode, status, code",
    [(None, "failed", "backend_unavailable"), ("none", "skipped", "mode_disabled")],
)
def test_recording_without_target_does_not_prepare_files(tmp_path, monkeypatch, mode, status, code):
    from screen_selector.selector.application import recording_codegen_service as service

    def read(key, default, expected_type):
        assert (key, expected_type) == ("code.mode", str)
        if mode is None:
            raise TypeError("mode unavailable")
        return mode

    handler = SimpleNamespace(main_window_ref=SimpleNamespace(
        settings_manager=SimpleNamespace(get_setting=read),
        mode_transition_service=SimpleNamespace(current_mode="general"),
    ))
    results = []
    monkeypatch.setattr(service.code_tool_service, "_publish_dispatch_result", lambda h, r: results.append(r))
    monkeypatch.setattr(service, "handoff_jobs", lambda *_: pytest.fail("unexpected recording job"))
    location = SimpleNamespace(canonical_path=_write_project(tmp_path), workspace_root=tmp_path)
    service.prepare_recording_codegen(handler, tmp_path / "recording", location)
    assert [(r.status, r.code) for r in results] == [(status, code)]
    assert not getattr(handler, "_recording_codegen_pending", False)


@pytest.mark.parametrize("retire", ["none", "project", "close"])
def test_recording_worker_dispatches_only_for_active_project(qtbot, tmp_path, monkeypatch, retire):
    from PySide6.QtWidgets import QMainWindow
    from screen_selector.selector.application import recording_codegen_service as service
    window = QMainWindow()
    window.mode_transition_service = SimpleNamespace(current_mode="general")
    qtbot.addWidget(window)
    handler = SimpleNamespace(main_window_ref=window)
    project = _write_project(tmp_path)
    _recording(tmp_path / "recording")
    monkeypatch.setattr(service.code_tool_service, "_get_configured_code_tool_mode", lambda h: "generic_manual")
    monkeypatch.setattr(service, "_report", lambda *a: None)
    calls = []
    monkeypatch.setattr(service.code_tool_service, "send_code_context", lambda *a, **kw: calls.append(kw))
    service.prepare_recording_codegen(handler, tmp_path / "recording",
                                      SimpleNamespace(canonical_path=project, workspace_root=tmp_path))
    if retire == "project":
        handler._code_tool_handoff_epoch = 1
    elif retire == "close":
        window._selector_close_accepted = True
    if retire == "none":
        qtbot.waitUntil(lambda: getattr(handler, "_recording_ui_inspector", None) is not None, timeout=10000)
        assert not calls  # Reviewing/checking a recording does not start the agent.
        handler._recording_ui_inspector.accept()
    qtbot.waitUntil(lambda: not handler._recording_codegen_pending, timeout=10000)
    assert bool(calls) is (retire == "none")
    if calls:
        assert calls[0]["explicit_request"] is True
        assert calls[0]["delivery_resources"][0].semantic_role == CAPTURE_CONTEXT_ROLE


def test_recording_native_dispatch_keeps_desktop_presentation(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMainWindow
    from screen_selector.selector.application import code_tool_service as service
    from ide_interaction import codex_session_ui
    window = QMainWindow()
    window.mode_transition_service = SimpleNamespace(current_mode="general")
    qtbot.addWidget(window)
    handler = SimpleNamespace(main_window_ref=window)
    _recording(tmp_path / "recording")
    resources = build_recording_delivery_resources(tmp_path / "recording")
    calls, results = [], []

    class Backend:
        mode, display_name, last_presentation = "codex_cli", "Codex", "desktop"

        def send_generation_request(self, **kw):
            kw["checkpoint"]()
            calls.append(kw)
            return tmp_path / "draft.md"

    monkeypatch.setattr(service, "_resolve_backend", lambda h, *, selection=None: Backend())
    window.settings_manager = InMemoryCodeModeSettingsAdapter()
    window.settings_manager.set_setting("code.mode", "codex_cli")
    monkeypatch.setattr(service, "_publish_dispatch_result", lambda h, result: results.append(result))

    def unexpected(*args):
        raise AssertionError("Desktop draft must not open a custom session window")

    monkeypatch.setattr(codex_session_ui, "show_coding_session", unexpected)
    service.send_code_context(handler, str(tmp_path), str(_write_project(tmp_path)),
                              explicit_request=True, delivery_resources=resources, objective="Recording", project_file_policy={"copy_categories": []})
    qtbot.waitUntil(lambda: not handler._codex_cli_dispatch_pending, timeout=10000)
    assert results[-1].code == "desktop_draft_opened"
    assert calls[0]["delivery_resources"] == resources


def test_inspector_polling_uses_file_state_and_acceptance_rechecks_content(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMainWindow
    from screen_selector.selector.application import recording_codegen_service as service
    window = QMainWindow()
    window.mode_transition_service = SimpleNamespace(current_mode="general")
    qtbot.addWidget(window)
    handler = SimpleNamespace(main_window_ref=window)
    project = _write_project(tmp_path)
    _recording(tmp_path / "recording")
    monkeypatch.setattr(service.code_tool_service, "_get_configured_code_tool_mode", lambda h: "generic_manual")
    monkeypatch.setattr(service, "_report", lambda *a: None)
    dispatched = []
    monkeypatch.setattr(service.code_tool_service, "send_code_context", lambda *a, **kw: dispatched.append(kw))
    service.prepare_recording_codegen(handler, tmp_path / "recording",
                                      SimpleNamespace(canonical_path=project, workspace_root=tmp_path))
    qtbot.waitUntil(lambda: getattr(handler, "_recording_ui_inspector", None) is not None, timeout=10000)
    inspector = handler._recording_ui_inspector
    digests = []

    def changed_digest(path):
        digests.append(path)
        return ("changed content with same stat",)

    monkeypatch.setattr(service.code_tool_service, "_path_revision_token", changed_digest)
    qtbot.wait(250)  # More than two inspector timer ticks.
    assert digests == [] and inspector.isVisible()
    inspector.accept()
    assert digests == [project] and dispatched == []
    assert not handler._recording_codegen_pending


def test_recording_button_emits_request_and_follows_editor_availability(qtbot):
    from tests.test_selector_tools_panel import ToolsPanel
    panel = ToolsPanel()
    qtbot.addWidget(panel)
    panel.set_code_tool_view(editor_name="Screph Code", enabled=True)
    assert panel.recording_codegen_btn.objectName() == "recordingCodegenButton"
    with qtbot.waitSignal(panel.recording_codegen_requested):
        panel.recording_codegen_btn.click()
    panel.retranslate_ui()
    assert panel.recording_codegen_btn.text() == "Код по записи"
    panel.set_code_tool_view(editor_name="", enabled=False)
    assert not panel.recording_codegen_btn.isEnabled()


def test_project_change_during_recording_picker_does_not_send_old_project(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMainWindow
    from screen_selector.selector.application import recording_codegen_service as service
    window = QMainWindow()
    window.mode_transition_service = SimpleNamespace(current_mode="general")
    qtbot.addWidget(window)
    project = _write_project(tmp_path)
    window.canvas_controller = SimpleNamespace(current_project_file_path=str(project))
    handler = SimpleNamespace(main_window_ref=window)
    reports, calls = [], []
    monkeypatch.setattr(service, "_report", lambda *args: reports.append(args))
    monkeypatch.setattr(service, "prepare_recording_codegen", lambda *args: calls.append(args))

    def choose(*args):
        handler._code_tool_handoff_epoch = 1
        window.canvas_controller.current_project_file_path = "another-project.json"
        return str(tmp_path / "recording")

    monkeypatch.setattr(service.QFileDialog, "getExistingDirectory", choose)
    service.choose_recording_for_codegen(handler)
    assert not calls and reports[-1][2] == "project_changed"


def test_composite_action_preserves_constituent_event_identity(tmp_path):
    from screen_selector.capture.application.automation_context_exporter import _build_task_steps
    steps = _build_task_steps([{
        "event_id": "grouped-event", "source_event_ids": ["press-1", "release-1", "press-2"],
        "type": "text_input", "text": "text", "time_ms": 10,
        "uia": {"source_event_id": "press-1", "status": "ok"},
    }], [])
    assert steps[0]["source_event_ids"] == ["grouped-event", "press-1", "release-1", "press-2"]
    result = _recording(tmp_path)
    _edit(result.agent_context_path, lambda p: p.update(steps=steps))
    projected = json.loads(build_recording_delivery_resources(tmp_path)[0].data)
    assert projected["steps"][0]["source_event_ids"] == steps[0]["source_event_ids"]
    assert projected["steps"][0]["event"]["uia"]["source_event_id"] == "press-1"


@pytest.mark.parametrize("ids", [[""], [None], ["valid", "  "]])
def test_missing_source_event_identity_is_rejected(tmp_path, ids):
    result = _recording(tmp_path)
    _edit(result.agent_context_path, lambda p: p["steps"][0].update(source_event_ids=ids))
    with pytest.raises(ValueError, match="source event identity"):
        build_recording_delivery_resources(tmp_path)
