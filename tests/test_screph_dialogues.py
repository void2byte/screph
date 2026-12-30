"""The Screph agent gets a message from another window as a connected agent does (ADR-051)."""

from io import BytesIO
import sys
import time
from types import SimpleNamespace

from PIL import Image
import pytest
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QLabel, QPlainTextEdit, QVBoxLayout, QWidget

from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.conversations.service import ConversationProject, ConversationService, MessageImage
from ai_agent.conversations.store import ConversationStore
from ai_agent.external.activity import ExternalAgentActivity
from ai_agent.model_access import READY, REFUSED, UNCHECKED, ModelAccess
from ai_agent.ui import screph_dialogues as module
from ai_agent.ui.agent_messages import AgentMessages
from ai_agent.ui.queued_messages import QueuedMessages
from ai_agent.ui.screph_dialogues import ScrephDialogues
from ui_common.agent_chat.rendering import TranscriptMessage
from ui_common.context_picker.objects import DELETED

MENU, OTHER = "C:/projects/menu/menu.json", "C:/projects/other/other.json"
ENTRY = {"number": 1, "kind": "frame", "label": "Рамка «Вход»", "facts": {"id": "e1"},
         "target": {"kind": "domain", "owner": "selector", "key": "e1", "revision": "", "project_id": "menu"}}


def picture(color="red"):
    data = BytesIO()
    Image.new("RGB", (4, 2), color).save(data, "PNG")
    return {"data": data.getvalue(), "mime_type": "image/png", "width": 4, "height": 2, "objects": (1,)}


class Settings(dict):
    def get_setting(self, name, default=None, **_values):
        return self.get(name, default)

    def set_setting(self, name, value, **_values):
        self[name] = value
        return True


class Transcript(QWidget):
    command_activated = Signal(str, str)


class Field(QPlainTextEdit):
    def show_draft(self, text):
        self.setPlainText(text)


class Window(QWidget):
    """A window of the general agent, as far as its messages need it. The work ends when a test says so."""

    is_general, takes_own_picture, history_read_only, _controlled_attached = True, False, False, False
    task_submitted = Signal(str)

    def __init__(self, folder, settings, name, *, project=MENU, context=None):
        super().__init__()
        self.folder, self.context, self.requests, self.consents, self.live = folder, context, [], [], False
        self.runtime = SimpleNamespace(settings_manager=settings, require_current_canvas_frame=lambda image: None)
        self.skills_controller = SimpleNamespace(selected_paths=lambda text: ())
        self.conversations = SimpleNamespace(new=lambda: self.turn_to(name + "-new"), open=lambda _name: None)
        self._compact_chat = SimpleNamespace(compact=False)
        self._chat_execution = SimpleNamespace(external=None)
        self._task_state, self._task_interaction = SimpleNamespace(phase=""), SimpleNamespace(pending=False)
        composer, transcript, task_edit = QWidget(self), Transcript(self), Field(self)
        composer.content_layout = QVBoxLayout(composer)
        QVBoxLayout(self).addWidget(composer)
        self.views = SimpleNamespace(
            model_access=SimpleNamespace(access=ModelAccess(READY, "")),
            composer_frame=composer, transcript_view=transcript, task_edit=task_edit, status_label=QLabel(self),
            frame_attachment=SimpleNamespace(frames=(), clear=lambda: None), messages={},
            draft_pending=lambda: bool(task_edit.toPlainText()), dictation=None)
        self.project = project
        self.turn_to(name)
        self.queued_messages = QueuedMessages(self)
        self.show()

    def turn_to(self, name):
        self.store = AgentWorkspaceStore(sessions_root=self.folder, session_id=name, mirror_project_history=False)
        self.store.ensure_session({"project_path": self.project} if self.project else {})
        self._refresh_transcript_view()

    def is_open(self):
        return self.isVisible() or self._compact_chat.compact

    def follow_field(self):
        pass

    def has_live_task(self):
        return self.live

    def conversation_navigation_locked(self):
        return False

    def dialogue_context(self):
        return self.context

    def _agent_settings_manager(self):
        return self.runtime.settings_manager

    def _context_payload(self):
        return {"source": "selector", "competence": "agent", "project_path": self.project}

    def _refresh_transcript_view(self):
        self.views.messages = {row["id"]: row for row in self.store.load_messages()}

    def submit_task_text(self, text, *, input_channel):
        messages = self.queued_messages
        self.consents.append(messages.consent)  # None: the person will be asked
        request = AgentChatRequest(f"task-{len(self.requests) + 1}", self.store.session_id, text,
                                   transient_images=messages.pictures)
        self.live = True
        _row, request = messages.begin(request, text=text, input_channel=input_channel, metadata={})
        request.messages.accepted()
        self.requests.append(request)
        self._refresh_transcript_view()
        return True

    def finish(self):
        self.queued_messages.queue.answer(role="assistant", content="Готово", metadata={})
        self.live = False
        self.queued_messages.settle()


@pytest.fixture
def program(tmp_path, monkeypatch, qapp, qtbot):
    settings = Settings({"ai_agent.enabled": True, "ai_agent.agent.default_backend": "custom",
                         "ai_agent.context.allow_images": True,
                         "ai_agent.context.default_payload_mode": "text_with_images"})
    monkeypatch.setattr(module, "model_access", lambda *_: ModelAccess(READY, ""))
    windows, selector = [], QWidget()
    qtbot.addWidget(selector)
    selector.settings_manager, selector.ai_agent_workspace = settings, None
    selector.show()
    monkeypatch.setattr(module, "conversation_coordinator", lambda: SimpleNamespace(windows=lambda: windows))
    monkeypatch.setattr(module, "application_surface_registry",
                        lambda: SimpleNamespace(windows=lambda kind: [selector] if kind == "selector" else []))

    def window(name, words="", **values):
        windows.append(made := Window(tmp_path / "dialogues", settings, name, **values))
        qtbot.addWidget(made)
        if words:
            made.store.append_message(role="user", content=words)
            made._refresh_transcript_view()
        return made

    def open_selector_agent_workspace(owner):
        if owner.ai_agent_workspace is None:
            owner.ai_agent_workspace = window("shared")
        return owner.ai_agent_workspace

    def create_attached_workspace(_owner, *, runtime, context, mirror_project_history):
        assert mirror_project_history and runtime.settings_manager is settings
        return window(f"separate-{len(windows)}", context=context)

    shown = []
    # The real modules need the whole program.
    monkeypatch.setitem(sys.modules, "ai_agent.ui.workspace", SimpleNamespace(
        create_attached_workspace=create_attached_workspace, show_agent_workspace=lambda made: shown.append(made) or made))
    monkeypatch.setitem(sys.modules, "ai_agent.ui.selector_integration", SimpleNamespace(
        open_selector_agent_workspace=open_selector_agent_workspace))

    service = ConversationService(tmp_path / "connected", connected=lambda _session: False)
    service.project = ConversationProject(path=MENU)
    messages, answers = AgentMessages(service, ExternalAgentActivity(), ScrephDialogues(service)), {}
    messages.done.connect(answers.__setitem__)
    messages.refused.connect(answers.__setitem__)

    def until(condition):
        deadline = time.monotonic() + 120
        while not condition():
            assert time.monotonic() < deadline
            qapp.processEvents()
            time.sleep(0.005)

    def rows():
        messages.refresh()
        until(lambda: not messages._reading)
        return [f"{row.agent} · {row.title}" for row in messages.rows]

    def send(row, text, **content):
        ticket = messages.send(row, text, **content)
        assert ticket not in answers  # the window has to know its ticket first
        until(lambda: ticket in answers)
        return answers[ticket]

    yield SimpleNamespace(messages=messages, service=service, settings=settings, window=window, windows=windows,
                          selector=selector, rows=rows, send=send, shown=shown)
    service.close()
    # Closing a QWidget alone only hides it. Release its queue and let qtbot
    # dispose of the dialogue and its timers while the test still owns them.
    for made in windows:
        made.queued_messages.leave()


def written(window, text):
    """The person has typed it in this dialogue, and the agent works on it."""
    window.queued_messages.queue.send(text, metadata={})
    window.queued_messages.settle()


def test_the_list_has_the_dialogues_the_person_can_write_to(program):
    program.window("menu", "Разметь меню")
    program.window("of-settings", "Настрой модель", project="")
    program.window("empty")
    program.window("elsewhere", "Другой проект", project=OTHER)
    program.window("hidden", "Свёрнутый").hide()
    program.window("of-a-run", "Работа сеанса", context=SimpleNamespace(source="runtime_workbench"))
    program.window("of-a-frame", "Разбор кадра").is_general = False
    program.window("of-codex", "Ведёт другой агент")._controlled_attached = True
    program.window("only-read", "Из архива").history_read_only = True
    compact = program.window("compact", "Рядом с Canvas")
    compact.hide()
    compact._compact_chat.compact = True
    assert program.rows() == ["Агент Screph · Разметь меню", "Агент Screph · Настрой модель",
                              "Агент Screph · Рядом с Canvas", "Агент Screph · новый диалог"]
    program.settings["ai_agent.enabled"] = False
    assert program.rows() == []


def test_all_agents_stand_in_the_order_of_the_last_message(program):
    code = program.service.create(session="s1", agent="codex-mcp-client")
    program.service.send(code, "Проверь имена")
    menu = program.window("menu", "Разметь меню")
    assert program.rows() == ["Codex · Проверь имена", "Агент Screph · Разметь меню", "Агент Screph · новый диалог"]
    time.sleep(1.1)
    written(menu, "И подписи")
    assert program.rows()[0] == "Агент Screph · Разметь меню"
    time.sleep(1.1)
    program.service.send(code, "И рамки")
    assert program.rows()[0] == "Codex · Проверь имена"


def test_the_first_reading_is_told_even_when_there_is_nobody(program):
    program.settings["ai_agent.enabled"] = False
    told = []
    program.messages.changed.connect(lambda: told.append(program.messages.ready))
    assert not program.messages.ready
    program.rows()
    program.rows()
    assert told == [True]


def test_model_connection_is_explained_before_sending_to_either_dialogue(program, monkeypatch):
    menu = program.window("menu", "Разметь меню")
    menu.views.model_access.access = ModelAccess(REFUSED, "Нужен ключ")
    program.settings["ai_agent.agent.default_backend"] = "openhands"
    monkeypatch.setattr(module, "model_access", lambda *_: ModelAccess(UNCHECKED, "Проверка входа"))
    program.rows()
    existing, new = program.messages.rows
    assert (existing.hint, new.hint) == ("Нужен ключ", "Проверка входа")
    assert existing.configure_model is new.configure_model is module.open_model_connections
    menu.views.model_access.access = ModelAccess(READY, "private@example.org")
    program.rows()
    assert program.messages.rows[0].hint == "прочтёт сразу" and program.messages.rows[0].configure_model is None


def test_a_free_agent_begins_and_the_field_of_its_window_stays(program):
    menu = program.window("menu", "Разметь меню")
    menu.views.task_edit.setPlainText("Недописанное")
    program.rows()
    row = program.messages.rows[0]
    assert row.hint == "прочтёт сразу" and row.takes_pictures and not row.asleep
    sent = program.send(row, "Сдвинь", objects=[ENTRY], images=[picture()])
    assert (sent.number, sent.recipient.conversation_id, sent.recipient.hint) == (1, "menu", "прочтёт сразу")
    (request,) = menu.requests
    assert request.text.startswith("Сдвинь\n[Objects of this message") and '"label": "Рамка «Вход»"' in request.text
    assert [image.rgba[:4] for image in request.transient_images] == [b"\xff\x00\x00\xff"]
    assert menu.views.task_edit.toPlainText() == "Недописанное" and not program.shown and menu.consents == [False]


def test_a_busy_agent_gets_the_message_in_its_turn(program):
    menu = program.window("menu")
    written(menu, "Разметь меню")
    program.rows()
    row, messages = program.messages.rows[0], menu.queued_messages
    assert row.hint == "прочтёт на ближайшем шаге, а с картинками — после текущей работы"
    edited = messages.queue.send("Выравни", metadata={})["id"]
    messages._begin_edit(edited)
    menu.views.task_edit.setPlainText("Выровняй")
    assert program.send(row, "Сдвинь").recipient.hint == "прочтёт на ближайшем шаге"
    assert program.send(row, "Что здесь?", images=[picture()]).recipient.hint == "ждёт конца текущей работы"
    assert menu.views.task_edit.toPlainText() == "Выровняй" and messages.save_edit()
    program.rows()
    assert program.messages.rows[0].hint == "ждёт конца текущей работы"  # nothing passes the picture
    menu._task_state.phase = "awaiting_confirmation"
    program.rows()
    assert program.messages.rows[0].hint == "ждёт вашего решения по карточке"
    menu._task_state.phase = ""
    menu.finish()
    assert [request.text for request in menu.requests] == [
        "Разметь меню", "[Message 2]\nВыровняй\n\n[Message 3]\nСдвинь\n\n[Message 4]\nЧто здесь?"]
    assert len(menu.requests[1].transient_images) == 1


def test_a_stopped_agent_goes_on_with_a_new_message(program):
    menu = program.window("menu")
    written(menu, "Разметь меню")
    menu.queued_messages.stop()
    menu.live = False
    program.rows()
    row = program.messages.rows[0]
    assert row.hint == "прочтёт сразу" and program.send(row, "Сдвинь").recipient.hint == "прочтёт сразу"
    assert menu.requests[-1].text == "Сдвинь"


def test_a_work_that_did_not_begin_leaves_one_message(program, monkeypatch):
    menu = program.window("menu", "Разметь меню")
    program.rows()

    def broken(*_args, **_values):
        raise RuntimeError("no model")

    monkeypatch.setattr(menu, "submit_task_text", broken)
    sent = program.send(program.messages.rows[0], "Сдвинь")
    assert sent.number == 1 and menu.queued_messages.queue.waiting == 1  # to repeat it would be to order it twice


def in_use():
    raise OSError("The file is in use")


def test_a_dialogue_that_cannot_be_read_hides_nobody_else(program, monkeypatch):
    menu, broken = program.window("menu", "Разметь меню"), program.window("broken", "Другое")
    program.rows()
    monkeypatch.setattr(broken.store, "load_session_summary", in_use)
    # The list is made in the GUI thread every few seconds: it must not read whole dialogues.
    monkeypatch.setattr(menu.store, "load_messages", lambda **_values: pytest.fail("the messages are on the screen"))
    assert program.rows() == ["Агент Screph · Разметь меню", "Агент Screph · новый диалог"]


def test_a_message_which_is_saved_is_not_refused(program, monkeypatch):
    menu = program.window("menu", "Разметь меню")
    program.rows()
    monkeypatch.setattr(menu.store, "load_session_summary", in_use)
    sent = program.send(program.messages.rows[0], "Сдвинь")
    assert (sent.number, sent.recipient.conversation_id) == (1, "menu") and len(menu.requests) == 1


def test_a_dialogue_with_images_in_the_history_of_its_engine_waits_for_the_person(program):
    menu = program.window("menu", "Разметь меню")
    program.settings["ai_agent.context.attachment_retention_mode"] = "full_project_artifacts"
    binding = ConversationStore(menu.store)
    binding.write({**binding.read(), "backend_id": "codex", "native_thread_id": "t1", "native_has_images": True})
    program.rows()
    row = program.messages.rows[0]
    assert row.hint == "ждёт вашего разрешения в диалоге"
    assert program.send(row, "Сдвинь").recipient.hint == row.hint and not menu.requests
    assert "есть изображения" in menu.queued_messages.held_label.text()
    menu.queued_messages.go_on()
    assert menu.consents == [None] and menu.requests[0].text == "Сдвинь"  # the window asks


def test_nothing_is_sent_while_codex_gets_the_new_requests(program):
    menu = program.window("menu", "Разметь меню")
    program.rows()
    row, new = program.messages.rows
    program.settings["ai_agent.agent.execution_surface"] = "codex_desktop"
    assert program.rows() == ["Агент Screph · новый диалог"]
    assert program.messages.rows[0].hint == "не прочтёт: новые запросы получает Codex"
    for recipient in (row, new):
        assert "сейчас получает Codex" in program.send(recipient, "Сдвинь")
    assert len(menu.store.load_messages()) == 1 and program.selector.ai_agent_workspace is None


def test_the_new_dialogue_takes_the_free_window_or_one_of_its_own(program):
    program.rows()
    (new,) = program.messages.rows
    assert new.own and not new.conversation_id and new.hint == "прочтёт сразу" and new.takes_pictures
    first = program.send(new, "Разметь меню").recipient
    shared = program.selector.ai_agent_workspace
    assert (first.conversation_id, first.title) == ("shared-new", "Разметь меню") and len(shared.requests) == 1
    time.sleep(1.1)  # the time of a message has whole seconds
    second = program.send(new, "Проверь имена").recipient  # the shared window works
    assert second.conversation_id == "separate-1" and program.windows[-1].requests[0].text == "Проверь имена"
    assert shared.store.session_id == "shared-new" and program.shown == [program.windows[-1]]
    assert program.rows() == ["Агент Screph · Проверь имена", "Агент Screph · Разметь меню",
                              "Агент Screph · новый диалог"]
    program.messages.show_own(first)
    assert program.shown[-1] is shared

    shared.finish()
    shared.views.task_edit.setPlainText("Недописанное")
    program.send(new, "Третье")
    assert shared.store.session_id == "shared-new" and shared.views.task_edit.toPlainText() == "Недописанное"


def test_a_message_that_cannot_be_taken_is_refused(program):
    menu = program.window("menu", "Разметь меню")
    program.rows()
    row, new = program.messages.rows
    assert "Напишите сообщение" in program.send(row, " ")
    assert "16000 знаков" in program.send(new, "x" * 20_000) and program.selector.ai_agent_workspace is None
    menu.hide()
    assert "закрыт" in program.send(row, "Сдвинь") and not menu.requests
    program.settings["ai_agent.enabled"] = False
    assert "выключен" in program.send(new, "Сдвинь")


@pytest.mark.parametrize("name, value", (
    ("ai_agent.context.allow_images", False), ("ai_agent.context.default_payload_mode", "text_only")))
def test_the_rows_say_when_pictures_are_not_allowed(program, name, value):
    program.window("menu", "Разметь меню")
    program.settings[name] = value
    program.rows()
    assert [row.takes_pictures for row in program.messages.rows] == [False, False]


def test_an_engine_with_its_own_history_takes_pictures_only_when_they_may_stay_there(program):
    program.settings["ai_agent.agent.default_backend"] = "codex"
    program.rows()
    assert not program.messages.rows[0].takes_pictures
    program.settings["ai_agent.context.attachment_retention_mode"] = "full_project_artifacts"
    program.rows()
    assert program.messages.rows[0].takes_pictures


def test_the_dialogue_shows_what_was_attached_and_opens_it(program, monkeypatch):
    opened = []
    monkeypatch.setattr("ai_agent.ui.message_links.QDesktopServices.openUrl", lambda url: opened.append(url.toLocalFile()) or True)
    monkeypatch.setattr("ai_agent.ui.message_links.object_owners",
                        lambda: SimpleNamespace(reveal=lambda target: opened.append(target.key) or DELETED))
    menu = program.window("menu")
    menu.queued_messages.receive("Сдвинь", objects=[ENTRY], images=[MessageImage(**picture())])
    row = next(row for row in menu.store.load_messages() if row["role"] == "user")
    menu.views.messages = {row["id"]: row}
    (shown,) = menu.queued_messages.shown([TranscriptMessage(row["id"], "user", "Вы", "as the store shows it")])
    assert shown.content == "Сдвинь" and shown.objects == (("1: Рамка «Вход»", "object:1"), ("Картинка 1", "image:1"))
    for _label, command in shown.objects:
        menu.views.transcript_view.command_activated.emit(row["id"], command)
    assert opened[0] == "e1" and opened[1].endswith(row["metadata"]["images"][0]["file"])
    assert "больше нет" in menu.views.status_label.text()


def test_a_waiting_message_keeps_its_pictures_when_the_program_starts_again(program):
    menu = program.window("menu")
    written(menu, "Разметь меню")
    menu.queued_messages.receive("Что здесь?", objects=[ENTRY], images=[MessageImage(**picture())])
    menu.queued_messages.leave()
    menu.live = False
    again = program.window("menu")
    assert again.queued_messages.queue.held and not again.requests
    again.queued_messages.go_on()
    assert len(again.requests[0].transient_images) == 1 and "Что здесь?" in again.requests[0].text
