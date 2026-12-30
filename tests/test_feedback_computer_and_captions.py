"""Facts about the computer and captions: bounded on both sides, reduced for an older server."""

import copy
from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from feedback.draft import FeedbackDraft
from feedback.server_support import additional_schemas
from feedback.store import FeedbackStore
from feedback.submission import Submission, validate_wire
from ui_common.context_picker.contracts import canonical_bytes
from ui_common.context_picker.runtime_identity import RuntimeIdentity, ScreenInfo
from test_feedback_ui_selection import SUPPORT, backend, resign, ui

BASE = "https://example.invalid"
NEW = {**SUPPORT, "supported_policy_revisions": ["ui-metadata.v2", "metadata.v6"],
       "additional_schemas": ["feedback-runtime.v2", "ui-feedback.v3", "something-later.v1"]}
RUNTIME = RuntimeIdentity(
    "0.3.51", "source", "source", "3.12.10", "6.6.3", "6.6.3.1", "not_applicable", schema="feedback-runtime.v2",
    os_name="Windows 11 Version 25H2", os_version="10.0.26200", architecture="x86_64",
    screens=(ScreenInfo(2560, 1440, 1.25, True), ScreenInfo(1920, 1080, 1, False)),
    gpu_name="NVIDIA GeForce RTX 4070", ui_language="ru_RU", theme="dark", revision="a" * 40)


def captioned(identifier="first", caption="Сохранить", kind="button"):
    return replace(ui(identifier), properties_json=canonical_bytes(
        {"kind": kind, "enabled": True, "caption": caption}).decode())


def freeze(draft, support=NEW):
    return Submission.freeze(draft, support, BASE).wire


def server(monkeypatch):
    return backend(monkeypatch, "context_contract.py")["validate_submission"]


def assert_server_delivery(monkeypatch, draft, wire):
    validate_wire(wire, NEW)
    contract = backend(monkeypatch, "context_contract.py")
    validate = contract["validate_submission"]
    announced = contract.get("ADDITIONAL_SCHEMAS", ())
    if not {"feedback-runtime.v2", "ui-feedback.v3"}.issubset(announced):
        # The checked-out server must reject the richer message. Negotiate
        # from the original draft before freezing a message for that server.
        with pytest.raises(ValueError):
            validate(wire)
        wire = freeze(draft, {**SUPPORT, "additional_schemas": list(announced)})
    assert validate(wire).payload["context"] == wire["context"]


def test_new_facts_reach_a_server_that_announced_them(monkeypatch):
    draft = FeedbackDraft("Look", observations=(captioned(),), runtime=RUNTIME)
    assert FeedbackDraft.from_dict(draft.to_dict()).context == draft.context
    wire = freeze(draft)
    assert wire["context"]["runtime"]["screens"][0] == {"width": 2560, "height": 1440, "scale": 1.25, "primary": True}
    assert json.loads(wire["context"]["observations"][0]["properties_json"]) == {
        "schema": "ui-feedback.v3", "kind": "button", "caption": "Сохранить"}
    assert_server_delivery(monkeypatch, draft, wire)


def test_an_older_server_gets_the_first_formats_from_the_start(monkeypatch):
    draft = FeedbackDraft("Look", observations=(captioned(),), runtime=RUNTIME)
    old = freeze(draft, SUPPORT)
    before = FeedbackDraft("Look", observations=(ui("first", checked=None),), runtime=RUNTIME.basic())
    assert canonical_bytes(old["context"]) == canonical_bytes(before.delivery_context.to_dict())
    assert "os_name" not in old["context"]["runtime"]
    server(monkeypatch)(old)
    # The frozen message of a new server is refused by an older one instead of being changed.
    with pytest.raises(ValueError):
        validate_wire(freeze(draft), SUPPORT)
    # Each fact is announced separately.
    half = freeze(draft, {**SUPPORT, "additional_schemas": ["ui-feedback.v3"]})
    assert half["context"]["runtime"]["schema"] == "feedback-runtime.v1"
    assert "caption" in half["context"]["observations"][0]["properties_json"]


def test_unticked_caption_never_leaves_and_keeps_the_second_format():
    draft = FeedbackDraft("Look", observations=(captioned(),))
    assert draft.selected_fields("first") == ("caption", "size")
    draft.set_selected_fields("first", ("size",))
    assert "Сохранить" not in json.dumps(freeze(draft), ensure_ascii=False)
    assert '"schema":"ui-feedback.v2"' in freeze(draft)["context"]["observations"][0]["properties_json"]


@pytest.mark.parametrize("kind,caption", [
    ("field", "Сохранить"), ("combo", "Сохранить"), ("widget", "Сохранить"), ("menu", "Файл"), ("tabs", "Файл"),
    ("button", ""), ("button", " x"), ("button", "x" * 129), ("button", "two\nlines"), ("button", 5),
])
def test_caption_of_another_kind_or_shape_is_refused_everywhere(monkeypatch, kind, caption):
    with pytest.raises(ValueError):
        FeedbackDraft(observations=(captioned(caption=caption, kind=kind),))
    wire = freeze(FeedbackDraft(observations=(captioned(),)))
    wire["context"]["observations"][0]["properties_json"] = canonical_bytes(
        {"schema": "ui-feedback.v3", "kind": kind, "caption": caption}).decode()
    resign(wire)
    for validate in (validate_wire, server(monkeypatch)):
        with pytest.raises(ValueError):
            validate(wire)


def test_second_ui_format_still_refuses_a_caption(monkeypatch):
    wire = freeze(FeedbackDraft(observations=(captioned(),)))
    wire["context"]["observations"][0]["properties_json"] = canonical_bytes(
        {"schema": "ui-feedback.v2", "kind": "button", "caption": "Сохранить"}).decode()
    resign(wire)
    for validate in (validate_wire, server(monkeypatch)):
        with pytest.raises(ValueError):
            validate(wire)


@pytest.mark.parametrize("change", [
    {"os_name": "C:/Users/name"}, {"os_name": "x" * 65}, {"os_version": "10.0-name"}, {"architecture": "mips"},
    {"screens": []}, {"screens": [{"width": 1, "height": 1, "scale": 1, "primary": True}] * 2},
    {"screens": [{"width": 1, "height": 1, "scale": 10 ** 400, "primary": True}]},
    {"screens": [{"width": True, "height": 1, "scale": 1, "primary": True}]},
    {"screens": [{"width": 1, "height": 1, "scale": 1, "primary": True, "name": "DISPLAY1"}]},
    {"screens": [{"width": 1, "height": 1, "scale": 1, "primary": False}] * 9},
    {"gpu_name": "two\nlines"}, {"gpu_name": "x" * 129}, {"ui_language": "ru-RU-name"}, {"theme": "blue"},
    {"revision": "main"}, {"revision": "a" * 41}, {"computer_name": "PC"}, {"schema": "feedback-runtime.v1"},
])
def test_unbounded_computer_facts_are_refused_on_both_sides(monkeypatch, change):
    wire = freeze(FeedbackDraft(observations=(captioned(),), runtime=RUNTIME))
    wire["context"]["runtime"].update(copy.deepcopy(change))
    resign(wire)
    for validate in (validate_wire, server(monkeypatch)):
        with pytest.raises(ValueError):
            validate(wire)


def test_unknown_facts_are_null_and_a_packaged_copy_has_no_revision(monkeypatch):
    empty = replace(RUNTIME, os_name=None, os_version=None, architecture=None, screens=None, gpu_name=None,
                    ui_language=None, theme=None, revision=None)
    draft = FeedbackDraft(observations=(captioned(),), runtime=empty)
    wire = freeze(draft)
    assert wire["context"]["runtime"]["screens"] is None
    assert_server_delivery(monkeypatch, draft, wire)
    with pytest.raises(ValueError):
        replace(RUNTIME, distribution_profile="full", execution="packaged")


def test_the_list_of_additions_is_bounded():
    assert additional_schemas({}) == additional_schemas(None) == frozenset()
    for value in ("ui-feedback.v3", [1], [""], ["x"] * 33):
        with pytest.raises(ValueError):
            additional_schemas({"additional_schemas": value})


def test_collected_facts_describe_what_the_person_sees(qapp, monkeypatch):
    import sys
    import utils.app_version
    from PySide6.QtGui import QColor, QPalette
    from feedback import runtime_identity as collector

    monkeypatch.setattr(collector, "is_packaged_runtime", lambda **_: False)
    monkeypatch.setattr(utils.app_version, "get_app_version", lambda: "0.3.51")
    monkeypatch.setitem(sys.modules, "i18n.translation_manager", SimpleNamespace(
        get_translation_manager=lambda: SimpleNamespace(current_language="zh_CN")))
    previous = qapp.palette()
    dark = QPalette(previous)
    dark.setColor(QPalette.ColorRole.Window, QColor("#202020"))
    dark.setColor(QPalette.ColorRole.WindowText, QColor("#f0f0f0"))
    try:
        qapp.setPalette(dark)
        value = collector.collect_runtime_identity()
    finally:
        qapp.setPalette(previous)
    assert (value.schema, value.theme, value.ui_language) == ("feedback-runtime.v2", "dark", "zh_CN")
    assert value.screens and value.os_name and value.architecture
    assert RuntimeIdentity.from_dict(value.to_dict()) == value


def test_only_words_of_the_program_become_captions(qtbot):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QAction
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QCheckBox, QLineEdit, QMenu, QPushButton, QTabWidget, QVBoxLayout, QWidget
    from ui_common.context_picker.captions import program_caption
    from ui_common.context_picker.picker import ContextPicker
    from ui_common.context_picker.candidates import Candidate
    from ui_common.context_picker.ui_actions import ui_snapshot
    from weakref import ref
    from PySide6.QtCore import QRect

    assert program_caption("&Сохранить\tCtrl+S") == "Сохранить"
    for text in ("", "Счёт клиента 42", "client-report.json", "Сохранить (3)", "x" * 200):
        assert program_caption(text) is None

    window = QWidget()
    layout = QVBoxLayout(window)
    own, named, choice = QPushButton("Сохранить"), QPushButton("Счёт клиента 42"), QCheckBox("Сохранить")
    field = QLineEdit("Сохранить")
    tabs = QTabWidget()
    tabs.addTab(QWidget(), "Проект")
    tabs.addTab(QWidget(), "client-report")
    for widget in (own, named, choice, field, tabs):
        layout.addWidget(widget)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    picker = ContextPicker(window)
    picker.register_surface(window, "main")
    assert picker.start()
    for widget in (own, named, choice, field):
        QTest.mouseClick(widget, Qt.MouseButton.LeftButton)
    for index in range(2):
        QTest.mouseClick(tabs.tabBar(), Qt.MouseButton.LeftButton, pos=tabs.tabBar().tabRect(index).center())
    captions = [json.loads(item.properties_json).get("caption") for item in picker.observations]
    picker.cancel()
    assert captions == ["Сохранить", None, "Сохранить", None, "Проект", None]

    menu = QMenu(window)
    for text, expected in (("&Сохранить\tCtrl+S", "Сохранить"), ("client-report.json", None)):
        action = QAction(text, menu)
        candidate = Candidate("a", "main", "a", "Menu item", QRect(0, 0, 9, 9), True, None, "menu_action",
                              ref(menu), ref(action))
        assert json.loads(ui_snapshot(candidate).properties_json).get("caption") == expected


def test_facts_belong_to_a_message_only_together_with_an_object(tmp_path):
    """They are collected at every start, and an older program cannot read them in a saved draft."""
    draft = FeedbackDraft("Only text", runtime=RUNTIME)
    revision = draft.revision
    draft.set_runtime(replace(RUNTIME, theme="light"))
    assert draft.revision == revision
    store = FeedbackStore(tmp_path / "draft.json")
    store.save(draft)
    assert store.load().context.to_dict() == {"schema": "feedback-context.v1", "observations": []}
    draft.add_observations((captioned(),))
    revision = draft.revision
    draft.set_runtime(RUNTIME)
    assert draft.revision == revision + 1
    store.save(draft)
    assert store.load().context == draft.context
