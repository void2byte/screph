"""A message that never left needs no decision; an unknown result is never forgotten."""

import json
from types import SimpleNamespace

import pytest
import requests

from auth.chat.api import SupportChatApiError, SupportChatHttpClient
from feedback.delivery_store import DeliveryStore
from feedback.draft import FeedbackDraft
from feedback.submission import Submission
from test_feedback_submission import BASE, SUPPORT, Response, draft, result, session


def submit(monkeypatch, *answers):
    """Post one frozen message; every answer is a response, a status or an exception."""
    monkeypatch.setattr("auth.chat.api._sleep_before_retry", lambda attempt: None)
    submission = Submission.freeze(draft(), SUPPORT, BASE)
    posts, answers = [], list(answers)

    def request(**kwargs):
        if kwargs["method"] == "GET":
            return Response({"messages": [], "context_support": SUPPORT})
        posts.append(json.dumps(kwargs["json"]))
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return Response(result(submission) if answer == 200 else {"detail": "why"}, answer)

    client = SupportChatHttpClient(base_url=BASE, session=SimpleNamespace(request=request))
    try:
        client.submit_context({"mode": "guest", "guest_token": "guest-secret"}, submission.wire)
        code = "accepted"
    except SupportChatApiError as error:
        code = error.code
    assert not answers and len(set(posts)) == 1
    return code


@pytest.mark.parametrize("answers,code", [
    ((200,), "accepted"),
    ((requests.Timeout("lost"), 200), "accepted"),
    ((503, 200), "accepted"),
    ((400,), "context_refused"),
    ((409,), "context_refused"),
    ((429,), "context_refused"),
    ((507,), "context_refused"),
    # The refusal of a repetition says nothing about the first copy.
    ((requests.Timeout("lost"), 401), "context_result_unknown"),
    ((502, 507), "context_result_unknown"),
    ((requests.Timeout("lost"), requests.Timeout("lost")), "timeout"),
    ((500, 500), "http_500"),
])
def test_result_of_the_post_is_refused_accepted_or_unknown(monkeypatch, answers, code):
    assert submit(monkeypatch, *answers) == code


def test_failure_before_the_post_is_named_not_sent(monkeypatch):
    monkeypatch.setattr("auth.chat.api._sleep_before_retry", lambda attempt: None)

    def request(**kwargs):
        assert kwargs["method"] == "GET"
        raise requests.ConnectionError("offline")

    client = SupportChatHttpClient(base_url=BASE, session=SimpleNamespace(request=request))
    with pytest.raises(SupportChatApiError) as raised:
        client.submit_context({"mode": "guest", "guest_token": "guest-secret"},
                              Submission.freeze(draft(), SUPPORT, BASE).wire)
    assert raised.value.code == "context_not_sent"


def fail(owner, code):
    owner.controller.error_occurred.emit("chat.submit-context", {"code": code, "user_message": code})


def test_a_message_that_never_left_goes_back_to_the_draft(qapp, tmp_path, monkeypatch):
    owner = session(tmp_path, monkeypatch)
    withdrawn = []
    owner._delivery.withdrawn.connect(withdrawn.append)
    assert owner.send_draft()
    key = owner.pending_context_submission.wire["idempotency_key"]
    fail(owner, "context_not_sent")
    assert owner.pending_context_submission is None and owner._delivery.inflight is None
    assert withdrawn == [key] and not (tmp_path / "pending.json").exists()
    assert owner.draft.text == "Help é" and owner.draft.observations
    # The corrected message leaves without any question about the first one.
    owner.draft.set_text("Corrected")
    assert owner.send_draft()
    assert owner.pending_context_submission.wire["body"] == "Corrected"
    owner.cleanup()


def test_an_unknown_result_stays_pending_through_later_refusals_and_a_restart(qapp, tmp_path, monkeypatch):
    owner = session(tmp_path, monkeypatch)
    assert owner.send_draft()
    frozen = owner.pending_context_submission
    fail(owner, "timeout")
    assert owner._delivery.inflight is None and owner._delivery.unresolved == frozen
    assert owner.retry_pending_context()
    assert owner._delivery.unresolved is None
    # The first attempt may have been accepted, so this refusal cannot remove the record.
    fail(owner, "context_refused")
    assert owner._delivery.unresolved == frozen
    restored = FeedbackDraft.from_dict(owner.draft.to_dict())
    owner.cleanup()

    owner = session(tmp_path, monkeypatch, restored)
    calls = []
    monkeypatch.setattr(owner.controller, "submit_context", calls.append)
    assert owner._delivery.unresolved == frozen and calls == []
    assert owner.retry_pending_context()
    fail(owner, "context_not_sent")
    assert owner._delivery.unresolved == frozen and calls == [frozen]
    assert DeliveryStore(tmp_path / "pending.json").load() == (frozen, False)
    assert owner.archive_pending_context()
    assert owner._delivery.inflight is None and owner.pending_context_submission is None
    owner.cleanup()


def test_an_error_before_the_helper_got_the_message_is_not_a_lost_answer(qapp, tmp_path, monkeypatch):
    owner = session(tmp_path, monkeypatch)
    monkeypatch.setattr(owner.controller, "submit_context", lambda submission: owner.controller.error_occurred.emit(
        "chat.submit-context", {"code": "helper_process_error"}))
    assert not owner.send_draft()
    assert owner.pending_context_submission is None and owner.draft.observations
    # The same error later means that the helper has died with the message in its hands.
    monkeypatch.setattr(owner.controller, "submit_context", lambda submission: None)
    assert owner.send_draft()
    fail(owner, "helper_process_error")
    assert owner._delivery.unresolved is not None
    owner.cleanup()


@pytest.mark.parametrize("change", [lambda draft: draft.clear(), lambda draft: draft.set_text("Another")])
def test_a_refused_message_is_kept_when_the_draft_no_longer_holds_it(qapp, tmp_path, monkeypatch, change):
    owner = session(tmp_path, monkeypatch)
    assert owner.send_draft()
    frozen = owner.pending_context_submission
    change(owner.draft)
    fail(owner, "context_refused")
    assert owner._delivery.unresolved == frozen
    assert owner.retry_pending_context()
    owner.cleanup()


def test_a_failed_removal_keeps_the_record_and_an_error_of_another_operation_changes_nothing(
        qapp, tmp_path, monkeypatch):
    owner = session(tmp_path, monkeypatch)
    assert owner.send_draft()
    frozen = owner.pending_context_submission
    owner.controller.error_occurred.emit("chat.fetch", {"code": "context_not_sent"})
    assert owner._delivery.inflight == frozen

    def refuse(_submission):
        raise OSError("locked")

    monkeypatch.setattr(owner._delivery.store, "withdraw", refuse)
    fail(owner, "context_refused")
    assert owner._delivery.unresolved == frozen
    owner.cleanup()


def test_an_accepted_message_leaves_no_record_that_an_older_program_cannot_read(qapp, tmp_path, monkeypatch):
    owner = session(tmp_path, monkeypatch)
    assert owner.send_draft()
    frozen = owner.pending_context_submission
    owner.controller.context_submitted.emit(result(frozen))
    store = DeliveryStore(tmp_path / "pending.json")
    assert not store.path.exists() and store.accepted_submission(frozen) == frozen
    # A stop just before the removal leaves the record, and the person can still repeat it.
    store.save(frozen)
    assert store.load() == (frozen, False)
    owner.cleanup()


def test_an_unreadable_record_can_be_moved_out_of_the_way(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from auth.chat.widget import DeveloperSupportChatWidget

    monkeypatch.setattr("auth.chat.context_panel.show_non_blocking_message_box",
                        lambda *_args, on_button, **_values: on_button(QMessageBox.StandardButton.Yes))
    (tmp_path / "pending.json").write_text('{"corrupt":true}', encoding="utf-8")
    owner = session(tmp_path, monkeypatch)
    sent = []
    monkeypatch.setattr(owner.controller, "send_message", lambda body, **_values: sent.append(body))
    view = DeveloperSupportChatWidget(auth_manager=owner._auth_manager, settings_manager=None, session=owner)
    qtbot.addWidget(view)
    owner.draft.clear()
    owner.draft.set_text("Plain text")
    assert not owner.send_draft() and not sent
    panel = view.delivery_panel
    assert not panel.isHidden() and "хранилище" in panel.label.text()
    assert panel.retry.isHidden() and panel.details.isHidden() and not panel.archive.isHidden()
    panel.archive.click()
    assert panel.isHidden() and not (tmp_path / "pending.json").exists()
    kept, = (tmp_path / "delivery-archive").iterdir()
    assert kept.read_text("utf-8") == '{"corrupt":true}'
    assert owner.send_draft() and sent == ["Plain text"]
    view.cleanup()
    owner.cleanup()
