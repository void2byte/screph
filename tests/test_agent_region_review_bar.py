"""The person goes over the frames of an agent in the real window of the Selector."""

import pytest
from PySide6.QtCore import Qt

from screen_selector.selector.application.agent_region_review import awaits_review
from screen_selector.selector.ui.authoring.frames.geometry import nudge
from tests.test_image_edit_agent import _window
from tests.test_markup_crop_view import _element, _frame, _go
from ui_common.agents_button import agents_port


@pytest.fixture
def window(qtbot, monkeypatch, tmp_path):
    item = _window(qtbot, monkeypatch, tmp_path)
    yield item
    item._closing_for_update = True
    item.close()


def made_by_agent(window, box, name):
    item = _element(window, box, name)
    item.properties["agent_region"] = {"review_state": "candidate"}
    window.canvas_controller.elements_changed_signal.emit()
    return item


def test_the_person_goes_over_the_frames_of_an_agent(window, qtbot, monkeypatch):
    monkeypatch.setattr("ai_agent.ui.agent_roster.agents_places", lambda: [("selector", window)])
    review, canvas, bar = window.agent_region_review, window.canvas_controller, window.agent_region_review.bar
    messages = []
    window.agent_chat_tab.message = messages.append
    first, second = _frame(window, qtbot, "#aa0000"), _frame(window, qtbot, "#00aa00")
    _go(window, qtbot, second)
    late = made_by_agent(window, (20, 20, 90, 90), "late")
    _go(window, qtbot, first)
    one, two, three = (made_by_agent(window, (left, 20, left + 70, 90), name)
                       for left, name in ((10, "one"), (100, "two"), (190, "three")))
    qtbot.waitUntil(lambda: len(review.fresh) == 4)
    assert not bar.isVisible() and not review.active
    qtbot.waitUntil(lambda: agents_port().summary.caption == "Проверить: 4")

    def shown(item):
        qtbot.waitUntil(lambda: canvas.selection_subject.id == item.id and bar.isVisible(), timeout=20_000)
        assert item.name in bar.about._full

    agents_port().opener(window)  # a click on the button «Агенты»
    shown(one)
    qtbot.waitUntil(lambda: agents_port().summary.caption == "Агенты")
    assert not review.fresh and "4" in bar.about._full and bar.image_button.isVisible()
    qtbot.keyClick(canvas.view, Qt.Key.Key_Return)
    shown(two)
    assert not awaits_review(one)
    qtbot.keyClick(canvas.view, Qt.Key.Key_N)
    assert messages == [[{"object_kind": "element", "id": two.id}]] and awaits_review(two)
    left = two.x1
    nudge(canvas, (canvas.selection_subject,), -1, 0)  # a correction by hand is a review too
    assert two.x1 == left - 1 and not awaits_review(two)
    qtbot.waitUntil(lambda: "проверено" in bar.about._full)
    assert canvas.selection_subject.id == two.id
    qtbot.keyClick(canvas.view, Qt.Key.Key_PageDown)
    shown(three)
    qtbot.keyClick(canvas.view, Qt.Key.Key_PageDown)  # it stays for later
    shown(late)
    assert window.screen_capture_widget.controller.model.frame_manager.get_current_frame_number() \
        == second["frame_index"]
    qtbot.keyClick(canvas.view, Qt.Key.Key_Return)
    shown(three)
    bar.right_button.click()
    assert not bar.isVisible() and not review.waiting

    assert window.project_undo_service.undo().ok  # the last answer can be taken back
    qtbot.waitUntil(lambda: review.waiting == {("element", three.id)})
    review.start()
    shown(three)
    qtbot.keyClick(canvas.view, Qt.Key.Key_Escape)
    assert not bar.isVisible() and awaits_review(three)


def test_a_whole_picture_is_accepted_in_one_step(window, qtbot):
    review, bar = window.agent_region_review, window.agent_region_review.bar
    _go(window, qtbot, _frame(window, qtbot, "#aa0000"))
    items = [made_by_agent(window, (left, 20, left + 70, 90), str(left)) for left in (10, 100, 190)]
    review.start()
    qtbot.waitUntil(bar.image_button.isVisible, timeout=20_000)
    steps = window.project_undo_service.stack.count()
    bar.image_button.click()
    assert not any(map(awaits_review, items)) and not bar.isVisible()
    assert window.project_undo_service.stack.count() == steps + 1
