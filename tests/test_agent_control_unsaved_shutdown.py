"""Exit through MCP never silently drops an unsaved Selector document."""
from types import SimpleNamespace

import pytest

from screen_selector.selector.application import project_save_flow_service as save_flow
from tests.test_agent_new_document import document, control, status  # noqa: F401
from tests.test_canvas_object_display_mode import canvas  # noqa: F401


@pytest.fixture
def exits(control):
    requested = []
    control.application.request_exit = lambda: requested.append(True)
    return requested


def revision(document):
    return document.inspect()["revision"]


def test_dirty_document_refuses_shutdown_without_effect(control, document, exits, qtbot):
    reply = control._execute("screph_app_shutdown", {})
    assert reply["status"] == "blocked" and reply["error_code"] == "agent.control.document_unsaved"
    assert reply["document"]["dirty"] is True
    assert "screph_app_save_document" in reply["next"]
    assert control._shutdown_requested_at is None
    qtbot.wait(400)
    assert exits == []
    assert control.status()["status"] == "ready"


def test_discard_needs_the_exact_revision(control, document, exits, qtbot):
    with pytest.raises(ValueError, match="shutdown_arguments_invalid"):
        control._execute("screph_app_shutdown", {"discard_unsaved": True})
    stale = control._execute("screph_app_shutdown", {"discard_unsaved": True, "expected_revision": "0" * 64})
    assert stale["error_code"] == "document.stale"
    reply = control._execute("screph_app_shutdown", {"discard_unsaved": True,
                                                     "expected_revision": revision(document)})
    assert reply["status"] == "shutdown_requested"
    qtbot.waitUntil(lambda: exits == [True])


def test_save_without_task_then_shutdown(control, document, exits, qtbot, monkeypatch, tmp_path):
    calls = []
    destination = (str(tmp_path), "hud", str(tmp_path / "hud.json"))

    def save(handler, **kwargs):
        calls.append(kwargs)
        handler.main_window_ref.mark_clean()
        return True

    monkeypatch.setattr(save_flow, "current_project_destination", lambda _handler: destination)
    monkeypatch.setattr(save_flow, "has_project_content", lambda _handler: True)
    monkeypatch.setattr(save_flow, "save_with_current_profile", save)
    stale = control._execute("screph_app_save_document", {"expected_revision": "0" * 64})
    assert stale["error_code"] == "document.stale" and calls == []
    operation = control._execute("screph_app_save_document", {"expected_revision": revision(document)})
    assert operation["state"] == "scheduled" and operation["kind"] == "save_project"
    # A running document operation also holds the exit.
    assert control._execute("screph_app_shutdown", {})["error_code"] == "document.operation_pending"
    qtbot.waitUntil(lambda: status(control, operation)["state"] == "completed")
    result = status(control, operation)
    assert result["status"] == "applied" and result["committed"] is True, result
    assert result["document"]["dirty"] is False
    assert calls == [{"default_project_dir": destination[0], "default_project_name": "hud",
                      "destination": destination, "agent_mode": True, "suppress_handoff": True}]
    assert control._execute("screph_app_shutdown", {})["status"] == "shutdown_requested"
    qtbot.waitUntil(lambda: exits == [True])


def test_failed_save_after_source_publication_reports_committed(control, document, monkeypatch, qtbot, tmp_path):
    destination = (str(tmp_path), "hud", str(tmp_path / "hud.json"))

    def save(handler, **_kwargs):
        handler._agent_save_canonical_committed = True
        return False

    monkeypatch.setattr(save_flow, "current_project_destination", lambda _handler: destination)
    monkeypatch.setattr(save_flow, "has_project_content", lambda _handler: True)
    monkeypatch.setattr(save_flow, "save_with_current_profile", save)
    operation = control._execute("screph_app_save_document", {"expected_revision": revision(document)})
    qtbot.waitUntil(lambda: status(control, operation)["state"] == "completed")
    result = status(control, operation)
    assert result["status"] == "failed" and result["error_code"] == "document.save_failed"
    assert result["committed"] is True and result["canonical_committed"] is True


def test_project_without_file_needs_a_task_to_choose_its_place(control, document):
    # The fixture's project path does not exist on disk: no in-place target.
    reply = control._execute("screph_app_save_document", {"expected_revision": revision(document)})
    assert reply["status"] == "blocked" and reply["error_code"] == "document.save_path_required"
    assert control._pending_document_operation is None


def test_active_task_blocks_save(control, document, monkeypatch):
    from ai_agent.external.control_tasks import ControlledTaskRecord
    monkeypatch.setattr(type(control), "_active", staticmethod(lambda _record: True))
    window = SimpleNamespace(controlled_task_status=lambda: {"status": "running", "error_code": ""})
    control._tasks["x"] = ControlledTaskRecord(window, "selector", "k7m2q9", objective="Mark buttons", client="Codex")
    try:
        with pytest.raises(ValueError, match="task_active") as refused:
            control._execute("screph_app_save_document", {"expected_revision": revision(document)})
        assert refused.value.details["active_task"]["agent"] == "Codex"
    finally:
        control._tasks.pop("x")
