"""Support chat: reading position, images, one accepted copy of a message, unread replies."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QBuffer, QIODevice, QObject, Signal
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QLabel

from auth.chat.api import SupportChatApiError
from auth.chat.images import save_pasted_image
from auth.chat.message_history import MessageHistory, _ReceivedImage
from auth.chat.styles import COLORS
from auth.chat.session import SupportChatSession, pasted_images_dir
from auth.chat.widget import DeveloperSupportChatWidget
from feedback.text_references import message_html

NOW = datetime.now(timezone.utc)


@pytest.fixture
def owners(tmp_path, monkeypatch):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr("auth.chat.controller.GuestIdentityStore", lambda: SimpleNamespace(
        get_or_create=lambda _origin: "a" * 32))
    values = {}
    return SimpleNamespace(
        get_setting=lambda key, default="": values.get(key, default),
        set_setting=lambda key, value: values.__setitem__(key, value) is None)


@pytest.fixture
def session(qtbot, owners, monkeypatch):
    """A session whose controller records requests instead of starting the helper process."""
    result = SupportChatSession(auth_manager=None, settings_manager=owners)
    result.sent, result.reads = [], []
    controller = result.controller
    monkeypatch.setattr(controller, "start_polling", lambda: None)
    monkeypatch.setattr(controller, "stop_polling", lambda: None)
    monkeypatch.setattr(controller, "refresh", lambda **kwargs: result.reads.append(kwargs))
    monkeypatch.setattr(controller, "send_message",
                        lambda body, **kwargs: result.sent.append((body, kwargs)))
    yield result
    result.cleanup()


def message(number, role="user", *, body=None, days=0, url=""):
    return {"id": number, "author_role": role, "body": body if body is not None else f"Message {number}",
            "created_at": (NOW - timedelta(days=days)).isoformat(), "attachment_image_url": url,
            "attachment_original_name": "shot.png" if url else ""}


def thread(*messages, waiting=True, **extra):
    return {"id": 1, "status": "open", "messages": list(messages), "waiting_for_reply": waiting, **extra}


def png(width=900, height=500):
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor("teal"))
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return image, bytes(buffer.data())


def test_message_shows_objects_by_name_and_opens_only_web_addresses():
    html = message_html("[Save <b>](screph-context:a) see https://screph.com/a?b=1&c=2. javascript:alert(1)")
    assert html == ('<b>Save &lt;b&gt;</b> see <a href="https://screph.com/a?b=1&amp;c=2">'
                    'https://screph.com/a?b=1&amp;c=2</a>. javascript:alert(1)')


def test_a_lost_answer_is_repeated_with_the_same_key_only_for_the_same_draft(session):
    session.controller.thread_loaded.emit(thread(idempotent_send=True))
    session.set_draft_text("Hello")
    assert session.send_draft()
    session.controller.error_occurred.emit("chat.send", {"code": "network", "message": "lost"})
    assert session.draft.text == "Hello"
    assert session.send_draft()
    session.set_draft_text("Hello again")
    assert session.send_draft()
    keys = [kwargs["idempotency_key"] for _, kwargs in session.sent]
    assert keys[0] == keys[1] != keys[2]
    assert all(len(key) == 64 and kwargs["repeatable"] for key, (_, kwargs) in zip(keys, session.sent))


def test_an_old_server_never_gets_an_automatic_repeat(session):
    session.controller.thread_loaded.emit(thread())
    session.set_draft_text("Hello")
    assert session.send_draft()
    assert session.sent[0][1]["repeatable"] is False


def test_send_pressed_during_a_read_follows_it_once(session, monkeypatch):
    kind = type(session.controller)
    monkeypatch.setattr(kind, "background_busy", property(lambda _self: True))
    session.controller.busy_changed.emit(True)
    session.set_draft_text("Hello")
    assert session.send_draft() and session.sending
    assert not session.send_draft()
    assert session.sent == []
    session.controller.busy_changed.emit(False)
    assert [body for body, _ in session.sent] == ["Hello"]


def test_reply_to_a_hidden_chat_is_announced_until_the_chat_opens(qtbot, session, owners):
    counts = []
    session.unread_replies_changed.connect(counts.append)
    view = DeveloperSupportChatWidget(auth_manager=None, settings_manager=owners, session=session)
    qtbot.addWidget(view)
    view.show()
    session.controller.thread_loaded.emit(thread(message(1), message(2, "developer"), message(3)))
    assert session.unread_replies == 0
    view.hide()
    assert session._reply_watch.isActive()
    session._check_for_reply()
    assert session.reads == [{"manual": False}]
    session.controller.thread_loaded.emit(thread(
        message(1), message(2, "developer"), message(3), message(4, "developer"), waiting=False))
    assert session.unread_replies == 1
    assert not session._reply_watch.isActive()
    view.show()
    qtbot.waitUntil(lambda: counts == [1, 0])
    view.cleanup()


def test_history_keeps_its_widgets_and_the_reading_position(qtbot):
    history = MessageHistory()
    qtbot.addWidget(history)
    history.resize(480, 260)
    history.show()
    messages = [message(number, days=1 if number < 5 else 0) for number in range(12)]
    history.set_messages(messages)
    bar = history.scroll_area.verticalScrollBar()
    qtbot.waitUntil(lambda: bar.maximum() > 200 and bar.value() == bar.maximum())
    first = history.messages_layout.itemAt(0).widget()
    dates = [label.text() for label in history.findChildren(QLabel, "supportChatDate")]
    assert len(dates) == 2

    bar.setValue(0)
    history.set_messages([*messages, message(12, "developer")])
    qtbot.waitUntil(history.new_messages_button.isVisible)
    assert history.messages_layout.itemAt(0).widget() is first
    assert bar.value() == 0
    history.new_messages_button.click()
    qtbot.waitUntil(lambda: bar.value() == bar.maximum())
    assert not history.new_messages_button.isVisible()
    # A reader at the bottom follows without a button.
    history.set_messages([*messages, message(12, "developer"), message(13, "developer")])
    qtbot.waitUntil(lambda: bar.value() == bar.maximum())
    assert not history.new_messages_button.isVisible()

    history.set_messages(messages[2:], truncated=True)
    assert history.findChild(QLabel, "supportChatTruncated") is not None


class _Controller(QObject):
    attachment_loaded = Signal(str, bytes)
    error_occurred = Signal(str, dict)
    idle = True

    def __init__(self):
        super().__init__()
        self.requests = []

    def download_attachment(self, url):
        self.requests.append(url)


class _Session(QObject):
    busy_changed = Signal(bool)

    def __init__(self):
        super().__init__()
        self.controller = _Controller()


def test_received_image_is_shown_and_a_failed_one_can_be_repeated(qtbot):
    from auth.chat.attachments import AttachmentLoader
    owner = _Session()
    loader = AttachmentLoader(owner)
    history = MessageHistory(loader)
    qtbot.addWidget(history)
    history.set_messages([message(1, url="u1"), message(2, url="u2")])
    first, second = sorted(history.findChildren(_ReceivedImage), key=lambda item: item.url)
    assert owner.controller.requests == ["u1"]  # One download at a time.
    owner.controller.attachment_loaded.emit("u1", png()[1])
    qtbot.waitUntil(lambda: first.ready)
    assert first.iconSize().width() <= 320 and not first.icon().isNull()
    owner.busy_changed.emit(False)
    qtbot.waitUntil(lambda: owner.controller.requests == ["u1", "u2"])
    # An SVG is not decoded even when it is called a picture.
    owner.controller.attachment_loaded.emit("u2", b"<svg xmlns='http://www.w3.org/2000/svg'/>")
    qtbot.waitUntil(second.isEnabled)
    assert not second.ready
    second.click()
    assert owner.controller.requests == ["u1", "u2", "u2"]
    opened = []
    assert loader.open_full("u1", opened.append)
    qtbot.waitUntil(lambda: bool(opened))
    assert opened[0].width() == 900
    loader.clear()
    assert not loader.open_full("u1", opened.append)


def test_the_counter_knows_what_support_takes(qtbot, session, owners):
    """The draft itself is longer: an agent takes more."""
    chat = DeveloperSupportChatWidget(auth_manager=None, settings_manager=owners, session=session)
    qtbot.addWidget(chat)
    session.set_draft_text("x" * 3000)
    assert chat.counter_label.isHidden()
    session.set_draft_text("x" * 4100)
    assert not chat.counter_label.isHidden() and chat.counter_label.text() == "4100 / 4000"
    assert not session.send_draft() and not session.sent


def test_an_error_is_drawn_in_its_full_color(qtbot, session, owners):
    chat = DeveloperSupportChatWidget(auth_manager=None, settings_manager=owners, session=session)
    qtbot.addWidget(chat)
    chat._set_status("█████", error=True)
    label = chat.status_label
    label.resize(80, 20)
    picture = label.grab().toImage()
    assert COLORS["danger"] in {picture.pixelColor(x, y).name() for x in range(80) for y in range(20)}


def test_markup_of_the_site_is_shown_literally_in_tooltips_and_in_the_error_window(qtbot, session, owners):
    """Qt takes such text for markup and opens the file, which may be on another computer."""
    markup = "<img src='file:///C:/x.png'>"
    history = MessageHistory()
    qtbot.addWidget(history)
    history.set_messages([{**message(1, url="u1"), "attachment_original_name": markup}])
    chat = DeveloperSupportChatWidget(auth_manager=None, settings_manager=owners, session=session)
    qtbot.addWidget(chat)
    session.set_draft_text("Hello")
    assert session.send_draft()
    session.controller.error_occurred.emit("chat.send", {"code": "http_400", "user_message": markup})
    window, = chat._non_blocking_dialogs
    shown = [history.findChild(_ReceivedImage).toolTip(), chat.status_label.toolTip(), window.text()]
    assert all("&lt;img src=" in text and "<img" not in text for text in shown), shown
    window.close()


def test_pasted_picture_lives_as_long_as_the_draft_needs_it(qtbot, session):
    paths = []
    save_pasted_image(png()[0], pasted_images_dir(), paths.append)
    qtbot.waitUntil(lambda: bool(paths))
    session.set_attachment(paths[0])
    own = pasted_images_dir().parent / "chosen by the user.png"
    own.write_bytes(png()[1])
    session.set_attachment(str(own))
    assert not list(pasted_images_dir().iterdir())
    session.set_attachment("")
    assert own.exists()


@pytest.mark.parametrize("failure", ["helper", "deadline"])
def test_a_command_that_never_left_is_not_an_unknown_result(session, monkeypatch, failure):
    controller = session.controller
    monkeypatch.setattr(controller, "_ensure_process", lambda: None)
    errors = []
    controller.error_occurred.connect(lambda op, error: errors.append((op, error["code"])))
    controller._send_command("chat.submit-context", {}, deadline_ms=60_000, on_success=lambda _result: None)
    waiting = controller._queued_commands[0]["id"]
    if failure == "helper":
        controller._fail_pending_due_to_helper(SupportChatApiError("No helper", code="helper_process_error"))
    else:
        controller._handle_deadline(waiting)
    assert errors == [("chat.submit-context", "context_not_sent")]
    assert controller._queued_commands == []  # The next helper must not get it later.


def test_several_images_become_objects_or_one_plain_file(qtbot, session, owners, tmp_path):
    paths = []
    for name in ("one.png", "two.png"):
        paths.append(str(tmp_path / name))
        (tmp_path / name).write_bytes(png()[1])
    chat = DeveloperSupportChatWidget(auth_manager=None, settings_manager=owners, session=session)
    qtbot.addWidget(chat)
    chat.message_edit.image_offered.emit(paths)
    assert session.draft.image_file_path == paths[0]
    session.set_attachment("")

    taken = []
    chat.context_review = SimpleNamespace(images_busy=True, attach_images=lambda items: taken.extend(items) or True)
    chat.message_edit.image_offered.emit(paths)
    assert taken == paths and not session.draft.image_file_path
    assert chat._blocking_reason()  # Send waits for the last image.
