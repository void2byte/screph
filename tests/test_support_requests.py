"""Requests in the support chat: transport, delivery after a message, cards and the composer."""

import base64
from dataclasses import replace
import json
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QProcess, Qt
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from auth.chat.api import SupportChatApiError, SupportChatHttpClient, sanitize_thread_payload
from auth.chat.controller import SupportChatController
from auth.chat.request_card import SupportRequestCard, status_text
from auth.chat.request_contract import possible_actions, read_capability, read_requests
from auth.chat.request_transport import run_request_operation
from auth.chat.session import SupportChatSession
from auth.chat.widget import DeveloperSupportChatWidget
from feedback.delivery_store import DeliveryStore
from feedback.draft import FeedbackDraft
from feedback.store import FeedbackStore
from runtime.program_changes.documents import MAX_SIGNED_BYTES, REQUEST_SCHEMA, new_request, read_request
from runtime.program_changes.store import ChangeStore
from tests.program_change_support import PROGRAM, DeveloperKey, program_copy
from tests.test_feedback_submission import SUPPORT, draft as context_draft, result as context_result
from ui_common.context_picker.runtime_identity import RuntimeIdentity
from utils import diagnostics_upload

BASE = "https://screph.com"
AI = {"provider": "Example", "country": "USA", "text_version": "1"}
CAPABILITY = {"schema": REQUEST_SCHEMA, "open_limit": 3, "ai": AI}
SHA = "ab" * 32


def request(number=214, status="received", **values):
    return {"number": number, "kind": "change", "status": status, "resolution": "", "state_version": 1,
            "title": "Hide the button", "note": "", "message_id": 1, "document_sha256": f"{number:064x}",
            "ai_consent": False, "feedback": "", "released_version": "", "duplicate_of": None, "change": None,
            "created_at": "2026-12-24T10:00:00Z", "updated_at": "2026-12-24T10:00:00Z", **values}


OFFERED = {"sha256": SHA, "size": 100, "offered_at": "2026-12-24T10:00:00Z"}


def message(number, body="Hide the button", role="user"):
    return {"id": number, "author_role": role, "body": body, "created_at": "2026-12-24T10:00:00Z",
            "attachment_image_url": "", "attachment_original_name": ""}


def thread(*messages, requests=(), ai=AI, **values):
    return sanitize_thread_payload({
        "id": 1, "status": "open", "messages": list(messages), "waiting_for_reply": False,
        "context_support": {**SUPPORT}, "change_requests": {**CAPABILITY, "ai": ai},
        "requests": list(requests), "deletion_requested_at": None, **values})


# --- Reading the answers of the site --------------------------------------------------------------


def test_answers_are_reduced_to_the_known_fields_and_a_strange_status_stays_text():
    odd = request(status="paused\u202e", surprise={"x": 1}, note="Line\nsecond\x00", title="T\n" * 100,
                  change={"sha256": "no", "size": 1}, duplicate_of=-1, ai_consent="yes")
    item, = read_requests([odd, {"number": "7"}, None, request(status=""), odd])
    assert "surprise" not in item and item["status"] == "paused"
    assert item["note"] == "Line\nsecond" and len(item["title"]) <= 120 and "\n" not in item["title"]
    assert item["change"] is None and item["duplicate_of"] is None and item["ai_consent"] is False
    assert possible_actions(item, ai=True) == ()
    assert status_text(item) == "paused"
    assert len(read_requests([request(number) for number in range(1, 60)])) == 30
    assert read_requests("nonsense") == []


def test_an_old_or_unknown_site_offers_no_requests():
    assert "change_requests" not in sanitize_thread_payload({"messages": []})
    assert read_capability({**CAPABILITY, "schema": "screph.program-request.v9"}) is None
    assert read_capability({**CAPABILITY, "open_limit": True}) is None
    assert read_capability({**CAPABILITY, "ai": {"provider": " "}})["ai"] is None


@pytest.mark.parametrize("status, expected", [
    ("received", ("withdraw", "consent_on")), ("needs_info", ("answer", "withdraw", "consent_on")),
    ("ready", ("fits", "not_it")), ("confirmed", ("not_it",)), ("shipped", ()), ("closed", ()),
])
def test_only_the_actions_of_the_state_are_possible(status, expected):
    assert possible_actions(request(status=status), ai=True) == expected
    assert "consent_on" not in possible_actions(request(status=status), ai=False)
    assert "consent_off" in possible_actions(request(status=status, ai_consent=True), ai=False)


# --- Transport ------------------------------------------------------------------------------------


class Response:
    def __init__(self, status, payload=None, body=None):
        self.status_code = status
        self.body = json.dumps(payload).encode() if body is None else body
        self.headers = {"Content-Type": "application/json", "Content-Length": str(len(self.body))}
        self.reason = ""
        self.closed = False

    @property
    def text(self):
        return self.body.decode("utf-8")

    @property
    def content(self):
        return self.body

    def json(self):
        return json.loads(self.body)

    def iter_content(self, chunk_size=65536):
        yield from (self.body[at:at + chunk_size] for at in range(0, len(self.body), chunk_size))

    def close(self):
        self.closed = True


def transport(*answers):
    calls, answers = [], list(answers)

    def send(method, url, **kwargs):
        calls.append((method, url, kwargs))
        return answers.pop(0)

    return SupportChatHttpClient(base_url=BASE, session=SimpleNamespace(request=send)), calls


GUEST = {"mode": "guest", "guest_token": "a" * 32}


def test_the_document_travels_unchanged_and_a_foreign_answer_is_refused():
    document = new_request(installation="c" * 64, kind="error", text="Кнопка\nне нажимается", program=PROGRAM)
    text = document.raw.decode("utf-8")
    report = {"report_id": 77, "bundle_sha256": SHA}
    command = {"document": text, "message_id": 871, "ai_consent": True, "diagnostics": report}
    client, calls = transport(Response(201, {"request": request(5, document_sha256=document.sha256)}),
                              Response(200, {"request": request(5)}))
    assert run_request_operation(client, GUEST, "chat.create-request", command)["request"]["number"] == 5
    method, url, kwargs = calls[0]
    assert (method, url) == ("POST", f"{BASE}/api/user_management/guest/support-chat/requests/")
    assert read_request(text.encode()).sha256 == document.sha256
    assert kwargs["json"] == command
    with pytest.raises(SupportChatApiError) as refused:
        run_request_operation(client, GUEST, "chat.create-request", command)
    assert refused.value.code == "request_answer_mismatch"
    for wrong in ({"document": "{}"}, {"message_id": 0}, {"diagnostics": {"report_id": 77}}):
        with pytest.raises(SupportChatApiError):
            run_request_operation(client, GUEST, "chat.create-request", {**command, **wrong})
    assert len(calls) == 2


def test_an_outdated_action_returns_the_new_state_and_other_refusals_stay_errors():
    client, _calls = transport(
        Response(409, {"code": "state_changed", "detail": "", "request": request(status="closed", state_version=4)}),
        Response(409, {"code": "transition_not_allowed", "detail": "no", "request": request()}),
        Response(200, {"request": request(9)}))
    command = {"number": 214, "action": "withdraw", "state_version": 1, "note": ""}
    answer = run_request_operation(client, GUEST, "chat.act-request", command)
    assert answer["state_changed"] is True and answer["request"]["state_version"] == 4
    with pytest.raises(SupportChatApiError) as refused:
        run_request_operation(client, GUEST, "chat.act-request", command)
    assert refused.value.code == "transition_not_allowed" and refused.value.status_code == 409
    with pytest.raises(SupportChatApiError) as refused:
        run_request_operation(client, GUEST, "chat.act-request", command)
    assert refused.value.code == "request_answer_mismatch"
    with pytest.raises(SupportChatApiError):
        run_request_operation(client, GUEST, "chat.act-request", {**command, "action": "not_it"})


def test_a_signed_change_arrives_byte_for_byte_and_never_larger_than_the_limit():
    data = b'{"schema": "screph.signed-change.v1"}\r\n\xff'
    client, _calls = transport(Response(200, body=data), Response(200, body=b"x" * (MAX_SIGNED_BYTES + 1)),
                               Response(404, {"code": "change_not_offered", "detail": ""}))
    command = {"number": 214}
    answer = run_request_operation(client, GUEST, "chat.fetch-change", command)
    assert base64.b64decode(answer["content_base64"]) == data
    for code in ("change_download_failed", "change_not_offered"):
        with pytest.raises(SupportChatApiError) as refused:
            run_request_operation(client, GUEST, "chat.fetch-change", command)
        assert refused.value.code == code


def test_the_wish_to_delete_is_confirmed_by_the_site():
    client, calls = transport(Response(200, {"messages": [], "deletion_requested_at": "2026-12-24T10:00:00Z"}),
                              Response(200, {"messages": [], "deletion_requested_at": None}),
                              Response(200, {"messages": []}))
    assert run_request_operation(client, GUEST, "chat.request-deletion", {"requested": True}) == {
        "deletion_requested_at": "2026-12-24T10:00:00Z"}
    assert calls[0][2]["json"] == {"requested": True}
    assert run_request_operation(client, GUEST, "chat.request-deletion", {"requested": False}) == {
        "deletion_requested_at": ""}
    with pytest.raises(SupportChatApiError):
        run_request_operation(client, GUEST, "chat.request-deletion", {"requested": True})


def test_the_real_helper_serves_requests_and_can_be_stopped_when_idle(qtbot, monkeypatch):
    monkeypatch.setattr("auth.chat.controller.GuestIdentityStore", lambda: SimpleNamespace(
        get_or_create=lambda _origin: "a" * 32))
    # A busy computer may start a process for a long time; the deadlines have their own tests.
    monkeypatch.setattr("auth.chat.controller.PROTOCOL_HANDSHAKE_DEADLINE_MS", 80_000)
    monkeypatch.setattr("auth.chat.controller.SEND_TEXT_DEADLINE_MS", 80_000)
    controller = SupportChatController(auth_manager=None, settings_manager=None)
    codes = []
    controller.error_occurred.connect(lambda name, error: codes.append((name, error["code"])))
    refused = ("chat.act-request", {"number": 0, "action": "fits", "state_version": 1, "note": ""})
    try:
        controller.run_request_operation(*refused)  # Refused by the helper before any connection.
        qtbot.waitUntil(lambda: codes == [("chat.act-request", "request_invalid")], timeout=80_000)
        qtbot.waitUntil(lambda: controller.idle)
        # A helper of an earlier build does not know the operation, and the chat goes on.
        known, controller._helper_capabilities = controller._helper_capabilities, frozenset()
        controller.run_request_operation(*refused)
        assert codes[-1] == ("chat.act-request", "request_helper_unavailable") and controller.idle
        controller._helper_capabilities = known
        controller.stop_idle_helper()
        assert not controller.idle
        qtbot.waitUntil(lambda: controller.idle, timeout=10_000)
        assert controller._process is None or controller._process.state() == QProcess.ProcessState.NotRunning
    finally:
        controller.cleanup()


# --- Session --------------------------------------------------------------------------------------


@pytest.fixture
def make_session(qtbot, tmp_path, monkeypatch):
    """Sessions of one program copy whose controller records commands instead of starting the helper."""
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr("auth.chat.controller.GuestIdentityStore", lambda: SimpleNamespace(
        get_or_create=lambda _origin: "a" * 32))
    root = program_copy(tmp_path / "copy", {"gui/toolbar.py": "A = 1\n"})
    made = []

    def make(draft=None):
        settings = SimpleNamespace(get_setting=lambda _key, default="", **_kwargs: default,
                                   set_setting=lambda *_args: True)
        store = ChangeStore(root, folder=tmp_path / "changes", trust=DeveloperKey().trust)
        session = SupportChatSession(
            auth_manager=None, settings_manager=settings, change_store=store, draft=draft or FeedbackDraft(),
            delivery_store=DeliveryStore(tmp_path / "feedback" / "pending.json"))
        controller, session.sent, session.operations = session.controller, [], []
        monkeypatch.setattr(controller, "start_polling", lambda: None)
        monkeypatch.setattr(controller, "stop_polling", lambda: None)
        monkeypatch.setattr(controller, "refresh", lambda **_kwargs: None)
        monkeypatch.setattr(controller, "submit_context", lambda _submission: None)
        monkeypatch.setattr(controller, "send_message", lambda body, **kw: session.sent.append((body, kw)))
        monkeypatch.setattr(controller, "run_request_operation",
                            lambda name, payload: session.operations.append((name, payload)))
        session.failures = []
        session.request_failed.connect(lambda *failure: session.failures.append(failure))
        session.changes, session.settings = store, settings
        made.append(session)
        return session

    yield make
    for session in made:
        session.cleanup()


def load(session, *messages, **values):
    session.controller.thread_loaded.emit(thread(*messages, **values))
    QApplication.processEvents()  # A layout shows its new widgets in the next turn.


def ask(session, text="Hide the button", kind="change", consent=False):
    session.choose_request(kind, consent)
    session.set_draft_text(text)
    return session.send_draft()


def fail(session, code="network_error", status=None):
    name, _payload = session.operations[-1]
    session.controller.error_occurred.emit(name, {"code": code, "message": "x", "status_code": status})


def answer(session, **result):
    session.controller.request_answered.emit(session.operations[-1][0], result)


def test_a_request_follows_its_accepted_message_and_the_choice_is_reset(make_session):
    session = make_session()
    load(session)
    assert ask(session, " Hide the button ", consent=True)
    assert session.operations == []  # The site has not accepted the message yet.
    session.controller.message_sent.emit(thread(message(3, "Other"), message(7), message(8, role="developer")))
    (name, payload), = session.operations
    document = read_request(payload["document"].encode())
    assert name == "chat.create-request" and payload["message_id"] == 7 and payload["ai_consent"] is True
    assert payload["diagnostics"] is None
    assert (document.kind, document.text) == ("change", "Hide the button")
    assert (session.request_kind, session.request_ai_consent) == ("question", False)
    view, = session.request_views()
    assert view.busy and view.request is None and view.message_id == 7
    answer(session, request=request(31, document_sha256=document.sha256, message_id=7))
    view, = session.request_views()
    assert (view.number, view.busy, view.made_here) == (31, False, True)
    assert session.changes.request(document.sha256)[2] == 31
    assert session.requests()[0]["number"] == 31


def test_a_question_and_a_refused_message_create_no_request(make_session):
    session = make_session()
    load(session)
    assert ask(session, kind="question")
    session.controller.message_sent.emit(thread(message(7)))
    assert ask(session)
    session.controller.error_occurred.emit("chat.send", {"code": "network_error", "message": "x"})
    session.controller.message_sent.emit(thread(message(7), message(8)))
    assert session.operations == [] and session.request_views() == []


def test_an_unconfirmed_request_survives_a_restart_and_is_sent_only_by_the_person(make_session):
    session = make_session()
    load(session)
    ask(session, consent=True)
    session.controller.message_sent.emit(thread(message(7)))
    first = session.operations[-1][1]
    fail(session)
    view, = session.request_views()
    assert view.error == "network_error" and not view.removable
    session.discard_request(view.key)
    assert len(session.request_views()) == 1  # The site may have accepted it.

    again = make_session()
    load(again, message(7))
    view, = again.request_views()
    assert again.operations == [] and view.error == "request_not_sent"
    again.retry_request(view.key)
    assert again.operations == [("chat.create-request", first)]
    # The first answer was lost: the conversation already contains the request.
    load(again, message(7), requests=[request(31, document_sha256=view.key, message_id=7)])
    assert [item.number for item in again.request_views()] == [31]
    assert not (again.changes.request(view.key)[2] is None)
    third = make_session()
    load(third, message(7))
    assert third.request_views() == []


def test_a_plain_message_whose_answer_was_lost_with_the_program_keeps_its_kind_and_key(make_session, tmp_path):
    """The site has the message already; the person presses Send once more after the restart."""
    facts = RuntimeIdentity("0.3.51", "source", "source", "3.12.10", "6.6.3", "6.6.3.1", "not_applicable",
                            schema="feedback-runtime.v2", theme="dark")
    store = FeedbackStore(tmp_path / "draft.json")
    draft = FeedbackDraft(runtime=facts)
    session = make_session(draft)
    load(session)
    assert ask(session, "The button does not work", kind="error", consent=True)
    store.save(draft)
    session.cleanup()

    draft = store.load()
    draft.set_runtime(replace(facts, theme="light"))
    again = make_session(draft)
    load(again, message(7, "The button does not work"))
    again.review_draft_for_current_account()
    assert (again.request_kind, again.request_ai_consent) == ("error", True)
    assert again.request_views() == [] and again.operations == []
    assert again.send_draft()
    assert again.sent[0][1]["idempotency_key"] == session.sent[0][1]["idempotency_key"]
    again.controller.message_sent.emit(thread(message(7, "The button does not work")))
    (name, payload), = again.operations
    assert name == "chat.create-request" and payload["message_id"] == 7


def test_only_the_last_unconfirmed_plain_message_is_remembered(make_session):
    session = make_session()
    load(session)
    for text in ("First", "Second"):
        ask(session, text)
        session.controller.error_occurred.emit("chat.send", {"code": "network_error", "message": "x"})
    assert [item.text for item in session._requests.outbox.items(BASE, session.recipient_scope)] == ["Second"]
    ask(session, "Third", kind="question")
    assert not session._requests.outbox.path.exists()


def test_consent_is_not_carried_over_to_another_provider(make_session):
    session = make_session()
    load(session)
    ask(session, consent=True)
    session.controller.message_sent.emit(thread(message(7), ai={**AI, "provider": "Another"}))
    assert session.operations[-1][1]["ai_consent"] is False
    session.choose_request("change", True)
    load(session, message(7), ai={**AI, "country": "Elsewhere"})
    assert (session.request_kind, session.request_ai_consent) == ("change", False)


def test_a_definite_refusal_can_be_removed(make_session):
    session = make_session()
    load(session)
    ask(session)
    session.controller.message_sent.emit(thread(message(7)))
    fail(session, "too_many_open_requests", 409)
    view, = session.request_views()
    assert view.removable
    session.discard_request(view.key)
    assert session.request_views() == [] and not list((session.changes.folder / "requests").iterdir())


def test_the_report_named_in_the_message_goes_along_until_the_site_does_not_know_it(make_session, monkeypatch):
    monkeypatch.setattr(diagnostics_upload, "_upload_of_this_run", diagnostics_upload.UploadedReport(
        77, SHA, "2026-12-24T10:00:00+00:00", BASE))
    session = make_session()
    load(session)
    ask(session, "One more thing about № 77", kind="error")
    session.controller.message_sent.emit(thread(message(6, "One more thing about № 77")))
    assert session.operations[-1][1]["diagnostics"] is None  # That is the number of a request.
    answer(session, request=request(77))
    ask(session, "It fails\nReport D-77", kind="error")
    session.controller.message_sent.emit(thread(message(7, "It fails\nReport D-77")))
    assert session.operations[-1][1]["diagnostics"] == {"report_id": 77, "bundle_sha256": SHA}
    fail(session, "diagnostics_not_found", 400)
    view, = session.request_views()
    assert view.error == "diagnostics_not_found" and not view.removable
    session.retry_request(view.key)
    assert session.operations[-1][1]["diagnostics"] is None


def test_a_context_message_carries_its_request_through_a_restart(make_session):
    session = make_session(draft=context_draft())
    session.review_draft_for_current_account()
    load(session)
    session.choose_request("error")
    assert session.send_draft()
    frozen = session.pending_context_submission
    session.controller.error_occurred.emit("chat.submit-context", {"code": "timeout", "message": "x"})
    session.cleanup()

    again = make_session(draft=FeedbackDraft())
    load(again)
    assert again.request_views() == [] and again.retry_pending_context()
    again.controller.context_submitted.emit(context_result(frozen))
    (name, payload), = again.operations
    document = read_request(payload["document"].encode())
    assert name == "chat.create-request" and payload["message_id"] == 7
    assert document.kind == "error" and document.context_sha256 == frozen.wire["sha256"]


def test_an_unconfirmed_context_message_keeps_its_kind_until_the_person_changes_it(make_session):
    draft = context_draft()
    session = make_session(draft=draft)
    session.review_draft_for_current_account()
    load(session)
    session.choose_request("error")
    assert session.send_draft()
    session.controller.error_occurred.emit("chat.submit-context", {"code": "timeout", "message": "x"})
    session.cleanup()

    again = make_session(draft=FeedbackDraft.from_dict(draft.to_dict()))
    again.review_draft_for_current_account()
    load(again)
    assert again.request_kind == "error"
    again.choose_request("question")
    assert again.send_draft()
    again.controller.context_submitted.emit(context_result(again._delivery.inflight))
    assert again.operations == []


def test_a_context_message_that_never_left_takes_its_request_back(make_session):
    session = make_session(draft=context_draft())
    session.review_draft_for_current_account()
    load(session)
    session.choose_request("error")
    assert session.send_draft() and session._requests.outbox.path.exists()
    session.controller.error_occurred.emit("chat.submit-context", {"code": "context_not_sent", "message": "x"})
    assert not session._requests.outbox.path.exists()
    assert session.request_kind == "error" and session.has_context  # Ready to be sent again.


def test_an_archived_submission_takes_its_request_along(make_session):
    session = make_session(draft=context_draft())
    session.review_draft_for_current_account()
    load(session)
    session.choose_request("error")
    assert session.send_draft()
    session.controller.error_occurred.emit("chat.submit-context", {"code": "timeout", "message": "x"})
    assert session.archive_pending_context()
    assert not session._requests.outbox.path.exists()


def test_a_request_needs_words_and_room_under_the_limit(make_session):
    session = make_session()
    load(session, requests=[request(number) for number in (1, 2, 3)])
    assert session.request_refusal == ""
    session.set_draft_text("One more")
    session.choose_request("change")
    assert session.request_refusal == "too_many_open_requests" and not session.send_draft()
    load(session, requests=[request(1), request(2, status="confirmed"), request(3, status="closed")])
    assert session.request_refusal == ""
    session.set_draft_text("  ")
    assert session.request_refusal == "request_without_words"


def test_an_action_uses_the_shown_state_and_an_outdated_one_shows_the_new_state(make_session):
    session = make_session()
    load(session, message(1), requests=[request(status="ready", state_version=6, change=OFFERED)])
    assert session.act_on_request(214, "not_it", " Not here ")
    assert not session.act_on_request(214, "fits")  # The first action has not ended.
    assert session.failures == [(214, "operation_in_progress")]
    assert session.operations == [("chat.act-request", {
        "number": 214, "action": "not_it", "state_version": 6, "note": "Not here"})]
    answer(session, request=request(status="shipped", state_version=8), state_changed=True)
    view, = session.request_views()
    assert view.request["status"] == "shipped" and view.error == "state_changed"
    assert session.failures[-1] == (214, "state_changed")
    assert not session.act_on_request(214, "not_it", " ")
    assert not session.act_on_request(999, "withdraw")
    assert len(session.operations) == 1


def test_a_change_is_handed_over_as_bytes(make_session):
    session = make_session()
    received = []
    session.change_fetched.connect(lambda number, data: received.append((number, data)))
    load(session, message(1), requests=[request(status="ready", change=OFFERED), request(3)])
    assert not session.fetch_change(3) and session.failures == [(3, "change_not_offered")]
    assert session.fetch_change(214)
    answer(session, content_base64=base64.b64encode(b"\x00signed").decode())
    assert received == [(214, b"\x00signed")]
    assert session.fetch_change(214)
    fail(session, "change_not_offered", 404)
    assert session.failures[-1] == (214, "change_not_offered")


def test_answers_for_the_previous_account_are_dropped(make_session):
    session = make_session()
    load(session, message(1), requests=[request()])
    session.act_on_request(214, "withdraw")
    session._requests.clear()
    answer(session, request=request(status="closed", resolution="withdrawn"), state_changed=False)
    assert session.requests() == [] and session.request_capability() is None


# --- Views ----------------------------------------------------------------------------------------


@pytest.fixture
def chat(qtbot, make_session):
    session = make_session()
    view = DeveloperSupportChatWidget(auth_manager=None, settings_manager=session.settings,
                                      session=session)
    qtbot.addWidget(view)
    view.resize(720, 640)
    view.show()
    return SimpleNamespace(session=session, view=view, cards=lambda: view.history._cards)


def child(widget, name, kind=QPushButton):
    return widget.findChild(kind, name)


def test_the_choice_appears_only_with_a_capable_site_and_does_not_grow_the_composer(chat):
    kind, consent = chat.view.request_kind, chat.view.ai_consent
    assert not kind.isVisible() and not consent.isVisible()
    before = chat.view.composer.sizeHint().height()
    load(chat.session)
    assert kind.isVisible() and kind.currentData() == "question" and not consent.isVisible()
    assert chat.view.composer.sizeHint().height() == before
    kind.setCurrentIndex(2)
    assert chat.session.request_kind == "change" and consent.isVisible() and not consent.box.isChecked()
    assert "Example (USA)" in consent.label.text()
    consent.box.setChecked(True)
    assert chat.session.request_ai_consent
    load(chat.session, ai=None)
    assert not consent.isVisible() and not chat.session.request_ai_consent
    kind.setCurrentIndex(0)
    assert chat.view.composer.sizeHint().height() == before


def test_a_card_stands_under_its_message_and_keeps_the_text_being_typed(chat):
    load(chat.session, message(1), message(2, "Second"), requests=[request(status="needs_info", note="Which one?")])
    card = chat.cards()[f"{214:064x}"]
    assert card.parentWidget() is chat.view.history._rows[0] and card.isVisible()
    assert child(card, "supportRequestStatus", QLabel).text() == "Нужен ваш ответ"
    assert "Which one?" in child(card, "supportRequestNote", QLabel).text()
    child(card, "supportRequestAnswer").click()
    card.form.edit.setPlainText("The left one")
    # The message has left the window of the conversation, the card and the text stay.
    load(chat.session, message(2, "Second"), requests=[request(status="needs_info", note="Which one?")])
    assert chat.cards()[card.view.key] is card and card.parentWidget() is chat.view.history.earlier
    assert chat.view.history.earlier.isVisible()
    child(card, "supportRequestConfirm").click()
    assert chat.session.operations[-1][1] == {
        "number": 214, "action": "answer", "state_version": 1, "note": "The left one"}
    fail(chat.session)
    assert card.form.isVisible() and card.form.edit.toPlainText() == "The left one"
    assert "связи" in child(card, "supportRequestHint", QLabel).text()
    child(card, "supportRequestConfirm").click()
    answer(chat.session, request=request(status="received", state_version=2), state_changed=False)
    assert not card.form.isVisible() and card.form.edit.toPlainText() == ""


def test_the_card_asks_to_review_a_change_and_never_enables_it(chat):
    asked = []
    chat.view.change_review_requested.connect(asked.append)
    load(chat.session, message(1), requests=[request(status="ready", change=OFFERED)])
    card, = chat.cards().values()
    # The change belongs to a copy of the program that made the request.
    assert not child(card, "supportRequestReview").isVisible()
    assert "другой копии" in child(card, "supportRequestHint", QLabel).text()

    ask(chat.session, "Mine")
    chat.session.controller.message_sent.emit(thread(message(1), message(2, "Mine")))
    sha256 = read_request(chat.session.operations[-1][1]["document"].encode()).sha256
    answer(chat.session, request=request(31, "ready", document_sha256=sha256, message_id=2, change=OFFERED))
    child(chat.cards()[sha256], "supportRequestReview").click()
    assert asked == [31] and len(chat.session.operations) == 1


def test_withdrawing_is_confirmed_inside_the_card(chat):
    load(chat.session, message(1), requests=[request()])
    card, = chat.cards().values()
    card.withdraw_action.trigger()
    assert chat.session.operations == [] and card.form.isVisible() and not card.form.edit.isVisible()
    child(card, "supportRequestCancel").click()
    card.withdraw_action.trigger()
    child(card, "supportRequestConfirm").click()
    assert chat.session.operations[-1][1]["action"] == "withdraw"
    answer(chat.session, request=request(status="closed", resolution="withdrawn", state_version=2),
           state_changed=False)
    assert child(card, "supportRequestStatus", QLabel).text() == "Отозвано"
    assert not card.menu_button.isVisible() and not card.buttons.isVisible()


def test_the_strip_leads_to_the_request_that_waits_for_the_person(chat):
    load(chat.session, message(1), requests=[request(9, title="Newer"), request(4, "ready", change=OFFERED),
                                             request(2, "closed", resolution="declined")])
    strip = chat.view.request_strip
    assert strip.isVisible() and "№ 4" in strip.first.toolTip() and "Готово" in strip.first.toolTip()
    assert strip.more.isVisible() and len(strip.menu.actions()) == 1
    shown = []
    strip.activated.connect(shown.append)
    strip.first.click()
    assert shown == [f"{4:064x}"]
    load(chat.session, message(1), requests=[request(2, "closed", resolution="declined")])
    assert not strip.isVisible()


def test_a_request_asked_for_before_loading_is_shown_when_it_arrives(qtbot, chat):
    chat.view.history.show_request(f"{1:064x}")
    load(chat.session, *(message(number) for number in range(1, 30)), requests=[request(1, message_id=1)])
    card = chat.cards()[f"{1:064x}"]
    qtbot.waitUntil(lambda: not card.visibleRegion().isEmpty())
    bar = chat.view.history.scroll_area.verticalScrollBar()
    assert bar.value() < bar.maximum()


def test_words_of_the_site_and_of_the_person_are_plain_text(chat):
    load(chat.session, message(1), requests=[request(title="<b>T</b>", note="<img src=x>", status="<i>new</i>")])
    card, = chat.cards().values()
    assert all(label.textFormat() == Qt.TextFormat.PlainText for label in card.frame.findChildren(QLabel))
    assert child(card, "supportRequestStatus", QLabel).text() == "<i>new</i>"
    load(chat.session, message(1), requests=[request(title="<b>T</b>")])
    assert "&lt;b&gt;T" in chat.view.request_strip.first.toolTip()


def test_the_deletion_is_asked_for_after_a_confirmation_and_can_be_taken_back(chat):
    panel = chat.view.deletion_panel
    load(chat.session, message(1))
    chat.view._update_menu()
    assert chat.view.delete_action.isEnabled() and not panel.isVisible()
    chat.view.delete_action.trigger()
    assert panel.isVisible() and chat.session.operations == []
    panel.confirm.click()
    assert chat.session.operations == [("chat.request-deletion", {"requested": True})]
    assert not panel.confirm.isEnabled()
    fail(chat.session)
    assert panel.isVisible() and "связи" in panel.label.text() and panel.confirm.isEnabled()
    panel.confirm.click()
    answer(chat.session, deletion_requested_at="2026-12-24T10:00:00Z")
    assert panel.label.text().startswith("Вы попросили удалить переписку") and not panel.confirm.isVisible()
    panel.cancel.click()
    assert chat.session.operations[-1] == ("chat.request-deletion", {"requested": False})
    answer(chat.session, deletion_requested_at="")
    assert not panel.isVisible()


def test_a_second_view_shows_the_same_requests(qtbot, chat):
    load(chat.session, message(1), requests=[request()])
    other = DeveloperSupportChatWidget(auth_manager=None, settings_manager=chat.session.settings,
                                       session=chat.session)
    qtbot.addWidget(other)
    assert len(other.history.findChildren(SupportRequestCard)) == 1
