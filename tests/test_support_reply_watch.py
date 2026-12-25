"""An answer that arrives while the program is closed: a small record and one quiet check."""

import json
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QWidget

from auth.chat import reply_watch
from auth.chat.controller import SupportChatController
from auth.chat.reply_watch import FILE_NAME, ReplyRecord, ReplyRecordStore, schedule_reply_check
from auth.chat.session import REQUEST_WATCH_INTERVAL_MS, SupportChatSession
from auth.chat.widget import DeveloperSupportChatWidget
from feedback.delivery_store import DeliveryStore
from feedback.draft import FeedbackDraft
from runtime.program_changes.store import ChangeStore
from settings_modules.support_chat_schema import CHECK_REPLIES_KEY, get_support_chat_provider
from tests.program_change_support import DeveloperKey, program_copy
from tests.test_support_requests import BASE, message, request, thread

EARLIER = "guest:opaque"


@pytest.fixture
def program(qtbot, tmp_path, monkeypatch):
    """Runs of one program copy; each has its own session over the same feedback folder."""
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    known = SimpleNamespace(key="a" * 32)

    def never_issued(_origin):
        raise AssertionError("a guest key must not be issued")

    monkeypatch.setattr("auth.chat.controller.GuestIdentityStore", lambda: SimpleNamespace(
        get_or_create=never_issued, existing_analytics_identity=lambda _origin: known.key))
    root = program_copy(tmp_path / "copy", {"a.py": "A = 1\n"})
    path = tmp_path / "feedback" / FILE_NAME
    sessions = []

    def run(auth=None):
        session = SupportChatSession(
            auth_manager=auth, settings_manager=None, draft=FeedbackDraft(),
            delivery_store=DeliveryStore(path.with_name("pending.json")),
            change_store=ChangeStore(root, folder=tmp_path / "changes", trust=DeveloperKey().trust))
        session.reads, session.stops, session.unread = [], [], []
        controller = session.controller
        monkeypatch.setattr(controller, "start_polling", lambda: None)
        monkeypatch.setattr(controller, "stop_polling", lambda: None)
        monkeypatch.setattr(controller, "refresh", lambda **values: session.reads.append(values))
        monkeypatch.setattr(controller, "stop_idle_helper", lambda: session.stops.append(1))
        session.unread_replies_changed.connect(session.unread.append)
        sessions.append(session)
        return session

    def open_chat(session):
        view = DeveloperSupportChatWidget(auth_manager=None, settings_manager=None, session=session)
        qtbot.addWidget(view)
        view.show()
        qtbot.waitUntil(view.isActiveWindow)
        return view

    yield SimpleNamespace(run=run, open_chat=open_chat, path=path, known=known)
    for session in sessions:
        session.cleanup()


def load(session, *messages, **values):
    session.controller.thread_loaded.emit(thread(*messages, **values))


def test_the_record_exists_only_while_something_is_awaited(program):
    session = program.run()
    program.open_chat(session)
    load(session, message(1), message(2, role="developer"))
    assert not program.path.exists()
    load(session, message(1), message(2, role="developer"), message(3), waiting_for_reply=True)
    saved = json.loads(program.path.read_text("utf-8"))
    assert saved == {"schema": "support-reply-watch.v1", "origin": BASE, "recipient": EARLIER,
                     "read_message_id": 2, "requests": {}}
    load(session, message(1), requests=[request(5, "in_progress", state_version=3)])
    assert json.loads(program.path.read_text("utf-8"))["requests"] == {"5": 3}
    load(session, message(1), requests=[request(5, "closed", state_version=4)])
    assert not program.path.exists()


def test_a_new_answer_and_a_changed_request_are_announced_after_a_restart(program, qtbot):
    first = program.run()
    program.open_chat(first)
    load(first, message(1), waiting_for_reply=True, requests=[request(5, "in_progress"), request(6)])
    first.cleanup()

    second = program.run()
    assert second.check_saved_replies() and second.reads == [{"manual": False}]
    load(second, message(1), message(2, role="developer"),
         requests=[request(5, "ready", state_version=2), request(6)])
    assert second.unread_replies == 2 and second.unread == [2]
    qtbot.waitUntil(lambda: second.stops == [1])
    assert not second._reply_watch.isActive()  # One check, until the person opens the chat.
    assert program.path.exists()  # Unread news must survive one more restart.
    second.cleanup()

    third = program.run()
    third.check_saved_replies()
    load(third, message(1), message(2, role="developer"),
         requests=[request(5, "ready", state_version=2), request(6)])
    assert third.unread_replies == 2
    view = program.open_chat(third)
    assert third.unread_replies == 0
    view.hide()
    assert third._reply_watch.isActive() and third._reply_watch.interval() == REQUEST_WATCH_INTERVAL_MS


def test_nothing_new_is_not_announced(program):
    first = program.run()
    program.open_chat(first)
    load(first, message(1), waiting_for_reply=True)
    first.cleanup()
    second = program.run()
    second.check_saved_replies()
    load(second, message(1), waiting_for_reply=True)
    assert second.unread == [] and program.path.exists()


def test_a_position_of_another_recipient_is_not_used(program):
    ReplyRecordStore(program.path).keep(ReplyRecord(BASE, "somebody else", 1, {5: 1}))
    session = program.run()
    assert session.check_saved_replies()
    load(session, message(1), message(2, role="developer"), requests=[request(5, "ready", state_version=2)])
    assert session.unread_replies == 0


@pytest.mark.parametrize("case", ["no record", "damaged", "other site", "no identity", "opened"])
def test_the_check_is_skipped(program, case):
    record = ReplyRecord("https://other.example" if case == "other site" else BASE, EARLIER, 1, {})
    if case == "damaged":
        program.path.parent.mkdir(parents=True, exist_ok=True)
        program.path.write_text('{"schema": "support-reply-watch.v1", "requests": []}', "utf-8")
    elif case != "no record":
        ReplyRecordStore(program.path).keep(record)
    if case == "no identity":
        program.known.key = None
    session = program.run()
    if case == "opened":
        program.open_chat(session)
    assert not session.check_saved_replies() and session.reads == []


def test_a_failed_check_is_quiet_and_does_not_disable_the_chat(program, qtbot):
    ReplyRecordStore(program.path).keep(ReplyRecord(BASE, EARLIER, 1, {}))
    session = program.run()
    errors = []
    session.error_occurred.connect(lambda *error: errors.append(error))
    assert session.check_saved_replies()
    session.controller._polling_suspended = True
    session.controller.error_occurred.emit("chat.fetch", {
        "code": "support_chat_storage_unavailable", "message": "x", "should_suspend_polling": True})
    assert errors == [] and not session.polling_suspended and not session.controller._polling_suspended
    qtbot.waitUntil(lambda: session.stops == [1])
    assert program.path.exists()


def test_an_account_found_during_the_check_repeats_it(program):
    ReplyRecordStore(program.path).keep(ReplyRecord(BASE, EARLIER, 1, {}))
    session = program.run()
    session.check_saved_replies()
    session.controller.busy_changed.emit(True)
    session._discard_inflight_results = True
    load(session, message(1), message(2, role="developer"))
    assert session.thread is None
    session.controller.busy_changed.emit(False)
    assert len(session.reads) == 2
    load(session, message(1), message(2, role="developer"))
    assert session.unread_replies == 1


class Account(QObject):
    """The part of the account service that the chat reads: the token now, the name later."""

    account_updated = Signal(dict)
    token = "first"

    def get_access_token_for_origin(self, _origin):
        return self.token


@pytest.mark.parametrize("same_person", [True, False])
def test_the_name_of_the_account_that_comes_after_the_check_keeps_the_mark(program, same_person):
    ReplyRecordStore(program.path).keep(ReplyRecord(BASE, EARLIER, 1, {}))
    account = Account()
    session = program.run(account)
    session.check_saved_replies()
    load(session, message(1), message(2, role="developer"))
    assert session.unread_replies == 1
    if not same_person:
        account.token = "second"  # Another person may have signed in before the name was known.
    account.account_updated.emit({"logged_in": True, "username": "ann", "status": "success"})
    assert session.unread_replies == (1 if same_person else 0)
    assert (session.thread is not None) is same_person
    account.account_updated.emit({"logged_in": True, "username": "bob", "status": "success"})
    assert session.unread_replies == 0 and session.thread is None


def test_a_look_at_another_conversation_keeps_the_record_of_the_awaited_answer(program):
    awaited = ReplyRecord(BASE, "the account", 4, {214: 1})
    ReplyRecordStore(program.path).keep(awaited)
    session = program.run()
    load(session, message(1))
    assert ReplyRecordStore(program.path).load() == awaited


def test_an_answer_behind_another_window_stays_unread_until_the_person_returns(program, qtbot):
    session = program.run()
    view = program.open_chat(session)
    load(session, message(1), waiting_for_reply=True)
    other = QWidget()
    qtbot.addWidget(other)
    other.show()
    other.activateWindow()
    qtbot.waitUntil(lambda: other.isActiveWindow() and not view.isActiveWindow())
    load(session, message(1), message(2, role="developer"), requests=[request(5, "in_progress")])
    assert view.isVisible() and session.unread_replies == 1 and program.path.exists()
    view.activateWindow()
    qtbot.waitUntil(lambda: session.unread_replies == 0)
    load(session, message(1), message(2, role="developer"), message(3, role="developer"))
    assert session.unread_replies == 0


def test_the_own_action_in_a_hidden_chat_is_not_news(program):
    session = program.run()
    view = program.open_chat(session)
    load(session, message(1), requests=[request(5)])
    view.hide()
    session.request_state_known(request(5, "closed", state_version=2), own=True)
    load(session, message(1), requests=[request(5, "closed", state_version=2)])
    assert session.unread_replies == 0


def test_a_disk_failure_does_not_reach_the_chat(program, monkeypatch):
    def full(*_args):
        raise OSError("disk full")

    monkeypatch.setattr(reply_watch, "_atomic_write", full)
    session = program.run()
    program.open_chat(session)
    load(session, message(1), waiting_for_reply=True)
    assert session.thread is not None and not program.path.exists()


# --- The start of the program ---------------------------------------------------------------------


@pytest.mark.parametrize("record, allowed, expected", [(True, True, 1), (False, True, 0), (True, False, 0)])
def test_the_start_creates_a_session_only_for_a_record_and_with_permission(
        qtbot, program, monkeypatch, record, allowed, expected):
    monkeypatch.setattr(reply_watch, "START_DELAY_MS", 0)
    if record:
        ReplyRecordStore(reply_watch.get_feedback_dir() / FILE_NAME).keep(ReplyRecord(BASE, EARLIER, 1, {}))
    asked = []

    class Workspace(QObject):
        def support_session(self):
            asked.append(1)
            raise RuntimeError("no account services")

    settings = SimpleNamespace(get_setting=lambda key, _default, **_kwargs: {CHECK_REPLIES_KEY: allowed}[key])
    workspace = Workspace()
    schedule_reply_check(SimpleNamespace(feedback_workspace=workspace), settings)
    qtbot.wait(30)
    assert len(asked) == expected  # Its failure has stayed inside.


def test_the_check_is_on_by_default():
    spec, = (item for item in get_support_chat_provider().specs if item.key == CHECK_REPLIES_KEY)
    assert spec.default is True and spec.value_type is bool


def test_a_known_guest_is_recognized_without_issuing_a_key(program):
    controller = SupportChatController(auth_manager=None, settings_manager=None)
    assert controller.has_identity()
    program.known.key = None
    assert not controller.has_identity()
