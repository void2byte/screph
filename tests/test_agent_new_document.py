"""New Project keeps the Selector writer and its modal decision observable."""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, QTimer

from ai_agent.external.bootstrap import ApplicationControl
from ai_agent.external.client import ScrephClient
from screen_selector.selector.application import project_lifecycle_service as lifecycle
from screen_selector.selector.application.document_access import DocumentAccess
from screen_selector.selector.application.undo.project_undo_service import ProjectUndoService
from tests.test_canvas_object_display_mode import canvas, _source  # noqa: F401
from tests.test_agent_external_session import remote, payload
from ui_common.agent_dialogs import install_agent_dialogs


@pytest.fixture
def document(canvas, monkeypatch):
    window, controller = canvas.window, canvas.controller
    for key, value in vars(canvas.owner).items():
        setattr(window, key, value)
    controller.main_window_logic = window
    window.project_undo_service = ProjectUndoService(project_generation=0, parent=controller)
    window.unsaved_changes = False
    window.frame_bound_series_capture_controller = SimpleNamespace(reset_project_state=lambda: True)
    window._reset_undo_history_for_current_project = lambda *, initially_clean: window.project_undo_service.reset_for_document(
        controller._project_generation, initially_clean=initially_clean)
    def dirty():
        window.unsaved_changes = True
        window.project_undo_service.mark_external_dirty()
    def clean():
        window.unsaved_changes = False
        window.project_undo_service.mark_saved()
    window.mark_dirty, window.mark_clean = dirty, clean
    window.update_status_bar = lambda _message: None
    window.refresh_project_identity = lambda: None
    window.action_handler = SimpleNamespace(main_window_ref=window, save_elements=lambda: False)
    monkeypatch.setattr(controller.data_manager, "save_auto_save_now", lambda: (True, "test-autosave.json"))
    controller.set_image_source(_source())
    controller.current_project_file_path = "C:/saved/hud.json"
    window.mark_dirty()
    return DocumentAccess(window)


@pytest.fixture
def control(document, qapp, qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr("ai_agent.external.change_queue.START_SECONDS", 20.0)  # as on a machine without load
    application = QObject()
    application.app = qapp
    application.settings_manager = SimpleNamespace(get_setting=lambda key, default=None, expected_type=None: default)
    application.tray_app = SimpleNamespace(selector_window=document.window)
    directory = tmp_path / "control"
    directory.mkdir()
    broker = ApplicationControl(application, directory)
    broker._document_owner = (document.window, document)
    broker.mark_ready()
    yield broker
    broker.close()
    qtbot.waitUntil(lambda: not broker._cleanup.is_alive(), timeout=20000)


def schedule(control, document):
    return control._execute("screph_app_new_document", {"expected_revision": document.inspect()["revision"]})


def status(control, operation):
    return control._execute("screph_app_document_operation_status", {"operation_id": operation["operation_id"]})


@pytest.mark.parametrize("decision,expected", [("discard", "applied"), ("cancel", "cancelled")])
def test_actual_owner_reset_and_cancel_have_distinct_readback(document, monkeypatch, decision, expected):
    before = document.inspect()
    monkeypatch.setattr(lifecycle, "_prompt_new_project_decision", lambda _handler: decision)
    result = document.new(before["revision"])
    assert result["status"] == expected, result
    assert result["committed"] is (decision == "discard")
    if decision == "discard":
        assert result["document"]["project_id"] != before["project_id"]
        assert result["document"]["source"] is None
        assert result["document"]["project_path"] == ""
        assert result["document"]["project_generation"] > before["project_generation"]
    else:
        assert document.inspect() == before


@pytest.mark.parametrize("mutation", ["modal", "save", "suspend"])
def test_late_document_changes_revoke_reset(document, monkeypatch, mutation):
    before = document.inspect()
    calls = []
    def decision(_handler):
        if mutation == "modal":
            document.canvas.current_project_file_path = "C:/saved/changed.json"
        return "save" if mutation == "save" else "discard"
    monkeypatch.setattr(lifecycle, "_prompt_new_project_decision", decision)
    def save():
        document.window.mark_clean()
        return True
    document.window.action_handler.save_elements = save
    if mutation == "suspend":
        monkeypatch.setattr(lifecycle, "_suspend_project_bound_async_work", lambda *_a, **_k: document.window.mark_clean())
    monkeypatch.setattr(lifecycle, "_apply_project_reset", lambda *_a, **_k: calls.append(True))
    result = document.new(before["revision"])
    assert result["status"] == "blocked" and result["error_code"] == "document.stale"
    assert not result["committed"] and not calls
    assert document.inspect()["project_id"] == before["project_id"]


@pytest.mark.parametrize("effect,expected", [("noop", "noop"), ("partial", "failed"), ("exception", "failed")])
def test_noop_and_partial_reset_never_claim_applied(document, monkeypatch, effect, expected):
    monkeypatch.setattr(lifecycle, "_prompt_new_project_decision", lambda _handler: "discard")
    def reset(*_args, **_kwargs):
        if effect == "noop":
            return True
        document.canvas.data_manager.reset_for_new_project()
        if effect == "exception":
            raise RuntimeError("partial reset")
        return False
    monkeypatch.setattr(lifecycle, "_apply_project_reset", reset)
    result = document.new(document.inspect()["revision"])
    assert result["status"] == expected
    assert result["committed"] is (False if effect == "noop" else None)
    assert not lifecycle.new_project_in_progress(document.window)


def test_native_new_cannot_reenter_owner_modal(document, monkeypatch):
    nested = []
    def decision(handler):
        nested.append(lifecycle.initiate_new_project(handler))
        return "cancel"
    monkeypatch.setattr(lifecycle, "_prompt_new_project_decision", decision)
    assert document.new(document.inspect()["revision"])["status"] == "cancelled"
    assert nested[0].error_code == "document.new_project_busy"


def test_modal_decision_cannot_outlive_transport_authority(document, monkeypatch):
    current = [True]
    def check_current():
        if not current[0]:
            raise ValueError("agent.control.closed")
    def decision(_handler):
        current[0] = False
        return "discard"
    before = document.inspect()
    monkeypatch.setattr(lifecycle, "_prompt_new_project_decision", decision)
    result = document.new(before["revision"], check_current=check_current)
    assert result["status"] == "blocked" and result["error_code"] == "agent.control.closed"
    assert document.inspect() == before


def test_admission_rejects_stale_active_task_and_recording_before_reset(control, document, monkeypatch):
    assert control._execute("screph_app_new_document", {"expected_revision": "0" * 64})["error_code"] == "document.stale"
    assert not control._document_operations
    from ai_agent.external.control_tasks import ControlledTaskRecord
    control._tasks["active"] = ControlledTaskRecord(SimpleNamespace(
        controlled_task_status=lambda: {"busy": True}, cancel_controlled_task=lambda: None,
        controlled_workspace_ready=lambda: {"drained": False, "window_closed": False}), "selector", "k7m2q9")
    with pytest.raises(ValueError, match="agent.control.task_active"):
        schedule(control, document)
    control._tasks.clear()
    document.window.recording_state = lambda: "recording"
    monkeypatch.setattr(lifecycle, "_prompt_new_project_decision", lambda _: pytest.fail("must not prompt while recording"))
    result = document.new(document.inspect()["revision"])
    assert result["error_code"] == "document.owner_blocked" and result["committed"] is False
    with pytest.raises(ValueError, match="document.operation_unknown"):
        status(control, {"operation_id": "a" * 32})


@pytest.mark.parametrize("change,code", [("revision", "document.stale"), ("owner", "document.owner_changed"),
                                        ("task", "agent.control.task_active"), ("close", "agent.control.closed")])
def test_queued_transition_rechecks_owner_and_is_discoverable(control, document, qtbot, monkeypatch, change, code):
    calls = []
    monkeypatch.setattr(lifecycle, "_prompt_new_project_decision", lambda _handler: calls.append(True) or "cancel")
    operation = schedule(control, document)
    assert operation["state"] == "scheduled" and not operation["dispatched"]
    # Recover a lost response from the instance status rather than repeating New.
    assert control.status()["document_operations"][-1]["operation_id"] == operation["operation_id"]
    duplicate = schedule(control, document)
    assert duplicate["error_code"] == "document.operation_pending"
    assert duplicate["operation_id"] == operation["operation_id"]
    if change == "revision":
        document.window.mark_clean()
    elif change == "owner":
        control.application.tray_app.selector_window = object()
    elif change == "task":
        from ai_agent.external.control_tasks import ControlledTaskRecord
        control._tasks["active"] = ControlledTaskRecord(SimpleNamespace(
            controlled_task_status=lambda: {"busy": True}, cancel_controlled_task=lambda: None,
            controlled_workspace_ready=lambda: {"drained": False, "window_closed": False}), "selector", "k7m2q9")
    else:
        control.close()
    qtbot.waitUntil(lambda: status(control, operation)["state"] == "completed")
    observed = status(control, operation)
    assert observed["error_code"] == code and observed["committed"] is False
    assert not observed["dispatched"] and not calls
    assert control._pending_document_operation is None


def test_pending_new_excludes_open_document_and_task(control, document):
    schedule(control, document)
    with pytest.raises(ValueError, match="document.operation_pending"):
        control._execute("screph_app_open_document", {
            "path": "C:/x.png", "kind": "image", "sha256": "0" * 64,
            "expected_revision": document.inspect()["revision"]})
    with pytest.raises(ValueError, match="document.operation_pending"):
        control._execute("screph_app_open_task", {"idempotency_key": "new", "objective": "Inspect"})
    control.close()  # Cancel before pytest-qt drains the scheduled modal callback.


def test_http_returns_before_modal_and_dialog_reply_keeps_domain_result_separate(control, document, qapp, qtbot):
    install_agent_dialogs(qapp)
    client = ScrephClient(control.descriptor)
    before = document.inspect()
    def workflow():
        receipt = payload(client.tool("screph_app_new_document", {"expected_revision": before["revision"]}))
        assert receipt["state"] == "scheduled"
        running = payload(client.tool("screph_app_document_operation_status", {"operation_id": receipt["operation_id"]}))
        assert running["state"] == "running"
        dialogs = payload(client.tool("screph_app_dialogs"))["dialogs"]
        snapshot = next(row for row in dialogs if row["title"] == "Новый проект")
        assert "несохранённые изменения" in snapshot["text"]
        action = next(row for row in snapshot["actions"] if row.get("role") == "DestructiveRole")
        dialog_receipt = payload(client.tool("screph_app_dialog_respond", {
            "dialog_id": snapshot["dialog_id"], "expected_revision": snapshot["revision"],
            "action_id": action["action_id"]}))
        assert dialog_receipt["state"] == "scheduled"
        return receipt
    # A failure inside the worker must not leave a modal trapping pytest.
    from PySide6.QtWidgets import QMessageBox
    timeout = QTimer(control)
    timeout.setSingleShot(True)
    timeout.timeout.connect(lambda: [widget.reject() for widget in qapp.topLevelWidgets()
                                    if isinstance(widget, QMessageBox) and widget.isVisible()])
    timeout.start(10000)
    try:
        receipt = remote(qtbot, workflow)
    finally:
        timeout.stop()
    qtbot.waitUntil(lambda: status(control, receipt)["state"] == "completed")
    result = status(control, receipt)
    assert result["status"] == "applied" and result["committed"] is True, result
    assert document.inspect()["source"] is None
    assert document.inspect()["project_id"] != before["project_id"]
