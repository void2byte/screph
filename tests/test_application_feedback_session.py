"""Focused Qt owner lifecycle and real helper IPC with controlled loopback HTTP."""

import pytest
from PySide6.QtCore import QProcess

from application_test_lab.feedback_fixture import FeedbackHTTPFixture, GuestSettings
from application_test_lab.feedback_scope import FeedbackTestScope
from auth.chat.controller import SupportChatController
from auth.chat.session import SupportChatSession
from feedback.delivery_store import DeliveryStore
from feedback.draft import FeedbackDraft
from feedback.store import FeedbackStore
from gui.feedback.workspace import FeedbackWorkspace
from ui_common.context_picker.contracts import Observation, Rect, TargetRef


@pytest.mark.parametrize("endpoint", ["http://example.test:1234", "https://other.test", "http://localhost:1234/path",
                                     "http://user@127.0.0.1:1234", "http://localhost:1234?token=x", 123])
def test_instance_endpoint_rejects_unapproved_origin(qapp, endpoint):
    with pytest.raises(ValueError):
        SupportChatController(auth_manager=None, settings_manager=None, api_base_url=endpoint)


def test_scope_restores_original_draft_routes_and_session_after_failure(qapp, tmp_path, monkeypatch):
    workspace = FeedbackWorkspace(None, store=FeedbackStore(tmp_path / "original.json"))
    workspace.draft.set_text("Original work")
    original = workspace.draft
    before = original.to_dict()
    old_persistence = workspace.persistence
    scope = FeedbackTestScope(workspace, tmp_path / "isolated", "http://127.0.0.1:54321", "a" * 32)
    assert workspace.draft is not original and workspace._session is scope.session
    workspace.draft.set_text("Disposable test")
    monkeypatch.setattr(scope.session, "cleanup", lambda: (_ for _ in ()).throw(RuntimeError("test")))
    try:
        with pytest.raises(RuntimeError, match="cleanup"):
            scope.close()
        assert workspace.draft is original and workspace.draft.to_dict() == before
        assert workspace.persistence is old_persistence
        assert workspace._session is None
        assert scope.cleanup_evidence["original_owner_restored"]
    finally:
        workspace.cleanup()


def test_real_helper_uses_instance_endpoint_and_repeats_identical_message(qtbot, tmp_path, monkeypatch):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "config"))
    fixture = FeedbackHTTPFixture()
    draft = FeedbackDraft()
    session = SupportChatSession(auth_manager=None, settings_manager=GuestSettings(fixture.guest_token),
                                 draft=draft, delivery_store=DeliveryStore(tmp_path / "pending.json"),
                                 api_base_url=fixture.base_url, test_guest_token=fixture.guest_token)
    errors = []
    session.error_occurred.connect(lambda operation, error: errors.append((operation, error)))
    process = None
    try:
        session.controller.refresh()
        qtbot.waitUntil(lambda: session.thread is not None or bool(errors), timeout=20000)
        assert session.thread is not None, errors
        assert session.controller.base_url == fixture.base_url
        process = session.controller._process
        assert process.state() == QProcess.ProcessState.Running
        draft.add_observations((Observation("test-one", TargetRef("ui", "main", "test.button"), "main",
            "2026-09-26T00:00:00Z", "Test", Rect(0, 0, 10, 10), '{"enabled":true,"kind":"button"}'),))
        draft.set_text("Controlled helper test")
        assert session.send_draft()
        frozen = session.pending_context_submission
        qtbot.waitUntil(lambda: not session.busy, timeout=15000)
        assert fixture.evidence()["counts"]["accepted"] == 1
        # The helper repeats a lost answer by itself, so the person is not asked about it.
        assert session.pending_context_submission is None and not errors, errors
        assert session._delivery.record[0].wire_bytes == frozen.wire_bytes
        assert session._delivery.record[1]
        assert not draft.observations and not draft.text
        assert fixture.evidence()["counts"]["post"] == 2
        assert fixture.evidence()["counts"]["accepted"] == fixture.evidence()["counts"]["replayed"] == 1
    finally:
        session.cleanup()
        fixture.close()
    assert process is not None and process.state() == QProcess.ProcessState.NotRunning
