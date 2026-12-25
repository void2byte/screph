"""What an agent is told of the attached objects: numbers, sets, limits and the owner's words when it is sent."""

import json

import pytest

from feedback.agent_message import agent_message
from feedback.draft import MAX_OBJECTS, FeedbackDraft
from feedback.store import FeedbackStore
from feedback.text_references import link_text, links, observation_url, reference_ids
from ui_common.context_picker.contracts import ContextEnvelope, Observation, Rect, TargetRef
from ui_common.context_picker.objects import ObjectFacts, ObjectOwners

METADATA = '{"entity_kind":"element","schema":"selector-feedback.v1"}'


def frame(native, identity="", *, project="menu", label="Рамка"):
    key = json.dumps([project, "element", native, ""], separators=(",", ":"))
    return Observation(identity or f"seen-{native}", TargetRef("domain", "selector", key, project_id=project),
                       "canvas", "2026-12-24T10:00:00Z", label, Rect(1, 2, 30, 40), METADATA, level="domain")


def button(identity="button"):
    return Observation(identity, TargetRef("ui", "settings", "save"), "settings", "2026-12-24T10:00:00Z",
                       "Кнопка [Сохранить]", Rect(1, 2, 30, 40), '{"enabled":true,"kind":"button"}')


def link(draft, number):
    item = next(item for item in draft.objects if item.number == number)
    return link_text(item.label, observation_url(item.id))


class Selector:
    """The open project ``menu``: its frames by their key."""

    def __init__(self, **names):
        self.names, self.calls = names, 0

    def project_id(self):
        return "menu"

    def read(self, targets):
        self.calls += 1
        natives = [json.loads(target.key)[2] for target in targets]
        return [ObjectFacts("frame", f"Рамка «{self.names[native]}»", {"id": native, "name": self.names[native]},
                            {"action": "elements.read", "arguments": {"id": native}})
                if native in self.names else None for native in natives]


@pytest.fixture
def selector():
    return Selector(a="Вход", b="Выход")


@pytest.fixture
def owners(selector):
    owners = ObjectOwners()
    owners.register("selector", selector)
    return owners


def numbers(draft):
    return {item.id: item.number for item in draft.objects}


def set_name(count):
    return f"Набор: {count} рамки"


def test_a_number_stays_with_its_object(tmp_path):
    draft = FeedbackDraft(inline_references=True)
    draft.add_observations((frame("a"), frame("b"), frame("c")))
    draft.set_text(f"Сдвинь {link(draft, 1)} к {link(draft, 2)}")
    draft.remove("seen-b")
    draft.add_observations((frame("d"),))
    assert numbers(draft) == {"seen-a": 1, "seen-c": 3, "seen-d": 4}
    store = FeedbackStore(tmp_path / "draft.json")
    store.save(draft)
    draft = FeedbackStore(tmp_path / "draft.json").load()

    draft.add_observations((frame("a", "again-a"), frame("b", "again-b"), frame("e")))
    assert numbers(draft) == {"again-a": 1, "again-b": 2, "seen-c": 3, "seen-d": 4, "seen-e": 5}
    assert reference_ids(draft.text) == {"again-a"}  # the text still shows the same frame
    draft.clear()
    draft.add_observations((frame("z"),))
    assert numbers(draft) == {"seen-z": 1}


def test_two_selections_of_one_code_file_are_two_objects():
    def code(identity, line):
        return Observation(identity, TargetRef("code", "codegen", '["h","d"]', "1:1", "menu"), "codegen:h",
                           "2026-12-24T10:00:00Z", "main.py", Rect(0, 0, 1, 1), json.dumps({"range": line}), level="code")

    draft = FeedbackDraft()
    draft.add_observations((code("one", 1), code("two", 2)))
    draft.add_observations((code("three", 1),))
    assert numbers(draft) == {"three": 1, "two": 2}


def test_a_draft_of_the_former_version_gets_numbers_in_order():
    seen = (frame("a"), button())
    draft = FeedbackDraft.from_dict({
        "schema": "feedback-draft.v2", "draft_id": "d", "revision": 4, "image_file_path": "",
        "text": "Почему " + link_text("Рамка", observation_url("seen-a")) + " здесь?",
        "context": ContextEnvelope(seen).to_dict(), "selected_ui_fields": {"button": ["size"]}, "inline_references": True})
    assert draft.observations == seen and numbers(draft) == {"seen-a": 1, "button": 2}
    assert [item.label for item in links(draft.text)] == ["1: Рамка"]
    assert FeedbackDraft.from_dict(draft.to_dict()).to_dict() == draft.to_dict()


def test_the_agent_is_told_what_the_owner_says_now(selector, owners):
    draft = FeedbackDraft(inline_references=True)
    draft.add_observations((frame("a"), button(), frame("b")))
    draft.set_text(f"Сдвинь {link(draft, 1)} под {link(draft, 2)}, как на [сайте](https://example.org)")
    saved = json.dumps(draft.to_dict(), ensure_ascii=False)
    message = agent_message(draft, owners)
    assert message.text == "Сдвинь [1: Рамка «Вход»] под [2: Кнопка (Сохранить)], как на [сайте](https://example.org)"
    first, second, third = message.objects
    assert (first["number"], first["label"], first["call"]["arguments"]) == (1, "Рамка «Вход»", {"id": "a"})
    assert first["address"].startswith("screph://object/selector/") and first["target"] == frame("a").target.to_dict()
    assert (second["kind"], second["facts"]) == ("ui", {"kind": "button", "size": {"width": 30, "height": 40}})
    assert third["label"] == "Рамка «Выход»"  # attached without a word about it in the text
    assert selector.calls == 1 and "Вход" not in saved
    assert json.dumps(draft.to_dict(), ensure_ascii=False) == saved

    selector.names["a"] = "Шапка"
    assert agent_message(draft, owners).text.startswith("Сдвинь [1: Рамка «Шапка»] под")
    assert agent_message(draft, ObjectOwners()).text.startswith("Сдвинь [1: Рамка] под")  # its window is closed


def test_a_message_about_a_deleted_object_waits(selector, owners):
    draft = FeedbackDraft(inline_references=True)
    draft.add_observations((frame("a"), frame("b")))
    draft.attach([("Набор: 2 рамки", (frame("a", "set-a"), frame("gone", "set-gone")))])
    del selector.names["b"]
    message = agent_message(draft, owners)
    assert [(item.number, item.missing, item.count) for item in message.gone] == [(2, 1, 1), (3, 1, 2)]
    assert not message.ready
    draft.remove("seen-b")
    draft.remove("set-a")
    assert agent_message(draft, owners).ready

    draft.set_text(link_text("2: Рамка", observation_url("seen-b")))
    message = agent_message(draft, owners)
    assert not message.ready and message.unattached == ("2: Рамка",)


def test_frames_selected_together_are_one_object(selector, owners):
    selector.names = {str(index): f"Поле {index}" for index in range(30)}
    draft = FeedbackDraft(inline_references=True)
    draft.add_observations((button(),))
    draft.attach([("Набор: 30 рамок", tuple(frame(str(index)) for index in range(30)))])
    assert numbers(draft) == {"button": 1, "seen-0": 2} and len(draft.observations) == 31
    draft.set_text("Выровняй " + link(draft, 2))
    message = agent_message(draft, owners)
    assert message.text == "Выровняй [2: Набор: 30 рамок]" and selector.calls == 1
    _button, row = message.objects
    assert {name: value for name, value in row.items() if name != "members"} == {
        "number": 2, "kind": "set", "label": "Набор: 30 рамок", "count": 30,
        "numbers": [str(index) for index in range(30)]}
    assert [item["label"] for item in row["members"][:2]] == ["Рамка «Поле 0»", "Рамка «Поле 1»"]

    again = tuple(frame(str(index), f"again-{index}") for index in reversed(range(30)))
    draft.attach([("Набор: 30 рамок", again)])
    assert numbers(draft) == {"button": 1, "again-29": 2} and reference_ids(draft.text) == {"again-29"}
    assert FeedbackDraft.from_dict(draft.to_dict()).to_dict() == draft.to_dict()


def test_a_set_goes_on_without_its_deleted_frames(selector, owners):
    draft = FeedbackDraft(inline_references=True)
    draft.add_observations((button(),))
    draft.attach([("Набор: 3 рамки", (frame("gone"), frame("a"), frame("b")))])
    own_words = link_text("поля", observation_url("seen-gone"))
    draft.set_text(f"Выровняй {link(draft, 2)}, {own_words}")
    draft.drop({"seen-gone"}, set_name)
    message = agent_message(draft, owners)
    assert message.ready and [item["label"] for item in message.objects[1]["members"]] == ["Рамка «Вход»", "Рамка «Выход»"]
    assert [(item.label, item.url) for item in links(draft.text)] == [
        ("2: Набор: 2 рамки", observation_url("seen-a")), ("поля", observation_url("seen-a"))]
    assert FeedbackDraft.from_dict(draft.to_dict()).to_dict() == draft.to_dict()

    draft.drop({"seen-a"}, set_name)
    assert numbers(draft) == {"button": 1, "seen-b": 2} and draft.objects[1].label == "2: Рамка"
    before = draft.to_dict()
    draft.drop({"seen-gone"}, set_name)
    assert draft.to_dict() == before
    draft.add_observations((frame("b", "again-b"),))
    assert numbers(draft) == {"button": 1, "again-b": 2}  # it is the same thing now
    draft.drop({"button", "again-b"}, set_name)
    assert not draft.objects and draft.text == "Выровняй , "


@pytest.mark.parametrize("removed", (False, True))
def test_what_is_left_of_a_set_may_be_attached_already(removed):
    draft = FeedbackDraft(inline_references=True)
    draft.attach([("Набор: 3 рамки", (frame("gone"), frame("a"), frame("b")))])
    draft.attach([("Набор: 2 рамки", (frame("a", "again-a"), frame("b", "again-b")))])
    draft.set_text(link(draft, 1) + link(draft, 2))
    if removed:
        draft.remove("again-a")
    draft.drop({"seen-gone"}, set_name)
    number = 1 if removed else 2
    assert numbers(draft) == {"seen-a" if removed else "again-a": number}
    assert {item.label for item in links(draft.text)} == {f"{number}: Набор: 2 рамки"}
    assert FeedbackDraft.from_dict(draft.to_dict()).to_dict() == draft.to_dict()
    draft.add_observations((frame("z"),))
    assert numbers(draft)["seen-z"] == 3


def test_controls_with_the_same_path_do_not_replace_each_other(tmp_path):
    """A path in the window may lead to several controls; only a registered name is one of them."""
    def control(identity):
        return Observation(identity, TargetRef("ui", "settings:1", "object:rows/QPushButton[1]"), "settings:1",
                           "2026-12-24T10:00:00Z", "Кнопка", Rect(1, 2, 30, 40), '{"enabled":true,"kind":"button"}')

    draft = FeedbackDraft(inline_references=True)
    draft.add_observations((control("first"),))
    draft.set_text(link(draft, 1))
    draft.add_observations((control("second"),))
    assert numbers(draft) == {"first": 1, "second": 2} and reference_ids(draft.text) == {"first"}

    draft.replace_observation(draft.observations[0], control("first-now"), expected_draft_id=draft.draft_id,
                              expected_revision=draft.revision)
    assert numbers(draft) == {"first-now": 1, "second": 2} and reference_ids(draft.text) == {"first-now"}
    store = FeedbackStore(tmp_path / "draft.json")
    store.save(draft)
    assert store.load().to_dict() == draft.to_dict()


def test_support_takes_the_frames_of_a_set_apart_and_has_its_own_limits():
    draft = FeedbackDraft(inline_references=True)
    draft.attach([("Набор: 2 рамки", (frame("a"), frame("b")))])
    draft.set_text("Не выделяются " + link(draft, 1))
    assert [item.id for item in draft.delivery_context.observations] == ["seen-a", "seen-b"]
    assert draft.delivery_text == "Не выделяются " + " ".join(
        link_text("Рамка", observation_url(identity)) for identity in ("seen-a", "seen-b"))

    draft.attach([("Набор: 20 рамок", tuple(frame(str(index)) for index in range(20)))])
    assert len(draft.delivery_context.observations) == 2  # support gets only what the text refers to
    with pytest.raises(ValueError):
        draft.task_context
    draft.set_text(link(draft, 1) + link(draft, 2))
    with pytest.raises(ValueError):
        draft.delivery_context
    draft.remove("seen-0")
    draft.add_observations((button(),))
    assert [item.id for item in draft.task_context.observations] == ["seen-a", "seen-b", "button"]
    assert len(draft.delivery_context.observations) == 2


def test_the_choice_of_pictures_belongs_to_the_message(tmp_path):
    draft = FeedbackDraft(observations=(frame("a"),))
    removed = {("frame", '{"frame_ref": "f1"}'), ("object", 1)}
    draft.choose_pictures(True, removed)
    draft.remove("seen-a")
    store = FeedbackStore(tmp_path / "draft.json")
    store.save(draft)
    draft = store.load()
    assert draft.with_pictures and draft.removed_pictures == removed
    draft.choose_pictures(False)
    assert not draft.with_pictures and not draft.removed_pictures
    with pytest.raises(ValueError):
        FeedbackDraft.from_dict({**draft.to_dict(), "removed_pictures": [["frame"]]})
    draft.clear()
    assert draft.with_pictures and draft.is_empty


def test_a_draft_holds_two_hundred_objects(tmp_path):
    draft = FeedbackDraft(inline_references=True)
    draft.add_observations(tuple(frame(str(index)) for index in range(MAX_OBJECTS)))
    draft.set_text("а" * 60_000)
    store = FeedbackStore(tmp_path / "draft.json")
    store.save(draft)
    assert store.load().to_dict() == draft.to_dict()
    before = draft.to_dict()
    with pytest.raises(ValueError):
        draft.add_observations((frame("one more"),))
    heavy = FeedbackDraft()
    with pytest.raises(ValueError):
        heavy.add_observations(tuple(
            Observation(str(index), TargetRef("code", "codegen", str(index)), "code", "now", "код", Rect(0, 0, 1, 1),
                        json.dumps({"excerpt": "x" * 30_000}), level="code") for index in range(40)))
    assert draft.to_dict() == before and not heavy.objects
