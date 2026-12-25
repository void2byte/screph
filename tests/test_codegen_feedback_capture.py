"""Exact explicit code snapshots and private lease-bound draft attachment."""

from dataclasses import replace
import hashlib
import json
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject

from feedback.code_policy import validate_code_metadata
from feedback.draft import FeedbackDraft
from ide_interaction.codegen.editor_documents import DocumentStore
from ide_interaction.codegen.editor_host.monaco_bridge import MonacoBridge
from ide_interaction.codegen.editor_host.monaco_qt_bridge import MonacoQtBridge
from ide_interaction.codegen.editor_host.selection_capture import SelectionCaptureService
from ide_interaction.codegen.feedback.integration import accept_observation
from ide_interaction.codegen.feedback.transport import FeedbackPublisher, FeedbackReceiver
from ui_common.context_picker.contracts import Observation, Rect, TargetRef, canonical_bytes
from test_codegen_navigation_transport import _bound_pair, session_paths


@pytest.fixture(autouse=True)
def qt_application(qapp):
    return qapp


def observation(text=" \t😀\r\nline \t "):
    host, document = "a" * 32, "b" * 32
    props = {"schema": "editor-feedback.v1", "host_token": host, "document_token": document,
        "generation": 1, "document_version": 2, "revision_status": "exact", "language": "python",
        "range": {"start_line": 1, "start_column": 1, "end_line": 2, "end_column": 8},
        "excerpt": text, "excerpt_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}
    return Observation("capture-1", TargetRef("code", "codegen", json.dumps([host, document], separators=(",", ":")),
        "1:2", "project-navigation-1"), "codegen:" + host, "2026-09-26T12:00:00Z", "Selected code",
        Rect(1, 2, 80, 20), canonical_bytes(props).decode(), level="code")


@pytest.fixture
def capture(qapp):
    store = DocumentStore()
    snapshot = store.open_document(" \t😀\r\nline \t ", file_path="private-file.py", clean=False)
    bridge = MonacoBridge(document_store=store)
    bridge.open_document_command(snapshot)
    bridge._ready = True
    store.set_active_selection(selected_text=snapshot.current_text, start=0,
        end=len(snapshot.current_text.encode("utf-16-le")) // 2)
    qt_bridge = MonacoQtBridge(monaco_bridge=bridge)
    commands = []
    host = SimpleNamespace(bridge=bridge, document_store=store, qt_bridge=qt_bridge,
                           _dispatch_command=commands.append)
    service = SelectionCaptureService(host)
    owner = QObject()
    results = []
    service.capture(lambda value, error: results.append((value, error)), owner=owner)
    request = commands[-1]["request"]
    payload = {key: request[key] for key in ("requestId", "documentId", "uri", "generation", "version", "documentVersion")}
    payload.update(success=True, range={"start_line": 1, "start_column": 1, "end_line": 2, "end_column": 8},
                   excerpt=snapshot.current_text)
    yield service, host, owner, commands, results, payload
    service.abandon()


def reply(host, payload):
    host.qt_bridge.postEvent(json.dumps({"type": "selectionCaptured", "payload": payload}))


def test_selection_capture_preserves_whitespace_and_never_locks_or_changes_buffer(capture):
    service, host, owner, commands, results, payload = capture
    before = host.document_store.snapshot()
    reply(host, payload)
    assert results[0][0]["excerpt"] == " \t😀\r\nline \t "
    assert results[0][1] == ""
    assert host.document_store.snapshot() == before
    assert [command["type"] for command in commands] == ["captureSelection"]
    reply(host, payload)
    assert len(results) == 1


def test_capture_rejects_newline_normalization(capture):
    service, host, owner, commands, results, payload = capture
    payload["excerpt"] = payload["excerpt"].replace("\r\n", "\n")
    reply(host, payload)
    assert results and results[0][0] is None and results[0][1]


def test_capture_rejects_another_valid_range_in_the_same_buffer(capture):
    service, host, owner, commands, results, payload = capture
    payload.update(range={"start_line": 2, "start_column": 1, "end_line": 2, "end_column": 8},
                   excerpt="line \t ")
    reply(host, payload)
    assert results and results[0][0] is None and results[0][1]


@pytest.mark.parametrize("change", ["switch", "edit", "generation", "close", "wrong_id", "oversize"])
def test_stale_or_malformed_selection_never_produces_observation(capture, change):
    service, host, owner, commands, results, payload = capture
    old = host.document_store.snapshot()
    if change == "switch":
        host.document_store.open_document("another dirty tab", clean=False)
    elif change == "edit":
        host.document_store.update_document_text(old.document_id, "new")
    elif change == "generation":
        host.bridge.open_document_command(old)
    elif change == "close":
        host.document_store.close_document(old.document_id, discard_dirty=True)
    elif change == "wrong_id":
        payload["documentId"] = "another"
    else:
        payload["excerpt"] = "x" * 8193
    reply(host, payload)
    assert results and results[0][0] is None and results[0][1]


def test_owner_destruction_and_timeout_reject_late_reply(capture):
    service, host, owner, commands, results, payload = capture
    from shiboken6 import delete
    delete(owner)
    reply(host, payload)
    assert results == []
    owner = QObject()
    service.capture(lambda value, error: results.append((value, error)), owner=owner)
    service.timer.timeout.emit()
    assert results == [(None, "Editor selection capture timed out.")]
    reply(host, payload)
    assert len(results) == 1


def workspace():
    return SimpleNamespace(_closed=False, draft=FeedbackDraft(), present_observations=lambda ids: True)


def test_local_sink_is_idempotent_rejects_conflict_and_changed_draft():
    owner = workspace()
    context = {"draft_id": owner.draft.draft_id, "revision": owner.draft.revision}
    item = observation()
    assert accept_observation(owner, item, context) == "accepted"
    assert accept_observation(owner, item, context) == "already_accepted"
    with pytest.raises(ValueError, match="Conflicting"):
        accept_observation(owner, replace(item, label="Different"), context)
    with pytest.raises(ValueError, match="draft changed"):
        accept_observation(owner, replace(item, id="new"), context)
    assert owner.draft.observations == (item,)


def test_code_attachment_inserts_reference_into_an_existing_inline_draft(qtbot, tmp_path):
    from feedback.store import FeedbackStore
    from feedback.text_references import reference_ids
    from gui.feedback.workspace import FeedbackWorkspace
    owner = FeedbackWorkspace(None, store=FeedbackStore(tmp_path / "draft.json"))
    try:
        owner.show_review()
        owner._dialog.editor.setPlainText("Inspect code: ")
        from PySide6.QtGui import QTextCursor
        owner._dialog.editor.moveCursor(QTextCursor.MoveOperation.End)
        context = {"draft_id": owner.draft.draft_id, "revision": owner.draft.revision}
        item = observation()
        assert accept_observation(owner, item, context) == "accepted"
        assert reference_ids(owner.draft.text) == {item.id}
        assert owner.draft.delivery_context.observations == (item,)
        assert owner._dialog.editor.toPlainText() == "Inspect code: 1: Selected code"
    finally:
        owner.cleanup()


def test_broker_exact_receipt_and_duplicate_observation(tmp_path, session_paths):
    window, binding, client, adapter, opened = _bound_pair(tmp_path, session_paths)
    owner = workspace()
    binding._feedback_context = lambda: {"draft_id": owner.draft.draft_id, "revision": owner.draft.revision}
    binding._publish(force=True)
    receiver = FeedbackReceiver(binding, lambda item, context: accept_observation(owner, item, context))
    publisher = FeedbackPublisher(client, client)
    completions = []
    publisher.completed.connect(completions.append)
    try:
        context = binding._feedback_context()
        publisher.publish(observation(), context)
        receiver.poll()
        publisher.poll()
        assert completions == ["accepted"] and len(owner.draft.observations) == 1
        publisher.publish(observation(), context)
        receiver.poll()
        receiver.poll()
        publisher.poll()
        assert completions == ["accepted", "accepted"] and len(owner.draft.observations) == 1
        assert not adapter.revealed and not opened
    finally:
        receiver.close()
        client.close()
        binding.close()


def test_broker_changed_draft_or_lease_does_not_append(tmp_path, session_paths):
    window, binding, client, adapter, opened = _bound_pair(tmp_path, session_paths)
    owner = workspace()
    receiver = FeedbackReceiver(binding, lambda item, context: accept_observation(owner, item, context))
    publisher = FeedbackPublisher(client, client)
    try:
        context = {"draft_id": owner.draft.draft_id, "revision": owner.draft.revision}
        publisher.publish(observation(), context)
        owner.draft.set_text("Changed while capture was in transit")
        receiver.poll()
        publisher.poll()
        assert not owner.draft.observations
        publisher.publish(observation(), {**context, "revision": owner.draft.revision})
        binding.lease_token = "replacement"
        binding._publish(force=True)
        receiver.poll()
        publisher.poll()
        assert not owner.draft.observations
    finally:
        receiver.close()
        client.close()
        binding.close()


def test_code_policy_excludes_paths_and_requires_exact_digest():
    item = observation()
    props = json.loads(item.properties_json)
    validate_code_metadata(item.to_dict(), props)
    for field, value in (("uri", "file:///private.py"), ("document_token", "C:/private.py"),
                         ("excerpt_sha256", "0" * 64)):
        with pytest.raises(ValueError):
            validate_code_metadata(item.to_dict(), {**props, field: value})


def test_broker_cancellation_blocks_a_scanned_request(tmp_path, session_paths):
    window, binding, client, adapter, opened = _bound_pair(tmp_path, session_paths)
    owner = workspace()
    receiver = FeedbackReceiver(binding, lambda item, context: accept_observation(owner, item, context))
    publisher = FeedbackPublisher(client, client)
    try:
        publisher.publish(observation(), {"draft_id": owner.draft.draft_id, "revision": owner.draft.revision})
        request = publisher.pending
        selector, code = client._live_controls()
        publisher.cancel()
        receiver._consume(request.request_id, selector, code)
        assert client._store.get(request.request_id).status == "cancelled"
        assert not owner.draft.observations
    finally:
        receiver.close()
        client.close()
        binding.close()


def test_receiver_registers_only_on_the_existing_bound_main_workspace(tmp_path, session_paths):
    from ide_interaction.codegen.feedback.integration import bind_feedback_receiver
    window, binding, client, adapter, opened = _bound_pair(tmp_path, session_paths)
    owner = workspace()
    window._feedback_binding = SimpleNamespace(workspace=owner)
    window.canvas_controller = SimpleNamespace(data_manager=SimpleNamespace(current_project_id=client.project_id))
    try:
        bind_feedback_receiver(window, binding)
        receiver = binding._feedback_receiver
        bind_feedback_receiver(window, binding)
        assert binding._feedback_receiver is receiver
        assert binding._publish(force=True)["feedback_context"] == {
            "draft_id": owner.draft.draft_id, "revision": 0}
    finally:
        client.close()
        binding.close()


def test_code_action_uses_exact_main_draft_and_never_publishes_local_document_id():
    from PySide6.QtWidgets import QMainWindow
    from ide_interaction.codegen.feedback.integration import CodeFeedbackBinding
    window, main = QMainWindow(), QObject()
    owner, callbacks = workspace(), []
    main._feedback_binding = SimpleNamespace(workspace=owner)
    main.canvas_controller = SimpleNamespace(data_manager=SimpleNamespace(current_project_id="project-navigation-1"))
    navigation = SimpleNamespace(adapter=SimpleNamespace(main_window=main), client=None,
        index=SimpleNamespace(catalog=SimpleNamespace(project_id="project-navigation-1")),
        root="workspace", project_path="project")
    host = SimpleNamespace(selection_captures=SimpleNamespace(
        capture=lambda callback, **kwargs: callbacks.append(callback), cancel=lambda: None),
        bridge=SimpleNamespace(document_binding=lambda _: {"generation": 1}),
        editor=SimpleNamespace(widget=lambda: window))
    window.codegen_widget = SimpleNamespace(editor_session_controller=SimpleNamespace(host=host),
                                           code_navigation_controller=navigation)
    binding = CodeFeedbackBinding(window)
    result = {"document_id": "C:/secret/local-file.py", "generation": 1, "document_version": 2,
        "range": {"start_line": 1, "start_column": 1, "end_line": 1, "end_column": 8},
        "excerpt": "  code ", "language": "python"}
    try:
        binding.capture()
        assert not binding.action.isEnabled()
        callbacks.pop()(result, "")
        assert binding.action.isEnabled() and len(owner.draft.observations) == 1
        item = owner.draft.observations[0]
        assert "secret" not in json.dumps(item.to_dict())
        assert json.loads(item.properties_json)["excerpt"] == "  code "
        binding.capture()
        owner.draft.set_text("Changed during capture")
        callbacks.pop()(result, "")
        assert len(owner.draft.observations) == 1
        navigation.index = None
        binding.capture()
        assert callbacks == []
        navigation.adapter = None
        binding.capture()
        assert callbacks == [] and len(owner.draft.observations) == 1
    finally:
        window.close()


def test_agent_context_and_generic_rpc_do_not_expose_code(tmp_path, session_paths, monkeypatch):
    from ide_interaction.codegen.agent_core.workspace_context import CodegenWorkspaceContext
    from ide_interaction.codegen import pro_agent_server
    window, binding, client, adapter, opened = _bound_pair(tmp_path, session_paths)
    publisher = FeedbackPublisher(client, client)
    try:
        publisher.publish(observation(), {"draft_id": "draft", "revision": 0})
        request = publisher.pending
        context = SimpleNamespace(action_request_store_path=session_paths.action_requests_dir,
                                  session_id=request.session_id, conversation_id="")
        assert CodegenWorkspaceContext._pending_action_requests(context) == []
        assert CodegenWorkspaceContext._action_request_context(context) == []
        from ide_interaction.codegen.agent_core.codex_tools import CodegenCodexTools
        context.conversation_id = request.conversation_id
        tool = SimpleNamespace(request=context)
        assert json.loads(CodegenCodexTools._action_request(tool, {"command": "list"}).text) == []
        with pytest.raises(ValueError):
            CodegenCodexTools._action_request(tool, {"command": "get", "request_id": request.request_id})
        with pytest.raises(ValueError, match="private"):
            CodegenCodexTools._action_request(tool, {"command": "create", "target": " FEEDBACK "})
        with pytest.raises(ValueError, match="private"):
            pro_agent_server.handle_codegen_action_requests_list({"targets": ["feedback"]})
        monkeypatch.setattr(pro_agent_server, "build_codegen_session_paths", lambda _: session_paths)
        with pytest.raises(ValueError, match="cannot be resolved"):
            pro_agent_server.handle_codegen_action_request_resolve({"session_id": request.session_id,
                "request_id": request.request_id, "action_kind": "feedback.attach_code"})
    finally:
        publisher.timer.stop()
        client.close()
        binding.close()
