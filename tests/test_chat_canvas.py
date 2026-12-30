"""Small Canvases in a transcript: only those on the screen live, and the text never moves because of them."""

from dataclasses import replace
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractSlider, QApplication

import ai_agent.ui.chat_canvas as chat_canvas
from ai_agent.ui.changed_objects import CHANGED
from ai_agent.ui.chat_canvas import ChatCanvases
from screen_selector.selector.integrations.context_feedback.snapshot import object_ref
from screen_selector.selector.application.canvas_object_inventory import object_key
from ui_common.agent_chat.places import LIVE_LIMIT
from ui_common.agent_chat.rendering import TranscriptMessage
from ui_common.agent_chat.transcript_view import ChatTranscriptView
from tests.embedded_canvas_support import SelectorWindow


@pytest.fixture
def window(qtbot, monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    window = SelectorWindow(tmp_path)
    qtbot.addWidget(window)
    window.show()
    window.canvas_controller.data_manager.current_project_id = "project-1"
    monkeypatch.setattr(chat_canvas, "_selectors", lambda: [window])
    yield window
    window.finish()


def _chat(qtbot, window, count, *, width=700, frames=4):
    rows = {}
    messages = []
    for number in range(count):
        element = window.add_region(number % frames, (40 + number, 60, 90, 50), f"Item {number}")
        target = object_ref(window.canvas_controller, "element", object_key("element", element))
        rows[f"m{number}"] = [{"number": 1, "label": element.name, "target": target.to_dict()}]
        messages.append(TranscriptMessage(f"m{number}", "assistant", "Agent", f"Answer {number}",
                                          objects=((f"1: Item {number}", "object:1"),)))
    view = ChatTranscriptView()
    qtbot.addWidget(view)
    view.canvases = ChatCanvases(view)
    view.rows = rows
    view.resize(width, 600)
    view.show()
    view.set_messages(view.canvases.with_places(messages, rows.__getitem__, {}))
    return view, messages


def _settled(view):
    return bool(view.places.live) and all(widget.ready for widget in view.places.live.values()) and not (
        view.places._opening.isActive())


def test_only_places_on_the_screen_are_live_and_the_text_does_not_move(qtbot, window):
    window.show_frame(0)
    view, _messages = _chat(qtbot, window, 12)
    qtbot.wait(1)
    height = view.document().size().height()
    qtbot.waitUntil(lambda: _settled(view), timeout=8000)
    assert view.document().size().height() == height
    assert "m11" in view.places.live and "m0" not in view.places.live
    for part in (.7, .4, .2, 0):
        view.verticalScrollBar().setValue(int(part * view.verticalScrollBar().maximum()))
        qtbot.waitUntil(lambda: _settled(view), timeout=8000)
        assert len(view.places.live) <= LIVE_LIMIT
        assert len(window.findChildren(chat_canvas.embedded_canvases(window).__class__)) == 1
        assert len(chat_canvas.embedded_canvases(window).views) == len(view.places.live)
    assert "m0" in view.places.live and "m11" not in view.places.live
    assert view.document().size().height() == height
    view.hide()
    assert not view.places.live


def test_a_view_survives_new_text_and_returns_as_it_was_left(qtbot, window):
    window.show_frame(0)
    view, messages = _chat(qtbot, window, 8)
    qtbot.waitUntil(lambda: _settled(view), timeout=8000)
    last = view.places.live["m7"]
    messages.append(TranscriptMessage("tail", "assistant", "Agent", "Something else"))
    view.set_messages(view.canvases.with_places(messages, lambda key: view.rows.get(key, ()), {}))
    view.set_streaming_text("typing")
    qtbot.wait(80)
    assert view.places.live["m7"] is last and last.isVisible()
    last.canvas.set_mode("navigate")
    last._touched()
    last.view.set_scale_factor(2.5)
    view.verticalScrollBar().triggerAction(QAbstractSlider.SliderAction.SliderToMinimum)  # as the person does
    qtbot.waitUntil(lambda: "m7" not in view.places.live and _settled(view), timeout=8000)
    view.verticalScrollBar().triggerAction(QAbstractSlider.SliderAction.SliderToMaximum)
    qtbot.waitUntil(lambda: "m7" in view.places.live and _settled(view), timeout=8000)
    back = view.places.live["m7"]
    assert back is not last and back.view.scale_factor == 2.5 and back.canvas.mode.name == "NAVIGATE"


def test_a_drag_in_a_view_does_not_select_or_scroll_the_text(qtbot, window):
    window.show_frame(0)
    view, _messages = _chat(qtbot, window, 6)
    qtbot.waitUntil(lambda: _settled(view), timeout=8000)
    small = view.places.live["m5"]
    small.canvas.set_mode("navigate")
    value = view.verticalScrollBar().value()
    QTest.mousePress(small.view, Qt.MouseButton.LeftButton, pos=QPoint(150, 100))
    for step in range(8):
        QTest.mouseMove(small.view, QPoint(150 + 4 * step, 100 - 60 * step))
    QTest.mouseRelease(small.view, Qt.MouseButton.LeftButton, pos=QPoint(180, -320))
    assert view.verticalScrollBar().value() == value and not view.textCursor().hasSelection()


def test_another_width_moves_the_icons_and_keeps_the_views(qtbot, window):
    window.show_frame(0)
    view, _messages = _chat(qtbot, window, 1)
    qtbot.waitUntil(lambda: _settled(view), timeout=8000)
    small = view.places.live["m0"]
    assert small.strip.x() > small.area.geometry().right()
    view.resize(360, 600)
    qtbot.waitUntil(lambda: small.strip.y() > small.area.geometry().bottom(), timeout=2000)
    assert view.places.live["m0"] is small
    assert small.geometry().right() <= view.viewport().width()


def test_objects_of_another_project_and_a_closed_window_have_no_place(qtbot, window):
    window.show_frame(0)
    view, messages = _chat(qtbot, window, 2)
    qtbot.waitUntil(lambda: _settled(view), timeout=8000)
    window.canvas_controller.data_manager.current_project_id = "project-2"
    window.canvas_controller.project_data_loaded.emit()
    qtbot.wait(50)
    assert not view.places.live and all(message.place is None for message in view._messages)
    window.canvas_controller.data_manager.current_project_id = "project-1"
    window.canvas_controller.project_data_loaded.emit()
    qtbot.waitUntil(lambda: _settled(view), timeout=8000)
    window._selector_close_accepted = True
    chat_canvas._selectors = lambda: []
    window.hide()
    QApplication.processEvents()
    assert not view.places.live


def test_a_message_shows_what_it_has_changed_and_not_what_others_have(qtbot, window):
    old, made, other = (window.add_region(1, (60 + 150 * place, 60, 90, 50), name)
                        for place, name in enumerate(("Old", "Made", "Other")))
    elsewhere = window.add_region(2, (60, 60, 90, 50), "Elsewhere")
    window.agent_region_review = SimpleNamespace(fresh=frozenset({("element", made.id), ("element", other.id)}))
    row = lambda element: {"label": element.name, "target": object_ref(  # noqa: E731
        window.canvas_controller, "element", object_key("element", element)).to_dict()}
    rows = [{"number": 1, **row(old)}, {"number": 2, **row(elsewhere)}, {"number": CHANGED, "members": [row(made)]}]
    view = ChatTranscriptView()
    qtbot.addWidget(view)
    answer = TranscriptMessage("a1", "assistant", "Agent", "Done", actions=(("Review", "review"),), objects=(
        ("1: Old", "object:1"), ("2: Elsewhere", "object:2"), ("Changed: 1", f"object:{CHANGED}")))
    asks = replace(answer, id="a2", objects=answer.objects[:1])
    plain = replace(answer, id="a3", objects=())
    changed, named, nothing = ChatCanvases(view).with_places([answer, asks, plain], lambda _key: rows, {})
    assert [place.objects for place in changed.place] == [(("element", made.id),), (("element", elsewhere.id),)]
    assert [place.objects for place in named.place] == [(("element", old.id),)]
    assert nothing.place is None  # what waits for a review is not the work of every message


def test_what_an_agent_offers_stands_under_its_message_until_the_decision(qtbot, window):
    view, _messages = _chat(qtbot, window, 1)
    asks = TranscriptMessage("offer", "assistant", "Agent", "Found: 1")
    place = replace(window.place(2), after=(((20, 20), (90, 20), (90, 70), (20, 70)),))
    view.set_messages(view.canvases.with_places([asks], lambda _key: (), {"offer": (window, place)}))
    qtbot.waitUntil(lambda: _settled(view), timeout=5_000)
    assert view.places.live["offer"].place == place
    (decided,) = view.canvases.with_places([asks], lambda _key: (), {})
    assert decided.place is None
