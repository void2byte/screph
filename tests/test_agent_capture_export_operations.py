"""Capture tools expose exact schemas and terminal owner export evidence."""

from dataclasses import replace
import json
from threading import Event, Thread
from types import SimpleNamespace

import pytest
from PySide6.QtGui import QImage

from ai_agent import AIAgentRuntime, ActionRequest, AgentContextSnapshot
from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.external.session import ExternalAgentSession, external_catalog
from ai_agent.external.client import ScrephClient
from ai_agent.external.connection import write_connection
from ai_agent.history import AgentHistoryStore
from ai_agent.adapters.capture_schemas import capture_input_schemas, capture_export_specs
from ai_agent.contracts import ActionStatus
from runtime.agent_hosts.mcp_server import AuthenticatedLoopbackMcpServer
from screen_selector.capture.application import export_controller as export_module
from screen_selector.capture.application.export_controller import ExportController, ExportFramesRequest
from tests.test_capture_export_manifest import _FakeFrameManager, _FakeCaptureSettings
from tests.test_ai_agent_capture_core_mutations import _FakeCaptureWidget, _FakeSettingsManager


def _owner(qtbot):
    image = QImage(4, 3, QImage.Format.Format_RGB32)
    image.fill(0xff336699)
    owner = ExportController(_FakeFrameManager([image]), _FakeCaptureSettings())
    return owner


def _runtime(qtbot, tmp_path):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager({
        "ai_agent.enabled": True}),
        history_store=AgentHistoryStore(history_path=tmp_path / "history.jsonl",
                                       mirror_project_history=False, auto_save_turn_docs=False))
    for kind, schema in capture_input_schemas().items():
        runtime.action_router.registry._actions[kind] = replace(runtime.action_router.registry.get(kind), input_schema=schema)
    for spec in capture_export_specs():
        if runtime.action_router.registry.get(spec.kind) is None:
            runtime.action_router.registry.register(spec)
    widget = _FakeCaptureWidget(frame_count=1)
    widget._selection_snapshot = SimpleNamespace(selections=(), active=None)
    revision = {"timeline_id": "capture-fixture", "timeline_revision": 0, "source_generation": 0}
    widget.temporal_source_service = SimpleNamespace(revision_snapshot=lambda: dict(revision))
    owner = _owner(qtbot)
    widget.controller.export_controller = owner
    runtime.attach("capture", widget)
    return runtime, owner, revision


def _rpc(qtbot, client, name, arguments):
    done, outcome = Event(), []
    def call():
        try:
            outcome.append(client.tool(name, arguments))
        except BaseException as exc:
            outcome.append(exc)
        finally:
            done.set()
    worker = Thread(target=call, daemon=True)
    worker.start()
    qtbot.waitUntil(done.is_set, timeout=10_000)
    worker.join()
    if isinstance(outcome[0], BaseException):
        raise outcome[0]
    assert not outcome[0].get("isError"), outcome[0]
    return json.loads(outcome[0]["content"][0]["text"])


@pytest.mark.parametrize("outcome", ["completed", "failed", "cancelled"])
def test_external_http_png_export_requires_review_then_publishes_terminal_files(qtbot, tmp_path, monkeypatch, outcome):
    runtime, owner, _revision = _runtime(qtbot, tmp_path)
    entered, release = Event(), Event()
    write = export_module._write_png_export
    if outcome != "completed":
        def controlled(*args, **kwargs):
            entered.set()
            assert release.wait(5)
            if outcome == "failed":
                raise OSError("late export failure over HTTP")
            return write(*args, **kwargs)
        monkeypatch.setattr(export_module, "_write_png_export", controlled)
    context = AgentContextSnapshot("capture", competence="capture", session_id="export-fixture")
    request = AgentChatRequest("export-turn", context.session_id, "Export one frame", invocation_context={"competence": "capture"})
    external = ExternalAgentSession(runtime, status_provider=lambda: {})
    external.begin_turn(request, context)
    results = []
    external.result.connect(results.append)
    server = AuthenticatedLoopbackMcpServer(server_name="capture-fixture", catalog=external_catalog, call_tool=external.call)
    try:
        with server:
            connection = tmp_path / "private" / "connection.json"
            write_connection(connection, server.config)
            client = ScrephClient(connection)
            tools = _rpc(qtbot, client, "screph_catalog", {})["tools"]
            names = {row["name"] for row in tools}
            assert {"capture.export_frames_png", "capture.export_status", "capture.cancel_export"} <= names
            destination = tmp_path / "png"
            proposal = _rpc(qtbot, client, "screph_call", {"name": "capture.export_frames_png",
                                                         "arguments": {"directory": str(destination)}})
            assert proposal["status"] == "preview"
            assert not destination.exists()
            qtbot.waitUntil(lambda: bool(results))
            action = results[0].proposed_actions[0]
            assert action["preview_token"]
            applied = runtime.apply_action(ActionRequest(action["kind"], action["input_payload"],
                context=context, confirmed=True, request_id=action["action_id"], preview_token=action["preview_token"]))
            assert applied.status is ActionStatus.APPLIED
            assert applied.output_payload["state"] == "pending"
            identity = applied.output_payload["job_id"]
            if outcome != "completed":
                qtbot.waitUntil(entered.is_set)
                if outcome == "cancelled":
                    runtime.action_router.adapters["capture"].cancel_owned_export(identity)
                release.set()
            external.begin_turn(replace(request, request_id="export-followup"), context)
            qtbot.waitUntil(lambda: owner.export_operation_status(identity)["state"] == outcome)
            observed = _rpc(qtbot, client, "screph_call", {"name": "capture.export_status", "arguments": {"job_id": identity}})
            assert observed["status"] == "applied", observed
            assert observed["output"]["state"] == outcome
            expected = ["frame_000001.png", "export_manifest.json"] if outcome == "completed" else []
            assert observed["output"]["files"] == expected
            assert all((destination / name).is_file() for name in observed["output"]["files"])
            assert (destination / "export_manifest.json").exists() is (outcome == "completed")
            forbidden = _rpc(qtbot, client, "screph_call", {"name": "capture.export_status", "arguments": {"job_id": "ffffffff-ffff-ffff-ffff-ffffffffffff"}})
            assert forbidden["error_code"] == "agent.capture.export_not_owned"
    finally:
        release.set()
        external.cancel()
        owner.cleanup()
        qtbot.waitUntil(lambda: not owner.is_exporting)
        qtbot.waitUntil(lambda: not external._cleanup_thread.is_alive())


@pytest.mark.parametrize("outcome", ["failed", "cancelled", "completed_after_cancel"])
def test_export_receipts_track_late_failure_cancel_and_commit(qtbot, tmp_path, monkeypatch, outcome):
    owner = _owner(qtbot)
    entered, release = Event(), Event()
    write = export_module._write_png_export
    def controlled(*args, **kwargs):
        if outcome == "completed_after_cancel":
            message = write(*args, **kwargs)
        entered.set()
        assert release.wait(5)
        if outcome == "failed":
            raise OSError("late export failure")
        return message if outcome == "completed_after_cancel" else write(*args, **kwargs)
    monkeypatch.setattr(export_module, "_write_png_export", controlled)
    try:
        operation = owner.start_png_export(ExportFramesRequest(export_dir=str(tmp_path / "png")))
        identity = operation["job_id"]
        assert operation["state"] == "pending"
        qtbot.waitUntil(entered.is_set)
        if outcome != "failed":
            assert owner.cancel_export_operation(identity)["state"] == "cancelling"
        release.set()
        qtbot.waitUntil(lambda: owner.export_operation_status(identity)["state"] not in {"pending", "cancelling"})
        terminal = owner.export_operation_status(identity)
        expected = "completed" if outcome == "completed_after_cancel" else outcome
        assert terminal["state"] == expected
        assert terminal["partial_files_possible"] is (expected != "completed")
        assert bool(terminal["files"]) is (expected == "completed")
        assert (tmp_path / "png" / "export_manifest.json").exists() is (expected == "completed")
    finally:
        release.set()
        owner.cleanup()
        qtbot.waitUntil(lambda: not owner.is_exporting)


def test_preview_rejects_source_replacement_and_payload_replay(qtbot, tmp_path):
    runtime, owner, revision = _runtime(qtbot, tmp_path)
    try:
        context = AgentContextSnapshot("capture", competence="capture")
        request = ActionRequest("capture.export_frames_png", {"directory": str(tmp_path / "png")}, context=context, request_id="preview")
        preview = runtime.preview_action(request)
        assert preview.preview_token
        revision["source_generation"] += 1
        changed = replace(request, confirmed=True, preview_token=preview.preview_token)
        assert runtime.apply_action(changed).error_code == "agent.capture.preview_stale"
        assert not owner.is_exporting
        assert runtime.apply_action(changed).error_code == "agent.capture.preview_stale"
    finally:
        owner.cleanup()


def test_host_stop_cancels_only_its_owned_export_and_waits_for_terminal(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QWidget
    from ai_agent.ui.task_job_wait import AgentTaskJobWait

    runtime, owner, _revision = _runtime(qtbot, tmp_path)
    entered, release = Event(), Event()
    write = export_module._write_png_export
    def controlled(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return write(*args, **kwargs)
    monkeypatch.setattr(export_module, "_write_png_export", controlled)
    host = QWidget()
    qtbot.addWidget(host)
    host.runtime = runtime
    host.context = AgentContextSnapshot("capture", competence="capture")
    host._task_state = SimpleNamespace(task_id="capture-stop")
    waiter = AgentTaskJobWait(host)
    try:
        request = ActionRequest("capture.export_frames_png",
            {"directory": str(tmp_path / "png")}, context=host.context, confirmed=True)
        preview = runtime.preview_action(request)
        result = runtime.apply_action(replace(request, preview_token=preview.preview_token))
        assert result.status is ActionStatus.APPLIED
        identity = result.output_payload["job_id"]
        qtbot.waitUntil(entered.is_set)
        waiter.start("capture.export_status", {"job_id": identity})
        waiter.cancel(cancel_owner=True)
        assert owner.export_operation_status(identity)["state"] == "cancelling"
        assert not waiter.active
        release.set()
        qtbot.waitUntil(lambda: owner.export_operation_status(identity)["state"] == "cancelled")
        assert not (tmp_path / "png" / "export_manifest.json").exists()
    finally:
        release.set()
        owner.cleanup()
        qtbot.waitUntil(lambda: not owner.is_exporting)


def test_capture_schemas_preserve_real_arguments_and_reject_extra_or_missing_fields():
    from jsonschema import Draft202012Validator, ValidationError

    schemas = capture_input_schemas()
    assert len(schemas) == 34
    for schema in schemas.values():
        Draft202012Validator.check_schema(schema)
        assert schema["additionalProperties"] is False
    for kind, arguments in (
        ("capture.export_frames_png", {}),
        ("capture.set_fps", {"fps": True}),
        ("capture.explain_state", {"invented": 1}),
        ("capture.select_source_draft", {"source_paths": [{"path": "image.png", "invented": 1}]}),
    ):
        with pytest.raises(ValidationError):
            Draft202012Validator(schemas[kind]).validate(arguments)
    Draft202012Validator(schemas["capture.select_source_draft"]).validate({
        "source_type": "camera", "camera_index": 0, "backend": "auto", "auto_start_stream": False})
    Draft202012Validator(schemas["capture.create_timeline_selection"]).validate({
        "start_frame": 0, "end_frame": 2, "label": "kept", "tags": ["manual"], "replace_existing": False})


def test_capture_mutation_requires_owner_preview_even_when_confirmed(qtbot, tmp_path):
    runtime, owner, _ = _runtime(qtbot, tmp_path)
    try:
        result = runtime.apply_action(ActionRequest("capture.export_frames_png",
            {"directory": str(tmp_path / "png")}, confirmed=True))
        assert result.error_code == "agent.capture.preview_required"
        assert not owner.is_exporting
        assert not (tmp_path / "png").exists()
    finally:
        owner.cleanup()


@pytest.mark.parametrize("changed", ["selected_action", "recording", "canvas", "export"])
def test_capture_import_preview_rejects_changed_effect_target(tmp_path, monkeypatch, changed):
    from screen_selector.selector.application.element_commands import ElementCommandService
    from screen_selector.cv.action_consumer.domain.manifests import ActionCvArtifactLayout
    from tests.test_ai_agent_capture_action_cv import _FakeCaptureWidget as ActionCapture
    capture = ActionCapture(source_type="screen", recording_strategy="action_sequence",
                            action_cv_dir=str(tmp_path / "recording"))
    revision = {"digest": "canvas-before"}
    monkeypatch.setattr(ElementCommandService, "capture_turn_revision",
                        lambda self: SimpleNamespace(digest=revision["digest"]))
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach("selector_main_window", SimpleNamespace(canvas_controller=SimpleNamespace()))
    runtime.attach("capture", capture)
    request = ActionRequest("capture.import_action_cv_project_graph", confirmed=True)
    preview = runtime.preview_action(request)
    assert preview.status is ActionStatus.PREVIEW, preview
    if changed == "selected_action":
        capture.controller.get_selected_timeline_track_item = lambda: {"payload": {"action_id": "different"}}
    elif changed == "recording":
        capture._action_cv_dir = str(tmp_path / "another-recording")
    elif changed == "canvas":
        revision["digest"] = "canvas-after"
    else:
        exports = ActionCvArtifactLayout.for_recording(capture._action_cv_dir).exports_dir
        exports.mkdir(parents=True)
        (exports / "project_graph_patch.json").write_text('{"changed":true}', encoding="utf-8")
    result = runtime.apply_action(replace(request, preview_token=preview.preview_token))
    assert result.error_code == "agent.capture.preview_stale"
