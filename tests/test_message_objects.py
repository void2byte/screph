"""Objects of a message: their address, their owner's word for them and what has changed."""

import json

import pytest

from ui_common.context_picker.contracts import TargetRef
from ui_common.context_picker.objects import (
    ObjectFacts, ObjectOwners, message_object, object_address, object_target)


def target(native, *, owner="selector", project="menu"):
    return TargetRef("domain", owner, json.dumps([project, "element", native, ""], separators=(",", ":")),
                     project_id=project)


class Window:
    """Frames of one open project by their key."""

    def __init__(self, project="menu", **frames):
        self.project, self.frames, self.calls, self.shown = project, frames, 0, []

    def project_id(self):
        return self.project

    def find(self, reference):
        return target(reference["id"], project=self.project) if reference["id"] in self.frames else None

    def read(self, targets):
        self.calls += 1
        rows = [self.frames.get(json.loads(item.key)[2]) for item in targets]
        return [row and ObjectFacts("frame", row["name"], row, {"action": "element.move"}) for row in rows]

    def pictures(self, targets):
        raise RuntimeError("no picture")

    def reveal(self, item):
        self.shown.append(item)


def objects_of(owners, *natives):
    rows = owners.read([target(native) for native in natives])
    return [{"number": number, **message_object(target(native), facts)}
            for number, (native, (_state, facts)) in enumerate(zip(natives, rows), 1)]


@pytest.fixture
def window():
    return Window(a={"name": "Вход", "bounds": (1, 2, 30, 40)}, b={"name": "Выход", "bounds": (5, 6, 7, 8)})


@pytest.fixture
def owners(window):
    owners = ObjectOwners()
    owners.register("selector", window)
    return owners


def test_an_object_is_compared_with_what_was_sent(owners, window):
    sent = objects_of(owners, "a", "b")
    assert [row["state"] for row in owners.resolve(sent)] == ["same", "same"]
    window.frames["a"] = {"name": "Вход", "bounds": (1, 2, 30, 50)}
    del window.frames["b"]
    first, second = owners.resolve(sent)
    assert (first["state"], first["changed"], first["facts"]["bounds"]) == ("changed", ["bounds"], [1, 2, 30, 50])
    assert second["state"] == "deleted" and second["facts"]["name"] == "Выход"  # as it was sent


def test_a_set_is_the_same_while_all_its_members_are(owners, window):
    members = objects_of(owners, "a", "b")
    window.calls = 0
    (row,) = owners.resolve([{"number": 1, "kind": "set", "members": members}])
    assert row["state"] == "same" and window.calls == 1  # one read for the whole set
    window.frames["b"] = {**window.frames["b"], "name": "Назад"}
    (row,) = owners.resolve([{"number": 1, "kind": "set", "members": members}])
    assert row["state"] == "changed" and [item["state"] for item in row["members"]] == ["same", "changed"]


def test_an_object_of_another_project_or_of_no_window_is_not_replaced(owners, window):
    sent = objects_of(owners, "a")
    window.project = "other"
    assert owners.resolve(sent)[0]["state"] == "other_project"
    assert owners.reveal(target("a")) == "other_project"
    window.project = ""  # the window is closed
    assert owners.resolve(sent)[0]["state"] == "unavailable"
    assert owners.resolve([{**sent[0], "target": target("a", owner="learning").to_dict()}])[0]["state"] == "unavailable"


def test_the_window_with_the_project_answers_and_an_owners_error_costs_only_its_answer(owners, window):
    second = Window("other", a={"name": "Чужая"})
    owners.register("selector", second)
    (state, facts), = owners.read([target("a", project="other")])
    assert state == "same" and facts.label == "Чужая"
    assert owners.pictures([target("a")]) == [None]
    assert owners.reveal(target("a")) == "same" and window.shown == [target("a")] and not second.shown
    assert owners.reveal(target("gone")) == "deleted" and len(window.shown) == 1
    assert owners.find({"object_kind": "element", "id": "a"}) == target("a")
    assert owners.find({"object_kind": "element", "id": "zz"}) is None


def test_a_fact_that_cannot_be_read_now_is_not_a_change(owners, window):
    unknown = {"state": "unavailable"}
    window.frames["a"]["place"] = {"frame_index": 1}
    sent = objects_of(owners, "a")
    window.frames["a"]["place"] = unknown
    assert owners.resolve(sent)[0]["state"] == "same"
    window.frames["a"]["name"] = "Назад"
    assert owners.resolve(sent)[0]["changed"] == ["name"]
    sent = objects_of(owners, "a")
    window.frames["a"]["place"] = {"frame_index": 2}
    assert owners.resolve(sent)[0]["state"] == "same"


def test_an_agent_names_an_object_by_its_address_too(owners, window):
    address = object_address(target("a"))
    assert owners.find({"address": address}) == target("a")
    del window.frames["a"]
    for gone in (address, object_address(target("b", project="other")), "screph://object/", "a", None):
        assert owners.find({"address": gone}) is None


def test_what_cannot_be_read_now_is_not_called_deleted(owners, window, monkeypatch):
    sent = objects_of(owners, "a", "b")
    answers = owners.read([target("a"), target("b")])
    monkeypatch.setattr(window, "read", lambda targets: ["unavailable", answers[1][1]])
    assert [row["state"] for row in owners.resolve(sent)] == ["unavailable", "same"]
    # A button belongs to no project: an open window of its owner says nothing about it.
    assert owners.read([TargetRef("ui", "selector", "save_button")]) == [("unavailable", None)]


@pytest.mark.parametrize("key", (
    ["menu", "element", "3f2a-11", ""], ["asset", "rev", 1284, None, "member/1"], ["1284", "null", "Шаг 1"]))
def test_an_address_names_exactly_one_object(key):
    item = TargetRef("domain", "capture", json.dumps(key, ensure_ascii=False, separators=(",", ":")),
                     project_id="menu")
    assert object_target(object_address(item)) == item
    with pytest.raises(ValueError):
        object_target("screph://timeline/1")
    assert object_address(TargetRef("ui", "selector", "save_button")) == ""
