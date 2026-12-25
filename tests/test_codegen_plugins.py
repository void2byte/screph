"""Code-owned plugin scopes and reviewed context; no model/provider dispatch."""
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QLabel

from test_codegen_initial_workspace import workspace_windows
from application_plugins.api import PluginContribution, PluginHandle
from ide_interaction.codegen.plugin_host import install_code_plugins
from ide_interaction.codegen import workspace_entry
from ide_interaction.codegen.agent_core.contracts import CodegenAttachmentContext, CodegenChatRequest
from ide_interaction.codegen.agent_core.workspace_context import CodegenWorkspaceContext


@pytest.fixture
def code_window(workspace_windows, monkeypatch, tmp_path):
    monkeypatch.setattr("application_plugins.catalog.load_contributions", lambda kind: ())
    root = tmp_path / "code"
    root.mkdir()
    window = workspace_windows.create(output_dir=root, workspace_only=True)
    return window, root


def test_code_port_preserves_dirty_buffer_and_confines_paths(code_window, tmp_path):
    window, root = code_window
    widget = window.codegen_widget
    file = root / "main.py"
    file.write_text("saved", encoding="utf-8")
    port = widget.code_workspace_owner.port()
    state = port.snapshot()
    assert state["task_kind"] == "code"
    first = port.open_file("main.py", expected_generation=state["generation"])
    widget._document_store.update_active_text("dirty code")
    again = port.open_file("main.py")
    assert first["document"]["document_id"] == again["document"]["document_id"]
    assert again["document"]["dirty"]
    assert widget.editor_session_controller.active_text() == "dirty code"
    assert file.read_text(encoding="utf-8") == "saved"
    assert "current_text" not in port.snapshot()["active_document"]
    for path in ("../outside.py", str(file.resolve()), "C:outside.py"):
        with pytest.raises(ValueError):
            port.open_file(path)


def test_stale_and_busy_code_ports_do_not_modify_composer(code_window, tmp_path):
    window, root = code_window
    widget = window.codegen_widget
    port = widget.code_workspace_owner.port()
    generation = port.snapshot()["generation"]
    with pytest.raises(RuntimeError, match="generation"):
        port.stage_task("task", expected_generation=generation + 1)
    original = widget._tasks.any_running
    widget._tasks.any_running = lambda: True
    try:
        with pytest.raises(RuntimeError, match="busy"):
            port.stage_task("task")
    finally:
        widget._tasks.any_running = original
    other = tmp_path / "other"
    other.mkdir()
    widget._output_dir = other
    with pytest.raises(RuntimeError, match="stale"):
        port.snapshot()
    assert not widget.chat_input.toPlainText()


def test_public_stage_preserves_draft_and_backend_permissions(code_window, monkeypatch):
    window, root = code_window
    widget = window.codegen_widget
    widget.chat_input.setPlainText("existing draft")
    before = (widget.codegen_chat_backend_combo.currentData(),
              widget.agent_tool_policy_combo.currentData(),
              widget.agent_terminal_approval_checkbox.isChecked())
    monkeypatch.setattr(workspace_entry, "_open_codegen_workspace", lambda *_args, **_kwargs: window)
    monkeypatch.setattr(workspace_entry, "_present", lambda _: None)
    receipt = workspace_entry.open_codegen_plugin_task(root, "new task", widget.settings_manager)
    assert receipt["opened"] and not receipt["task_submitted"]
    assert receipt["task_kind"] == "code"
    assert widget.chat_input.toPlainText() == "existing draft\n\nnew task"
    assert before == (widget.codegen_chat_backend_combo.currentData(),
                      widget.agent_tool_policy_combo.currentData(),
                      widget.agent_terminal_approval_checkbox.isChecked())


def test_code_host_mounts_revokes_and_drains_without_losing_visibility(code_window, qtbot):
    window, _root = code_window
    widget = window.codegen_widget
    widget.code_plugin_host.shutdown()
    widget.project_tabs.setTabVisible(1, False)
    state = {"busy": True, "stops": 0}
    def install(host):
        state["port"] = host.service("code.workspace")
        handle = PluginHandle(transition_blocker=lambda: "draining" if state["busy"] else None,
                              shutdown=lambda: state.update(stops=state["stops"] + 1))
        host.own_lifecycle(handle)
        host.add_widget(QLabel("Sidebar", host.parent), slot="code.sidebar")
        host.add_widget(QLabel("Panel", host.parent), slot="code.panel")
        host.add_action(QAction("Command", host.parent), slot="code.menu")
        return handle
    plugin = PluginContribution("test.code", "Code extension", install, frozenset({"code.files"}))
    manager = install_code_plugins(window, contributions=(plugin,))
    widget.code_plugin_host = manager
    assert not manager.errors
    assert widget.project_tabs.count() == 3
    assert not widget.project_tabs.isTabVisible(0)
    assert not widget.project_tabs.isTabVisible(1)
    completed = []
    widget.stop_background_tasks(done=lambda: completed.append(True))
    assert not completed and state["stops"] == 1
    with pytest.raises(RuntimeError, match="inactive"):
        state["port"].snapshot()
    state["busy"] = False
    qtbot.waitUntil(lambda: completed == [True])
    assert widget.project_tabs.count() == 2
    assert widget.project_tabs.isTabVisible(0)
    assert not widget.project_tabs.isTabVisible(1)


def test_code_tab_owner_visibility_changed_behind_plugin_gate_is_preserved(code_window):
    window, _root = code_window
    widget = window.codegen_widget
    widget.code_plugin_host.shutdown()
    manager = install_code_plugins(window, contributions=[PluginContribution(
        "test.visibility", "Visibility", lambda host: PluginHandle(),
        frozenset({"code.files", "code.objects"}))])
    widget.code_plugin_host = manager
    assert not manager.errors
    assert not widget.project_tabs.isTabVisible(0)
    assert not widget.project_tabs.isTabVisible(1)
    widget.project_tabs.setTabVisible(0, False)
    widget.project_tabs.setTabVisible(1, True)
    assert not widget.project_tabs.isTabVisible(1)  # Owner cannot waive plugin gate.
    manager.shutdown()
    assert not widget.project_tabs.isTabVisible(0)
    assert widget.project_tabs.isTabVisible(1)


def test_dirty_close_cancel_keeps_plugin_authority(code_window, monkeypatch):
    window, _root = code_window
    widget = window.codegen_widget
    manager = widget.code_plugin_host
    port = widget.code_workspace_owner.port()
    monkeypatch.setattr(widget, "request_close", lambda decided: decided(False))
    window.close()
    assert not manager.closed
    assert not getattr(widget, "_background_tasks_stopping", False)
    assert port.snapshot()["task_kind"] == "code"


def _prepared_context(tmp_path):
    from feedback.agent_context import PreparedTaskContext
    from ui_common.context_picker.contracts import ContextEnvelope
    root = tmp_path / "packet"
    root.mkdir()
    payload = {"format": "screph.reviewed-ui-context.v1", "draft_id": "test-draft",
               "revision": 3, "text": "Fix the reviewed UI",
               "context": ContextEnvelope().to_dict(), "media": []}
    document = json.dumps(payload, ensure_ascii=False).encode()
    (root / "context.json").write_bytes(document)
    receipt = {"path": str(root.resolve()), "document_sha256": sha256(document).hexdigest(),
               "draft_id": "test-draft", "revision": 3, "media_count": 0}
    return PreparedTaskContext(json.dumps(receipt).encode(), document, ())


def test_context_stage_is_fresh_metadata_attachment_without_gui_file_reads(code_window, tmp_path, monkeypatch):
    window, _root = code_window
    prepared = _prepared_context(tmp_path)
    opened = []
    def open_workspace(root, **_kwargs):
        opened.append(Path(root))
        window.codegen_widget._output_dir = Path(root)
        return window
    monkeypatch.setattr(workspace_entry, "_open_codegen_workspace", open_workspace)
    monkeypatch.setattr(workspace_entry, "_present", lambda _: None)
    monkeypatch.setattr("feedback.paths.get_feedback_dir", lambda: tmp_path / "feedback")
    monkeypatch.setattr(Path, "read_bytes", lambda _: pytest.fail("GUI reread"))
    receipt = workspace_entry.open_codegen_context_task(prepared=prepared, settings_manager=window.codegen_widget.settings_manager)
    assert receipt["opened"] and not receipt["task_submitted"]
    assert opened[0].is_dir() and opened[0].parent == tmp_path / "feedback" / "agent_tasks"
    attachments = window.codegen_widget.chat_attachment_controller
    paths = attachments.pending_paths
    assert [path.name for path in paths] == ["context.json"]
    assert attachments.expected_hashes_for(paths)[str(paths[0])] == prepared.receipt["document_sha256"]
    assert window.codegen_widget.chat_input.toPlainText() == prepared.payload["text"]


def test_reviewed_attachment_worker_rejects_changes_and_stages_exact_bytes(tmp_path):
    source = tmp_path / "approved.png"
    original = b"approved bytes"
    source.write_bytes(original)
    digest = sha256(original).hexdigest()
    context = CodegenAttachmentContext(path=str(source), expected_sha256=digest)
    request = CodegenChatRequest("system", "task", attachment_contexts=(context,))
    root = tmp_path / "workspace"
    root.mkdir()
    owner = CodegenWorkspaceContext(project_json=None, output_dir=root, settings_manager=None)
    paths = SimpleNamespace(workspace_root=root)
    staged = owner._stage_attachment_contexts(request, paths)
    assert staged[0].expected_sha256 == digest
    assert (root / staged[0].workspace_access_path).read_bytes() == original
    source.write_bytes(b"changed")
    with pytest.raises(ValueError, match="changed"):
        owner._stage_attachment_contexts(request, paths)


def test_approved_png_digest_reaches_worker_from_real_context_packet(code_window, tmp_path, monkeypatch):
    from feedback.agent_context import FrozenTaskContext
    from test_feedback_media import media_draft
    window, _root = code_window
    widget = window.codegen_widget
    draft, store = media_draft(tmp_path)
    prepared = FrozenTaskContext.from_draft(draft).publish_for_task(
        root=tmp_path / "packets", media_store=store)
    def open_workspace(root, **_kwargs):
        widget._output_dir = Path(root)
        return window
    monkeypatch.setattr(workspace_entry, "_open_codegen_workspace", open_workspace)
    monkeypatch.setattr(workspace_entry, "_present", lambda _: None)
    monkeypatch.setattr("feedback.paths.get_feedback_dir", lambda: tmp_path / "feedback")
    receipt = workspace_entry.open_codegen_context_task(prepared=prepared, settings_manager=widget.settings_manager)
    attachments = widget.chat_attachment_controller
    paths = attachments.consume()
    request = widget.agent_chat_controller.build_request(user_message=draft.text, extra_paths=paths)
    contexts = request.attachment_contexts
    assert len(contexts) == 2
    assert contexts[0].expected_sha256 == prepared.receipt["document_sha256"]
    assert contexts[0].preview_text == ""
    assert contexts[1].expected_sha256 == draft.media[0].sha256
    owner = CodegenWorkspaceContext(project_json=None, output_dir=Path(receipt["workspace_root"]), settings_manager=None)
    runtime = SimpleNamespace(workspace_root=Path(receipt["workspace_root"]))
    staged = owner._stage_attachment_contexts(request, runtime)
    assert all(item.access_mode == "staged_copy" for item in staged)
    png = Path(prepared.image_paths[0])
    assert (runtime.workspace_root / staged[1].workspace_access_path).read_bytes() == png.read_bytes()
    png.write_bytes(b"tampered after review")
    with pytest.raises(ValueError, match="changed"):
        owner._stage_attachment_contexts(request, runtime)


def test_reviewed_parent_redirect_before_send_never_drops_required_digest(code_window, tmp_path):
    import os
    window, root = code_window
    widget = window.codegen_widget
    approved_dir = tmp_path / "approved"
    approved_dir.mkdir()
    image = approved_dir / "reviewed.png"
    from test_feedback_media import png
    approved = png()
    image.write_bytes(approved)
    digest = sha256(approved).hexdigest()
    attachments = widget.chat_attachment_controller
    attachments.add_reviewed_paths([image], expected_sha256={str(image): digest})
    unapproved_dir = tmp_path / "unapproved"
    unapproved_dir.mkdir()
    (unapproved_dir / image.name).write_bytes(png(rows=(b"\0" + b"\x99\x20\x30" * 3) * 2))
    approved_dir.rename(tmp_path / "original-approved")
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(unapproved_dir), str(approved_dir))
    else:
        approved_dir.symlink_to(unapproved_dir, target_is_directory=True)
    try:
        from ide_interaction.codegen.gui.agent_request_builder import CodegenAgentRequestBuilder
        assert CodegenAgentRequestBuilder._dedupe_paths((unapproved_dir / image.name, image)) == (
            unapproved_dir / image.name, image)
        paths = attachments.consume()
        request = widget.agent_chat_controller.build_request(user_message="Inspect reviewed image", extra_paths=paths)
        assert request.attachment_contexts[0].expected_sha256 == digest
        owner = CodegenWorkspaceContext(project_json=None, output_dir=root, settings_manager=None)
        with pytest.raises(ValueError, match="links_rejected"):
            owner._stage_attachment_contexts(request, SimpleNamespace(workspace_root=root))
        assert not list(root.glob("**/*reviewed.png"))
    finally:
        # Unlink only the junction itself; the target is an independent fixture.
        if os.name == "nt":
            approved_dir.rmdir()
        else:
            approved_dir.unlink()


@pytest.mark.parametrize("busy_source", ["desktop", "runner"])
def test_port_busy_admission_matches_desktop_and_runner(code_window, monkeypatch, busy_source):
    window, root = code_window
    widget = window.codegen_widget
    (root / "main.py").write_text("saved", encoding="utf-8")
    port = widget.code_workspace_owner.port()
    with monkeypatch.context() as scoped:
        if busy_source == "desktop":
            scoped.setattr(widget.desktop_transition, "busy", True)
        else:
            scoped.setattr(widget._file_runner_manager, "active_status", lambda: {"is_running": True})
        assert port.snapshot()["busy"]
        for action in (lambda: port.stage_task("new draft"), lambda: port.open_file("main.py")):
            with pytest.raises(RuntimeError, match="busy"):
                action()
        assert not widget.chat_input.toPlainText()


def test_retargeted_cached_window_does_not_take_task_or_evict_replacement(
        workspace_windows, tmp_path, monkeypatch, qtbot):
    from shiboken6 import isValid
    from ide_interaction.codegen.gui import codegen_window
    monkeypatch.setattr("application_plugins.catalog.load_contributions", lambda kind: ())
    root_a = tmp_path / "A"
    root_a.mkdir()
    old = workspace_windows.create(output_dir=root_a, workspace_only=True, qtbot_track=False)
    replacement = workspace_windows.create(output_dir=root_a, workspace_only=True)
    created = iter((old, replacement))
    monkeypatch.setattr(codegen_window, "CodegenWindow", lambda **_kwargs: next(created))
    monkeypatch.setattr(workspace_entry, "_open_workspaces", {})
    monkeypatch.setattr(workspace_entry, "_present", lambda _: None)
    workspace_entry.open_codegen_plugin_task(root_a, "initial A", old.codegen_widget.settings_manager)
    root_b = tmp_path / "B"
    root_b.mkdir()
    old.codegen_widget._output_dir = root_b
    old.codegen_widget.chat_input.setPlainText("B draft")
    receipt = workspace_entry.open_codegen_plugin_task(root_a, "new A", old.codegen_widget.settings_manager)
    assert receipt["workspace_root"] == str(root_a.resolve())
    assert old.codegen_widget.chat_input.toPlainText() == "B draft"
    assert old.codegen_widget.code_workspace_owner.binding()[0] == str(root_b.resolve())
    assert replacement.codegen_widget.chat_input.toPlainText() == "new A"
    monkeypatch.setattr(old.codegen_widget, "request_close", lambda decided: decided(True))
    monkeypatch.setattr(old.codegen_widget, "has_open_documents", lambda: False)
    old.close()
    qtbot.waitUntil(lambda: not isValid(old))
    assert workspace_entry._open_codegen_workspace(root_a) is replacement
    workspace_entry.open_codegen_plugin_task(root_a, "same A", replacement.codegen_widget.settings_manager)
    assert replacement.codegen_widget.chat_input.toPlainText() == "new A\n\nsame A"
