"""Received changes in the interface: what is shown, what is switched and what the developer is told."""

from __future__ import annotations

import ast
import base64
from pathlib import Path
import re

import pytest
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QLabel, QPushButton, QWidget

from gui.program_changes import texts
from gui.program_changes.controller import ProgramChangesController
from gui.program_changes.received_group import ReceivedChangesGroup
from gui.program_changes.start_notice import StartNotice
from runtime.program_changes import startup
from runtime.program_changes.documents import digest
from runtime.program_changes.signatures import signed_file
from runtime.program_changes.store import OFF_START_FAILED, OFF_WITHDRAWN, ChangeStore
from tests.program_change_support import DeveloperKey, payload, program_copy, replacing, requested

REPOSITORY = Path(__file__).resolve().parents[1]
CORE = REPOSITORY / "runtime" / "program_changes"
ORIGINAL = "VALUE = 'original'\nOTHER = 1\n"


class Session(QObject):
    """The part of the support chat session that the controller may use."""

    requests_changed = Signal()
    change_fetched = Signal(int, bytes)
    request_failed = Signal(int, str)
    recipient_scope = "guest:1"

    def __init__(self):
        super().__init__()
        self.items, self.files, self.actions, self.fetched, self.failures = [], {}, [], [], []

    def requests(self):
        return [dict(item) for item in self.items]

    def fetch_change(self, number):
        self.fetched.append(number)
        if number in self.files:
            self.change_fetched.emit(number, self.files[number])
        else:
            self.requests_changed.emit()
            self.request_failed.emit(number, "network_error")
        return True

    def act_on_request(self, number, action, note=""):
        self.actions.append((number, action))
        item = next(item for item in self.items if item["number"] == number)
        item["state_version"] += 1
        self.requests_changed.emit()
        if self.failures:
            self.request_failed.emit(number, self.failures.pop(0))
        return True

    def offer(self, document, data, *, number=214, status="ready", feedback="", released_version=""):
        self.files[number] = data
        self.items = [item for item in self.items if item["number"] != number] + [{
            "number": number, "kind": "change", "status": status, "state_version": 6, "feedback": feedback,
            "released_version": released_version,
            "document_sha256": document.sha256,
            "change": {"sha256": digest(data), "size": len(data), "offered_at": "2026-12-24T10:00:00Z"}}]


@pytest.fixture
def key():
    return DeveloperKey(id="developer-1")


@pytest.fixture
def store(tmp_path, key):
    root = program_copy(tmp_path / "copy", {"demo/__init__.py": "", "demo/view.py": ORIGINAL})
    return ChangeStore(root, folder=tmp_path / "data", trust=key.trust)


@pytest.fixture
def session(qapp):
    return Session()


@pytest.fixture
def make(qtbot, store, session):
    created = []

    def controller(activation=None):
        created.append(ProgramChangesController(store=store, activation=activation or startup.Activation()))
        created[-1].attach(session)
        return created[-1]

    yield controller
    for item in created:
        item.cleanup()


@pytest.fixture
def parent(qtbot):
    widget = QWidget()
    qtbot.addWidget(widget)
    return widget


def signed(store, key, document, files=None, **options):
    files = files or {"demo/view.py": "VALUE = 'changed'\nOTHER = 1\n"}
    return key.sign(payload(document, modules=replacing(store, files), **options))


def settled(qtbot, controller):
    qtbot.waitUntil(lambda: controller._done is None and not controller._queue, timeout=10_000)
    qtbot.wait(1)  # queued news of the session
    qtbot.waitUntil(lambda: controller._done is None and not controller._queue, timeout=10_000)


def shown(controller):
    return {label.objectName(): label.text() for label in controller._dialog.findChildren(QLabel)
            if label.isVisibleTo(controller._dialog)}


def button(owner, name):
    return owner.findChild(QPushButton, name)


# --- Words ---------------------------------------------------------------------------------------


def _core_codes():
    """Every code that the core can raise, also through a helper that takes it as an argument."""
    trees = [ast.parse(path.read_text("utf-8")) for path in CORE.glob("*.py")
             if path.name != "__main__.py"]
    takes_code = {"need": 1, "ChangeRefused": 0}
    for node in (node for tree in trees for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)):
        names = [argument.arg for argument in node.args.args]
        if "code" in names and node.name != "__init__":
            takes_code[node.name] = names.index("code")
    found = set()
    for node in (node for tree in trees for node in ast.walk(tree)):
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) in takes_code:
            place = takes_code[node.func.id]
            values = node.args[place:place + 1]
        elif isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) == "code":
            values = [node.value]
        else:
            continue
        found |= {item.value for value in values for item in ast.walk(value) if isinstance(item, ast.Constant)
                  and isinstance(item.value, str) and re.fullmatch("[a-z]+(_[a-z]+)+", item.value)}
    return found


def test_every_refusal_of_the_core_is_explained_in_words(qapp):
    codes = _core_codes()
    assert {"signature_invalid", "path_protected", "view_record_invalid", "installation_invalid",
            "extension_path_invalid"} <= codes
    assert codes - texts.REFUSALS.keys() == set()
    ours = {"storage_failed", "unexpected", "change_not_offered", "operation_in_progress"}
    assert texts.REFUSALS.keys() - codes == ours, "a text for a code that nobody raises"
    for code in texts.REFUSALS:
        text = texts.refusal_text(code, "gui/view.py")
        assert not re.search(r"[a-z]+_[a-z]+|—", text), text
        assert re.search("[а-я]", text)
    assert "gui/view.py" in texts.refusal_text("base_changed", "gui/view.py")
    assert "repeated file" not in texts.refusal_text("change_extension_invalid", "repeated file")
    assert "№ 7" in texts.refusal_text("change_overlaps", "7")


# --- Review and switching ------------------------------------------------------------------------


def test_offered_change_is_loaded_reviewed_and_enabled_by_the_person(qtbot, make, store, key, session, parent):
    document = requested(store)
    data = signed(store, key, document, title="<b>Кнопка</b> скрыта", summary="<a href='x'>Подробно</a>\nВторая строка",
                  view=[{"window": "main", "target": "action", "path": "toolbar/run", "operation": "hide",
                         "value": None}])
    session.offer(document, data)
    controller = make()

    controller.review(214, parent)
    assert controller._dialog.isVisible() and not controller._dialog.isModal()
    assert "Получаем" in shown(controller)["changeStatus"]
    settled(qtbot, controller)

    dialog, visible = controller._dialog, shown(controller)
    assert session.fetched == [214] and store.records()[0].enabled is False
    assert visible["changeTitle"] == "<b>Кнопка</b> скрыта" and "<a href" in visible["changeSummary"]
    assert all(label.textFormat() == Qt.TextFormat.PlainText for label in dialog.findChildren(QLabel)
               if label.objectName().startswith("change"))
    assert "developer-1" in visible["changeFacts"]
    assert "Меняет файлов программы: 1" in visible["changeFacts"]
    assert "правами" in visible["changeWarning"]
    assert dialog.difference.lines.toPlainText().splitlines() == [
        "@@ -1,3 +1,3 @@", "-VALUE = 'original'", "+VALUE = 'changed'", " OTHER = 1", " "]
    dialog.difference.selector.setCurrentIndex(1)
    assert dialog.difference.lines.toPlainText() == "Скрыть main / toolbar/run"
    assert button(dialog, "changeSwitch").text() == "Включить" and button(dialog, "changeClose").text() == "Не сейчас"
    assert button(dialog, "changeClose").isDefault() and not button(dialog, "changeSwitch").autoDefault()
    assert session.actions == []

    button(dialog, "changeSwitch").click()
    settled(qtbot, controller)
    assert store.records()[0].enabled is True and session.actions == [(214, "installed")]
    assert shown(controller)["changeStatus"] == "Включено. Заработает после перезапуска."
    assert button(dialog, "changeSwitch").text() == "Выключить"

    button(dialog, "changeSwitch").click()
    settled(qtbot, controller)
    assert store.records()[0].enabled is False and session.actions[1:] == [(214, "reverted")]


def test_known_change_is_reviewed_again_without_loading(qtbot, make, store, key, session, parent):
    document = requested(store)
    data = signed(store, key, document)
    store.receive(data)
    session.offer(document, data)
    controller = make()
    controller.review(214, parent)
    settled(qtbot, controller)
    assert session.fetched == [] and "changeTitle" in shown(controller)


def _foreign_key(store, key, document):
    return signed(store, DeveloperKey(id="developer-1"), document)


def _edited_after_signing(store, key, document):
    before, after = (payload(document, title=title, modules=replacing(store, {"demo/view.py": "A = 1\n"}))
                     for title in ("Before", "After"))
    return signed_file(after, [(key.id, key.signature(before))])


def _other_request(store, key, document):
    return signed(store, key, requested(store, number=215), number=215)


@pytest.mark.parametrize("prepare, words", [
    (_foreign_key, "незнакомым ключом"), (_edited_after_signing, "Подпись не подходит"),
    (_other_request, "другого запроса"),
    (lambda *_: b"<html>", "составлен неверно")])
def test_file_that_is_not_accepted_is_explained_and_not_kept(qtbot, make, store, key, session, parent, prepare, words):
    document = requested(store)
    session.offer(document, prepare(store, key, document))
    controller = make()
    controller.review(214, parent)
    settled(qtbot, controller)
    visible = shown(controller)
    assert words in visible["changeStatus"] and "changeTitle" not in visible
    assert not button(controller._dialog, "changeSwitch").isVisibleTo(controller._dialog)
    assert store.records() == () and not store.state_path.exists()


def test_connection_failure_is_shown_and_the_next_attempt_works(qtbot, make, store, key, session, parent):
    document = requested(store)
    data = signed(store, key, document)
    session.offer(document, data)
    session.files.clear()
    controller = make()
    controller.review(214, parent)
    settled(qtbot, controller)
    assert "Проверьте связь" in shown(controller)["changeStatus"]
    session.files[214] = data
    controller.review(214, parent)
    settled(qtbot, controller)
    assert "changeTitle" in shown(controller)


def test_late_answer_does_not_replace_the_change_opened_after_it(qtbot, make, store, key, session, parent):
    first, second = requested(store), requested(store, number=215)
    session.offer(first, signed(store, key, first, title="Первое"))
    session.offer(second, signed(store, key, second, number=215, change_id="2" * 32, title="Второе"), number=215)
    controller = make()
    controller.review(214, parent)
    controller.review(215, parent)
    settled(qtbot, controller)
    assert shown(controller)["changeTitle"] == "Второе"


def test_second_click_waits_for_the_same_file_and_another_account_ends_the_wait(
        qtbot, make, store, key, session, parent, monkeypatch):
    document = requested(store)
    data = signed(store, key, document)
    session.offer(document, data)
    monkeypatch.setattr(session, "fetch_change", lambda number: session.fetched.append(number))
    controller = make()
    for _click in range(2):
        controller.review(214, parent)
        settled(qtbot, controller)
    assert session.fetched == [214] and "Получаем" in shown(controller)["changeStatus"]
    session.change_fetched.emit(214, data)
    settled(qtbot, controller)
    assert "changeTitle" in shown(controller)

    session.offer(document, signed(store, key, document, revision=2, change_id="2" * 32))
    controller.review(214, parent)
    settled(qtbot, controller)
    session.items = []
    session.requests_changed.emit()
    settled(qtbot, controller)
    assert "больше не предлагает" in shown(controller)["changeStatus"]


def test_change_for_other_files_cannot_be_enabled(qtbot, make, store, key, session, parent):
    document = requested(store)
    session.offer(document, signed(store, key, document))
    (store.root / "demo/view.py").write_text("VALUE = 'my own'\n", "utf-8")
    controller = make()
    controller.review(214, parent)
    settled(qtbot, controller)
    assert "отличаются" in shown(controller)["changeStatus"] and "demo/view.py" in shown(controller)["changeStatus"]
    assert not button(controller._dialog, "changeSwitch").isEnabled()


def test_key_that_did_not_sign_is_not_named_as_a_signer(qtbot, make, store, key, session, parent):
    other = DeveloperKey(id="another")
    store.trust.keys[other.id] = other.blob
    document = requested(store)
    raw = payload(document, modules=replacing(store, {"demo/view.py": "A = 1\n"}))
    session.offer(document, signed_file(raw, [(other.id, key.signature(raw)), (key.id, key.signature(raw))]))
    controller = make()
    controller.review(214, parent)
    settled(qtbot, controller)
    assert "developer-1" in shown(controller)["changeFacts"] and "another" not in shown(controller)["changeFacts"]


def test_invisible_characters_of_the_code_are_shown(qtbot, make, store, key, session, parent):
    document = requested(store)
    session.offer(document, signed(store, key, document, {"demo/view.py": "A = 1  # \u202e hidden\n"}))
    controller = make()
    controller.review(214, parent)
    settled(qtbot, controller)
    assert "+A = 1  # \\u202e hidden" in controller._dialog.difference.lines.toPlainText()


# --- The report to the developer and the withdrawal ----------------------------------------------


def test_report_is_repeated_with_the_new_state_and_a_final_failure_is_said(qtbot, make, store, key, session):
    document = requested(store)
    data = signed(store, key, document)
    record, _change = store.receive(data)
    session.offer(document, data)
    controller = make()
    settled(qtbot, controller)
    session.failures = ["state_changed"]
    controller.set_enabled(record.id, True)
    settled(qtbot, controller)
    qtbot.waitUntil(lambda: len(session.actions) == 2)
    assert session.actions == [(214, "installed")] * 2 and controller.message(record.id) == ""

    session.failures = ["network_error"]
    controller.set_enabled(record.id, False)
    settled(qtbot, controller)
    assert session.actions[2:] == [(214, "reverted")]
    assert "не удалось" in controller.message(record.id) and store.records()[0].enabled is False


def test_switch_without_a_chat_is_reported_when_the_chat_opens(qtbot, make, store, key, session):
    document = requested(store)
    data = signed(store, key, document)
    record, _change = store.receive(data)
    store.enable(record.id)
    store.disable(record.id)  # an earlier run of the program, its chat was never opened
    controller = make()
    settled(qtbot, controller)
    assert session.actions == []
    session.offer(document, data)
    session.requests_changed.emit()
    qtbot.waitUntil(lambda: bool(session.actions))
    session.requests_changed.emit()
    settled(qtbot, controller)
    assert session.actions == [(214, "reverted")]


def test_change_that_was_never_enabled_is_not_reported(qtbot, make, store, key, session):
    document = requested(store)
    data = signed(store, key, document)
    store.receive(data)
    session.offer(document, data)
    controller = make()
    session.requests_changed.emit()
    settled(qtbot, controller)
    assert session.actions == []


@pytest.mark.parametrize("status", ["review", "received", "shipped", "closed"])
def test_change_that_the_site_no_longer_offers_is_turned_off(qtbot, make, store, key, session, status):
    document = requested(store)
    data = signed(store, key, document)
    record, _change = store.receive(data)
    store.enable(record.id)
    session.offer(document, data, status=status)
    controller = make()
    settled(qtbot, controller)
    assert store.records()[0].enabled

    session.items[0]["change"] = None
    session.requests_changed.emit()
    settled(qtbot, controller)
    assert not store.records()[0].enabled
    assert store.records()[0].off_reason == OFF_WITHDRAWN
    assert session.actions == []  # the developer did it, not the person


def test_failed_withdrawal_is_not_repeated_until_the_next_news(qtbot, make, store, key, session, monkeypatch):
    document = requested(store)
    data = signed(store, key, document)
    record, _change = store.receive(data)
    session.offer(document, data)
    session.items[0].update(change=None, status="review")
    tries = []

    def disable(change_id, reason):
        tries.append(reason)
        raise PermissionError("busy")

    monkeypatch.setattr(store, "disable", disable)
    controller = make()
    settled(qtbot, controller)
    qtbot.wait(50)
    settled(qtbot, controller)
    assert tries == [OFF_WITHDRAWN] and "на диске" in controller.message(record.id)
    session.requests_changed.emit()
    settled(qtbot, controller)
    assert len(tries) == 2


# --- The list and the quiet line -----------------------------------------------------------------


def group_of(qtbot, controller):
    holder = QWidget()
    qtbot.addWidget(holder)
    group = ReceivedChangesGroup(holder, controller=controller)
    return holder, group


def test_list_is_absent_until_something_is_received(qtbot, make, store, key, session, parent):
    requested(store)  # a request alone brings nothing to show
    controller = make()
    holder, group = group_of(qtbot, controller)
    assert not group.isVisibleTo(holder)
    document = requested(store, number=215)
    session.offer(document, signed(store, key, document, number=215, title="<i>Название</i>"), number=215)
    controller.review(215, parent)
    settled(qtbot, controller)
    assert group.isVisibleTo(holder)
    assert group.findChild(QLabel, "receivedChangeTitle").text() == "<i>Название</i>"
    assert group.findChild(QLabel, "receivedChangeState").text() == "Получено, ещё не включалось."
    assert "--without-changes" in group.hint_label.text()
    assert all(label.textFormat() == Qt.TextFormat.PlainText for label in group.findChildren(QLabel))


def test_list_switches_reviews_and_leads_to_the_request(qtbot, make, store, key, session):
    document = requested(store)
    data = signed(store, key, document)
    record, _change = store.receive(data)
    session.offer(document, data)
    controller = make()
    holder, group = group_of(qtbot, controller)
    settled(qtbot, controller)
    switch = button(group, "receivedChangeSwitch")
    assert not button(group, "receivedChangeRequest").isVisibleTo(holder)
    opened = []
    controller.set_request_opener(lambda sha256, window: opened.append((sha256, window)))
    button(group, "receivedChangeRequest").click()
    assert opened == [(document.sha256, holder)]

    switch.click()  # never enabled before: the explanation comes first
    settled(qtbot, controller)
    assert not store.records()[0].enabled and controller._dialog.change_id == record.id
    button(controller._dialog, "changeSwitch").click()
    settled(qtbot, controller)
    assert switch.text() == "Выключить"
    switch.click()
    assert not switch.isEnabled()  # until the answer
    settled(qtbot, controller)
    assert switch.isEnabled() and switch.text() == "Включить" and store.records()[0].off_reason == "person"
    controller._dialog.close()
    switch.click()
    settled(qtbot, controller)
    assert store.records()[0].enabled and controller._dialog is None


def test_states_of_a_change_are_said_in_words(qtbot, make, store, key, session):
    document = requested(store)
    record, change = store.receive(signed(store, key, document))
    store.enable(record.id)
    controller = make(startup.Activation(applied={record.id: change}))
    _holder, group = group_of(qtbot, controller)
    settled(qtbot, controller)
    state = group.findChild(QLabel, "receivedChangeState")
    assert state.text() == "Включено и действует."
    controller.set_enabled(record.id, False)
    settled(qtbot, controller)
    assert state.text() == "Выключено. Перестанет действовать после перезапуска."

    (store.root / "demo/view.py").write_text("VALUE = 'changed'\nOTHER = 1\n", "utf-8")
    controller.refresh()
    settled(qtbot, controller)
    assert state.text() == "Уже есть в вашей версии программы."
    assert not button(group, "receivedChangeSwitch").isEnabled()
    (store.root / "demo/view.py").write_text(ORIGINAL, "utf-8")
    controller.set_enabled(record.id, True)
    settled(qtbot, controller)
    (store.root / "demo/view.py").write_text("VALUE = 'update'\n", "utf-8")
    controller.refresh()
    settled(qtbot, controller)
    assert state.text().startswith("На паузе.") and button(group, "receivedChangeSwitch").text() == "Выключить"


def test_a_change_that_became_a_part_of_the_program_is_not_a_problem(qtbot, make, store, key, session):
    document = requested(store)
    data = signed(store, key, document)
    record, _change = store.receive(data)
    store.enable(record.id)
    (store.root / "demo/view.py").write_text("VALUE = 'next version'\n", "utf-8")
    controller = make(startup.Activation(refused={record.id: ("base_changed", "demo/view.py")}))
    _holder, group = group_of(qtbot, controller)
    settled(qtbot, controller)
    problem = group.findChild(QLabel, "receivedChangeProblem")
    assert controller.notices and "из другой переписки" in problem.text()  # nothing is known about the request

    session.offer(document, data, status="shipped", released_version="2.4")
    session.requests_changed.emit()
    settled(qtbot, controller)
    assert controller.notices == () and problem.text() == ""
    assert group.findChild(QLabel, "receivedChangeState").text() == "Больше не применяется: вошло в версию 2.4."


def test_failed_start_is_said_quietly_in_the_chat_and_in_the_list(qtbot, make, store, key, session, parent):
    first, second = requested(store), requested(store, number=215)
    failed, _change = store.receive(signed(store, key, first, title="Сломалось"))
    refused, _change = store.receive(signed(store, key, second, {"demo/new.py": "A = 1\n"}, number=215,
                                            change_id="2" * 32, title="Не применилось"))
    store.enable(failed.id)
    store.enable(refused.id)
    store.disable(failed.id, OFF_START_FAILED)
    controller = make(startup.Activation(refused={refused.id: ("modules_already_loaded", "demo")},
                                         turned_off=(failed.id,)))
    notice = StartNotice(controller, parent)
    assert not notice.isVisibleTo(parent)
    _holder, group = group_of(qtbot, controller)
    settled(qtbot, controller)
    assert notice.isVisibleTo(parent) and "«Сломалось» выключено" in notice.text()
    assert "«Не применилось» не действует" in notice.text() and controller._dialog is None
    states = [label.text() for label in group.findChildren(QLabel, "receivedChangeState")]
    assert any("не запустилась" in text for text in states) and any("Не действует." in text for text in states)

    controller.set_enabled(failed.id, True)
    controller.set_enabled(refused.id, False)
    settled(qtbot, controller)
    assert not notice.isVisibleTo(parent)


def test_old_failure_and_a_reason_that_is_gone_are_not_repeated_in_the_chat(qtbot, make, store, key, session):
    first, second = requested(store), requested(store, number=215)
    failed, _change = store.receive(signed(store, key, first))
    paused, _change = store.receive(signed(store, key, second, {"demo/new.py": "A = 1\n"}, number=215,
                                           change_id="2" * 32))
    store.enable(failed.id)
    store.enable(paused.id)
    store.disable(failed.id, OFF_START_FAILED)  # an earlier start; the person has already seen it
    controller = make(startup.Activation(refused={paused.id: ("base_changed", "demo/new.py")}))
    settled(qtbot, controller)
    assert controller.notices == ()
    assert [texts.state_text(item) for item in controller.received] == [
        "Выключено: программа с ним не запустилась.", "Включено. Заработает после перезапуска."]

    (store.root / "demo/new.py").write_text("B = 1\n", "utf-8")
    controller.refresh()
    settled(qtbot, controller)
    assert "отличаются" in controller.notices[0] and len(controller.notices) == 1


def test_start_without_changes_is_named(qtbot, make, store, key, session):
    record, _change = store.receive(signed(store, key, requested(store)))
    store.enable(record.id)
    controller = make(startup.Activation(switched_off=True))
    _holder, group = group_of(qtbot, controller)
    settled(qtbot, controller)
    assert "запущена без изменений" in group.findChild(QLabel, "receivedChangeState").text()


def test_damaged_list_is_explained_and_can_be_started_again(qtbot, make, store, key, session):
    store.receive(signed(store, key, requested(store)))
    store.state_path.write_text("{", "utf-8")
    controller = make()
    holder, group = group_of(qtbot, controller)
    settled(qtbot, controller)
    assert "повреждён" in group.problem_label.text() or "неверно" in group.problem_label.text()
    group.reset_button.click()
    settled(qtbot, controller)
    assert not store.state_path.exists() and not group.isVisibleTo(holder)


def test_nothing_is_created_while_nothing_was_received(qtbot, make, store, session):
    controller = make()
    group_of(qtbot, controller)
    controller.refresh()
    settled(qtbot, controller)
    assert not store.folder.exists()


class Settings:
    def get_setting(self, _key, default=None, **_kwargs):
        return default

    def set_setting(self, *_arguments):
        return True


def test_updates_page_uses_the_controller_of_the_process(qtbot, qapp, monkeypatch, tmp_path):
    from gui.account_updates import AccountUpdatesWidget
    from gui.program_changes.controller import program_changes_controller

    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(qapp, "_program_changes", None, raising=False)
    page = AccountUpdatesWidget(Settings())
    qtbot.addWidget(page)
    assert page.received_changes._controller is program_changes_controller()
    assert not page.received_changes.isVisibleTo(page) and not (tmp_path / "changes").exists()
    program_changes_controller().cleanup()


@pytest.fixture
def chat(qtbot, monkeypatch, tmp_path, make):
    """The real chat window and session with the store of the test; no process and no network."""
    from gui.feedback.workspace import FeedbackWorkspace

    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "config"))
    controller = make(startup.Activation(refused={"1" * 32: ("modules_already_loaded", "demo")}))
    monkeypatch.setattr("gui.feedback.workspace.program_changes_controller", lambda: controller)
    workspace = FeedbackWorkspace(Settings())
    workspace.configure_support(None, available=True)
    session, sent = workspace.support_session(), []
    for name in ("start_polling", "stop_polling"):
        monkeypatch.setattr(session.controller, name, lambda *_: None)
    monkeypatch.setattr(session.controller, "refresh", lambda **_: None)
    monkeypatch.setattr(session.controller, "run_request_operation", lambda *operation: sent.append(operation))
    workspace.show_support()
    yield workspace, session, sent
    workspace.cleanup()


def test_review_opens_from_the_card_of_the_real_chat(qtbot, chat, store, key):
    workspace, session, sent = chat
    view, controller = workspace._dialog.chat, workspace.program_changes
    document = requested(store)
    data = signed(store, key, document)
    request = {"number": 214, "kind": "change", "status": "ready", "resolution": "", "state_version": 6,
               "title": "", "note": "", "message_id": None, "document_sha256": document.sha256, "ai_consent": False,
               "feedback": "", "released_version": "", "duplicate_of": None,
               "change": {"sha256": digest(data), "size": len(data), "offered_at": ""},
               "created_at": "", "updated_at": ""}
    session._on_thread_loaded({
        "messages": [], "requests": [request], "context_support": {"recipient_scope": "guest:1"},
        "change_requests": {"schema": "screph.change-request.v1", "open_limit": 3, "ai": None}})

    view.change_review_requested.emit(214)
    qtbot.waitUntil(lambda: bool(sent), timeout=10_000)
    assert sent.pop() == ("chat.fetch-change", {"number": 214}) and controller._dialog.isVisible()
    session.controller.request_answered.emit(
        "chat.fetch-change", {"content_base64": base64.b64encode(data).decode("ascii")})
    settled(qtbot, controller)
    assert "changeTitle" in shown(controller)

    button(controller._dialog, "changeSwitch").click()
    settled(qtbot, controller)
    qtbot.waitUntil(lambda: bool(sent))
    assert sent == [("chat.act-request", {"number": 214, "action": "installed", "state_version": 6, "note": ""})]
    notice = view.findChild(QLabel, "programChangesNotice")
    assert notice.isVisibleTo(view) and "не действует" in notice.text()
    assert controller.can_open_requests
    controller.open_request(document.sha256)
    assert workspace._dialog.is_support_destination
