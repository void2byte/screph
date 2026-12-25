import copy
import json
from types import SimpleNamespace

import pytest
import requests

from auth.chat.api import SupportChatApiError, SupportChatHttpClient
from auth.chat.session import SupportChatSession
from feedback.delivery_store import DeliveryStore
from feedback.draft import FeedbackDraft
from feedback.submission import Submission, validate_receipt
from ui_common.context_picker.contracts import Observation, Rect, TargetRef


SUPPORT = {"schema": "feedback-submission.v1", "context_schema": "feedback-context.v3",
           "context_schemas": ["feedback-context.v1", "feedback-context.v2", "feedback-context.v3"],
           "policy_revision": "metadata.v6", "supported_policy_revisions": ["ui-metadata.v1", "ui-metadata.v2", "metadata.v6"],
           "recipient_scope": "guest:opaque", "media": False,
           "max_observations": 16, "max_context_bytes": 131072}
BASE = "https://screph.com"


def draft():
    observation = Observation("one", TargetRef("ui", "main", "button"), "main",
                              "2026-09-26T00:00:00Z", "Button", Rect(0, 0, 10, 10),
                              '{"enabled":true,"kind":"button"}')
    return FeedbackDraft("Help é", observations=(observation,))


def result(submission):
    wire = submission.wire
    return {"receipt": {"schema": "feedback-receipt.v1", "key": wire["idempotency_key"],
                        "sha256": wire["sha256"], "recipient_scope": wire["recipient_scope"],
                        "status": "accepted", "thread_id": 1, "message_id": 7},
            "thread": {"id": 1, "messages": [{"id": 7}], "context_support": SUPPORT}}


def test_frozen_persisted_identity_survives_edits_restart_and_receipt_archive(tmp_path):
    value = draft()
    original = FeedbackDraft.from_dict(value.to_dict())
    submission = Submission.freeze(value, SUPPORT, BASE)
    store = DeliveryStore(tmp_path / "pending.json")
    store.save(submission)
    value.set_text("New")
    assert submission.wire["body"] == "Help é"
    assert DeliveryStore(store.path).load() == (submission, False)
    with pytest.raises(ValueError, match="unknown"):
        store.save(Submission.freeze(value, SUPPORT, BASE))
    receipt = result(submission)["receipt"]
    store.save(submission, receipt=receipt)
    store.save(Submission.freeze(value, SUPPORT, BASE))
    assert store.accepted_submission(Submission.freeze(original, SUPPORT, BASE)) == submission
    raw = store.path.read_text(encoding="utf-8")
    assert "access_token" not in raw and "guest_token" not in raw


def test_corrupt_store_and_competing_writes_fail_closed(tmp_path):
    from runtime.filesystem.locking import exclusive_file_lock
    store = DeliveryStore(tmp_path / "pending.json")
    submission = Submission.freeze(draft(), SUPPORT, BASE)
    with exclusive_file_lock(store.path.with_suffix(".lock")):
        with pytest.raises(OSError):
            store.save(submission)
    store.save(submission)
    data = json.loads(store.path.read_bytes())
    data["record"]["revision"] += 1
    store.path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="integrity"):
        store.load()
    with pytest.raises(ValueError):
        store.save(submission)


@pytest.mark.parametrize("field", ["key", "sha256", "recipient_scope", "status"])
def test_wrong_receipt_is_never_accepted(field):
    submission = Submission.freeze(draft(), SUPPORT, BASE)
    response = result(submission)
    response["receipt"][field] = "wrong"
    with pytest.raises(ValueError):
        validate_receipt(response, submission.wire)
    response = result(submission)
    response["thread"] = {"messages": []}  # replay after history deletion
    validate_receipt(response, submission.wire)


class Response:
    def __init__(self, payload, status=200):
        self.status_code = status
        self.headers = {}
        self.content = json.dumps(payload).encode()

    def iter_content(self, **kwargs):
        yield self.content

    def close(self):
        pass


@pytest.mark.parametrize("mode", ["guest", "profile"])
@pytest.mark.parametrize("case", ["missing", "scope", "timeout", "wrong_receipt", "accepted", "old_endpoint"])
def test_http_capability_and_receipt_gate(mode, case, monkeypatch):
    monkeypatch.setattr("auth.chat.api._sleep_before_retry", lambda attempt: None)
    submission = Submission.freeze(draft(), SUPPORT, BASE)
    calls = []
    support = copy.deepcopy(SUPPORT)
    if case == "scope":
        support["recipient_scope"] = "other-account"

    def request(**kwargs):
        calls.append(kwargs)
        if kwargs["method"] == "GET":
            return Response({"messages": [], "context_support": None if case == "missing" else support})
        assert kwargs["json"] == submission.wire
        assert kwargs["url"].endswith(f"/{mode}/support-chat/context-submissions/")
        if case == "timeout":
            raise requests.Timeout("synthetic")
        if case == "old_endpoint":
            return Response({}, 404)
        response = result(submission)
        if case == "wrong_receipt":
            response["receipt"]["sha256"] = "bad"
        return Response(response)

    client = SupportChatHttpClient(base_url=BASE, session=SimpleNamespace(request=request))
    auth = {"mode": mode, "guest_token": "guest-secret", "access_token": "profile-secret"}
    if case == "accepted":
        assert client.submit_context(auth, submission.wire)["receipt"] == result(submission)["receipt"]
    else:
        with pytest.raises(SupportChatApiError):
            client.submit_context(auth, submission.wire)
    # Only an answer that never came is repeated, with the same bytes.
    assert len(calls) == {"missing": 1, "scope": 1, "timeout": 3}.get(case, 2)


def session(tmp_path, monkeypatch, value=None):
    auth = SimpleNamespace(access_token="")
    auth.get_access_token_for_origin = lambda _origin: auth.access_token
    owner = SupportChatSession(auth_manager=auth, settings_manager=None,
                               draft=value or draft(), delivery_store=DeliveryStore(tmp_path / "pending.json"))
    owner.review_draft_for_current_account()
    owner._on_thread_loaded({"messages": [], "context_support": SUPPORT})
    monkeypatch.setattr(owner.controller, "submit_context", lambda submission: None)
    return owner


def test_support_names_the_object_which_only_an_agent_understands(qapp, tmp_path, monkeypatch):
    known = draft().observations[0]
    image = Observation("two", TargetRef("domain", "selector", '["menu","image","1f",""]', project_id="menu"), "main",
                        "2026-12-24T00:00:00Z", "Изображение", Rect(0, 0, 10, 10),
                        '{"height":10,"object_kind":"image","source":"canvas","width":10}', level="domain")
    owner = session(tmp_path, monkeypatch, FeedbackDraft("Help", observations=(known, image)))
    assert "«Изображение»" in owner.context_status and "Button" not in owner.context_status
    owner.draft.remove(image.id)
    assert owner.context_status == ""
    owner.cleanup()


def test_session_timeout_edit_retry_restart_and_exact_revision(qapp, tmp_path, monkeypatch):
    owner = session(tmp_path, monkeypatch)
    assert owner.send_draft()
    frozen = owner.pending_context_submission
    owner._on_error("chat.submit-context", {"code": "timeout"})
    owner.draft.set_text("Edited during unknown delivery")
    assert not owner.send_draft()
    assert owner.pending_context_submission == frozen
    restored = FeedbackDraft.from_dict(owner.draft.to_dict())
    owner.cleanup()
    owner = session(tmp_path, monkeypatch, restored)
    assert owner.pending_context_submission == frozen
    assert owner.retry_pending_context()
    owner.controller.context_submitted.emit(result(frozen))
    assert owner.pending_context_submission is None
    assert owner.draft.text == "Edited during unknown delivery"
    assert owner.send_draft()
    newer = owner.pending_context_submission
    assert newer.wire["idempotency_key"] != frozen.wire["idempotency_key"]
    owner.controller.context_submitted.emit(result(newer))
    assert not owner.draft.text and not owner.draft.observations
    owner.cleanup()


def test_session_bad_receipt_scope_switch_and_disk_failure_preserve_draft(qapp, tmp_path, monkeypatch):
    owner = session(tmp_path, monkeypatch)
    assert owner.send_draft()
    frozen = owner.pending_context_submission
    bad = result(frozen)
    bad["receipt"]["key"] = "wrong"
    owner.controller.context_submitted.emit(bad)
    assert owner.draft.observations and owner.pending_context_submission == frozen
    owner._on_thread_loaded({"messages": [], "context_support": {**SUPPORT, "recipient_scope": "other"}})
    assert not owner.retry_pending_context()
    owner._on_thread_loaded({"messages": [], "context_support": SUPPORT})
    owner.review_draft_for_current_account()
    assert owner.retry_pending_context()
    monkeypatch.setattr(owner._delivery.store, "save", lambda *args, **kwargs: (_ for _ in ()).throw(OSError()))
    owner.controller.context_submitted.emit(result(frozen))
    assert owner.draft.observations and owner.pending_context_submission == frozen
    owner.cleanup()


def test_archive_is_explicit_retains_snapshot_and_unlocks_new_draft(qapp, tmp_path, monkeypatch):
    owner = session(tmp_path, monkeypatch)
    assert owner.send_draft()
    frozen = owner.pending_context_submission
    owner.draft.set_text("A new report")
    assert not owner.send_draft()
    assert owner.archive_pending_context()
    assert owner.pending_context_submission is None
    archive = tmp_path / "delivery-archive" / (frozen.wire["idempotency_key"] + ".json")
    assert DeliveryStore(archive).load() == (frozen, False)
    assert owner.send_draft()
    assert owner.pending_context_submission.wire["body"] == "A new report"
    owner.cleanup()


def test_pending_panel_shows_frozen_snapshot_and_history_plain_summary(qtbot, tmp_path, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QLabel
    from auth.chat.message_history import SupportChatMessageBubble
    from auth.chat.widget import DeveloperSupportChatWidget
    owner = session(tmp_path, monkeypatch)
    view = DeveloperSupportChatWidget(auth_manager=owner._auth_manager, settings_manager=None, session=owner)
    qtbot.addWidget(view)
    assert view.send_button.isEnabled()
    view.send_button.click()
    frozen = owner.pending_context_submission
    # While the message is on its way nothing is asked; the question comes with a lost answer.
    assert view.delivery_panel.isHidden()
    owner.controller.error_occurred.emit("chat.submit-context", {"code": "timeout"})
    owner.draft.set_text("Changed after dispatch")
    assert json.loads(view.delivery_panel.preview.toPlainText()) == frozen.wire
    assert not view.delivery_panel.isHidden()
    bubble = SupportChatMessageBubble({"body": "Hi", "context_summary": {
        "schema": "feedback-context.v1", "observation_count": 1, "url": "javascript:bad"}})
    qtbot.addWidget(bubble)
    summary = bubble.findChild(QLabel, "supportContextSummary")
    assert summary.textFormat() == Qt.TextFormat.PlainText
    assert "javascript" not in summary.text()
    view.cleanup()
    owner.cleanup()


def test_corrupt_pending_at_start_blocks_every_send(qapp, tmp_path, monkeypatch):
    (tmp_path / "pending.json").write_text('{"corrupt":true}', encoding="utf-8")
    owner = session(tmp_path, monkeypatch)
    assert not owner.send_draft()
    owner.draft.clear()
    owner.draft.set_text("Legacy text")
    assert not owner.send_draft()
    assert "хранилище" in owner.context_status
    owner.cleanup()


def test_deeply_nested_pending_fails_closed_at_start(qapp, tmp_path, monkeypatch):
    (tmp_path / "pending.json").write_text("[" * 2000 + "0" + "]" * 2000, encoding="utf-8")
    owner = session(tmp_path, monkeypatch)
    assert not owner.send_draft()
    assert owner.draft.observations
    owner.cleanup()


def test_scope_change_during_acceptance_never_consumes_draft(qapp, tmp_path, monkeypatch):
    owner = session(tmp_path, monkeypatch)
    assert owner.send_draft()
    frozen = owner.pending_context_submission
    owner.controller._set_busy(True)
    owner._auth_manager.access_token = "profile-token"
    owner.set_account_state({"logged_in": True, "username": "another"})
    owner.controller.context_submitted.emit(result(frozen))
    assert owner.draft.observations and owner.draft.text == "Help é"
    assert owner.thread is None and owner.scope_review_required
    assert owner._delivery.store.accepted_submission(frozen) == frozen
    owner.controller._set_busy(False)
    owner.cleanup()


def test_downrev_helper_never_writes_context_command(qapp, tmp_path, monkeypatch):
    from PySide6.QtCore import QProcess
    owner = session(tmp_path, monkeypatch)
    controller = owner.controller
    writes = []
    controller._process = SimpleNamespace(state=lambda: QProcess.ProcessState.Running)
    controller._helper_ready = True
    controller._helper_capabilities = {"chat.send"}
    controller._queued_commands = [{"id": "one", "operation": "chat.submit-context", "payload": {}}]
    monkeypatch.setattr(controller, "_write_raw_command", writes.append)
    controller._flush_outgoing_queue()
    assert writes == []
    controller._process = None
    owner.cleanup()


def test_helper_context_operation_preserves_wire(monkeypatch):
    from auth.chat.helper_process import SupportChatHelperRunner
    from auth.chat.ipc_protocol import SupportChatRequest, protocol_description
    submission = Submission.freeze(draft(), SUPPORT, BASE)
    seen = []

    class Client:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def submit_context(self, auth, wire):
            seen.append((auth, wire))
            return result(submission)

    monkeypatch.setattr("auth.chat.helper_process.SupportChatHttpClient", Client)
    auth = {"mode": "guest", "guest_token": "synthetic"}
    request = SupportChatRequest("one", "chat.submit-context", {
        "auth": auth, "submission": submission.wire, "base_url": BASE})
    assert SupportChatHelperRunner()._dispatch(request) == result(submission)
    assert seen == [(auth, submission.wire)]
    assert "chat.submit-context" in protocol_description()["capabilities"]


def test_downrev_helper_still_allows_legacy_operations(qapp, tmp_path, monkeypatch):
    from auth.chat.ipc_protocol import PROTOCOL_VERSION, PROTOCOL_CAPABILITIES
    owner = session(tmp_path, monkeypatch)
    controller = owner.controller
    monkeypatch.setattr(controller, "_flush_outgoing_queue", lambda: None)
    controller._handle_protocol_description({"protocol": PROTOCOL_VERSION,
        "capabilities": list(PROTOCOL_CAPABILITIES - {"chat.submit-context"})})
    assert controller._helper_ready
    owner.cleanup()
