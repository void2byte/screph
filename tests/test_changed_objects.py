"""What an agent has changed stands under its answer and in its journal, and opens from there."""

import json
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QMenu

from ai_agent.ui import changed_objects as module, chat_canvas
from ai_agent.ui.changed_objects import KEY, changed_link, changed_objects
from ai_agent.ui.history_timeline import render_history_timeline
from screen_selector.selector.application.undo.project_command import SubjectRef
from ui_common.context_picker.objects import ObjectFacts, ObjectOwners
from tests.test_connected_agent_chat import AGENT, window  # noqa: F401


class Reader:
    def project_id(self):
        return "menu"

    def read(self, targets):
        kinds = {"element": "frame"}
        rows = (json.loads(target.key) for target in targets)
        return [ObjectFacts(kinds.get(kind, kind), f"{kind} {key}", {}) for _project, kind, key, _part in rows]


@pytest.fixture
def selector(monkeypatch):
    owners, reader = ObjectOwners(), Reader()
    owners.register("selector", reader)
    monkeypatch.setattr(module, "object_owners", lambda: owners)
    canvas = SimpleNamespace(
        elements_cache={str(number): SimpleNamespace(uuid_val=f"key-{number}") for number in range(1, 6)},
        features_cache={"feat_1": SimpleNamespace(id="feat_1")},
        data_manager=SimpleNamespace(current_project_id="menu"))
    return SimpleNamespace(canvas_controller=canvas, reader=reader)


def subjects(*named):
    return [SubjectRef(*item) for item in named]


def test_the_objects_of_a_change_are_named_and_counted(selector, monkeypatch):
    rows = changed_objects(selector, subjects(
        ("element", "1"), ("element", "2"), ("feature", "feat_1"), ("element", "77"), ("canvas_layer_stack", "x")))
    assert [(row["kind"], row.get("label")) for row in rows] == [
        ("frame", "element key-1"), ("frame", "element key-2"), ("feature", "feature feat_1"), ("gone", None)]
    link = changed_link(rows + changed_objects(selector, subjects(("element", "2"))))
    assert link["label"] == "Изменено: рамок — 2, признаков — 1, удалено — 1"
    assert [row["label"] for row in link["members"]] == ["element key-1", "element key-2", "feature feat_1"]
    single = changed_link(rows[:1])
    assert single["label"] == "Изменено: element key-1" and single["target"] == rows[0]["target"]
    assert changed_link([]) is None and changed_objects(None, subjects(("element", "1"))) == []
    monkeypatch.setattr(module, "MOST", 2)
    many = changed_link(changed_objects(selector, subjects(*(("element", str(number)) for number in range(1, 6)))))
    assert many["label"] == "Изменено: рамок — 2, ещё 3" and len(many["members"]) == 2
    selector.canvas_controller.data_manager.current_project_id = ""
    assert changed_objects(selector, subjects(("element", "1"))) == []


def test_an_answer_speaks_for_its_steps_and_opens_each_object(window, selector, monkeypatch):  # noqa: F811
    message = window.service.send(window.code, "Отметь кнопки")
    window.service.inbox(AGENT)
    _code, store = window.service.open_task(AGENT, "t1", message_id=message)
    store.append_message(role="user", content="Отметить", metadata={"input_channel": "control"})
    for number in ("1", "2"):
        store.append_message(role="assistant", content="Готово", metadata={
            "action_kind": "canvas.create_regions", "status": "applied",
            KEY: changed_objects(selector, subjects(("element", number)))})
    monkeypatch.setattr(chat_canvas, "_selectors", lambda: [selector])
    asked = []
    monkeypatch.setattr(chat_canvas, "canvas_places", lambda _window, targets: asked.append(targets) or [
        () for _message in targets])
    monkeypatch.setattr(chat_canvas.ChatCanvases, "_watch", lambda *_args: None)
    selector.agent_region_review = None
    step = [item for item in window.shown().values() if item.objects][-1]
    assert step.objects == (("Изменено: рамок — 2", "object:changed"),)  # while it works, its last step says it
    assert [json.loads(target.key)[2] for target in asked[-1][0]] == ["key-1", "key-2"]
    window.service.begin_change("t1")
    window.service.record_change("t1", "canvas.create_regions", "applied")
    reply = window.service.reply(AGENT, key="1", outcome="done", message_id=message, text="Отмечены")["reply_id"]
    shown = window.shown()[reply]
    link = ("Изменено: рамок — 2", "object:changed")
    assert link in shown.objects and "Изменено в Screph" not in shown.content
    window.click(reply, link[0])
    menu = next(item for item in window.chat.findChildren(QMenu) if len(item.actions()) == 2)
    menu.actions()[1].trigger()
    assert [json.loads(target.key)[2] for target in window.owner.shown] == ["key-2"]
    menu.close()


def test_the_journal_leads_to_the_objects(selector):
    rows = changed_objects(selector, subjects(("element", "1"), ("feature", "feat_1")))
    html, links = render_history_timeline([
        {"kind": "action_apply_result", "metadata": {"action_kind": "canvas.move_objects", KEY: rows}},
        {"kind": "action_apply_result", "metadata": {"action_kind": "canvas.undo"}}], ())
    ((url, link),) = links.items()
    assert f'<a href="{url}">Изменено: рамок — 1, признаков — 1</a>' in html and link["members"] == rows
