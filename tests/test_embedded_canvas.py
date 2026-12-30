"""A small Canvas edits the same project as the main one and leaves its frame, selection and camera alone."""

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QToolButton, QWidget

from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.ui.authoring.frames.clipboard import capture_frames, paste_frames
from screen_selector.selector.ui.canvas.interaction.quick_commands import MENU_COMMANDS
from screen_selector.selector.ui.canvas.embedded.place import look_at
from screen_selector.selector.ui.canvas.embedded.widget import EmbeddedCanvas, size_for, strip_at_side
from tests.embedded_canvas_support import SelectorWindow


@pytest.fixture
def window(qtbot, monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    window = SelectorWindow(tmp_path)
    qtbot.addWidget(window)
    window.show()
    yield window
    window.finish()


def _open(qtbot, window, *places, width=500):
    chat = window.chat = QWidget()
    qtbot.addWidget(chat)
    chat.resize(700, 500)
    chat.show()
    small = EmbeddedCanvas(window, places, chat)
    small.resize(size_for(width, small.strip_thickness(small)))
    small.show()
    qtbot.waitUntil(lambda: small.ready, timeout=5000)
    return small


def _at(small, x, y):
    scale = small.view.scale_factor
    return QPoint(round(x * scale), round(y * scale))


def _drag(small, start, end):
    view = small.view
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=_at(small, *start))
    for step in range(1, 6):
        QTest.mouseMove(view, _at(small, *(a + (b - a) * step / 5 for a, b in zip(start, end))))
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=_at(small, *end))


def test_an_edit_in_a_small_canvas_is_an_edit_of_the_project(qtbot, window):
    here, there = window.add_region(0, (50, 50, 60, 40)), window.add_region(2, (200, 120, 90, 60))
    window.show_frame(0)
    main = window.canvas_controller
    main.set_selection_subject(SelectionSubject.element(here.id))
    window.canvas_view.set_scale_factor(1.5)
    window.scroll_area.horizontalScrollBar().setValue(40)
    before = (main.image_source, main.selection_subject, main.mode, window.canvas_view.scale_factor,
              window.scroll_area.horizontalScrollBar().value())
    small = _open(qtbot, window, window.place(2, there))
    assert small.canvas.image_source.frame_ref == window.address(2)
    assert set(small.canvas.visible_elements_map()) == {there.id}

    _drag(small, (245, 150), (265, 160))
    assert (round(there.x1), round(there.y1)) == (220, 130)
    assert small.canvas.selection_subject == SelectionSubject.element(there.id)
    assert window.project_undo_service.can_undo and window.saved
    qtbot.wait(60)
    assert before == (main.image_source, main.selection_subject, main.mode, window.canvas_view.scale_factor,
                      window.scroll_area.horizontalScrollBar().value())

    small.view.setFocus()
    QTest.keyClick(small.view, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert (round(there.x1), round(there.y1)) == (200, 120)
    assert before[1] == main.selection_subject
    small.close_view()


def test_only_what_the_place_names_is_shown_until_the_switch_shows_the_whole_frame(qtbot, window):
    ours, other = window.add_region(1, (50, 50, 60, 40)), window.add_region(1, (130, 60, 60, 40))
    window.show_frame(1)
    small = _open(qtbot, window, window.place(1, ours))
    assert set(small.canvas.visible_elements_map()) == {ours.id}
    assert set(window.canvas_controller.visible_elements_map()) == {ours.id, other.id}
    small.canvas.set_mode("select")
    QTest.mouseClick(small.view, Qt.MouseButton.LeftButton, pos=_at(small, 160, 80))
    assert not small.canvas.selection_subject.id  # what is not seen is not picked
    close = small.view.scale_factor

    switch = small.buttons["show_all"]
    switch.click()
    assert switch.isChecked() and small.view.scale_factor < close  # the whole frame
    assert set(small.canvas.visible_elements_map()) == {ours.id, other.id}
    QTest.mouseClick(small.view, Qt.MouseButton.LeftButton, pos=_at(small, 160, 80))
    assert small.canvas.selection_subject == SelectionSubject.element(other.id)
    kept = small.state()
    switch.click()
    assert not switch.isChecked() and small.view.scale_factor == close
    assert set(small.canvas.visible_elements_map()) == {ours.id} and not small.canvas.selection_subject.id
    small.close_view()

    back = EmbeddedCanvas(window, (window.place(1, ours),), window.chat, state=kept)
    assert back.buttons["show_all"].isChecked() and len(back.canvas.visible_elements_map()) == 2
    back.close_view()


def test_what_the_person_makes_here_stays_in_sight(qtbot, window):
    ours, other = window.add_region(1, (50, 50, 60, 40)), window.add_region(1, (300, 200, 60, 40))
    window.show_frame(0)
    small = _open(qtbot, window, window.place(1, ours))
    small.buttons["create"].click()
    _drag(small, (130, 60), (170, 90))
    drawn = small.canvas.selection_subject
    copies = paste_frames(small.canvas, capture_frames(small.canvas, (SelectionSubject.element(ours.id),)))
    qtbot.wait(60)
    shown = {ours.id, drawn.id, *(copy.id for copy in copies)}
    assert len(shown) == 3 and set(small.canvas.visible_elements_map()) == shown
    late = window.add_region(1, (200, 200, 60, 40))  # by another view of the project
    window.canvas_controller.elements_changed_signal.emit()
    qtbot.wait(60)
    assert set(small.canvas.visible_elements_map()) == shown and late.id not in shown
    window.undo_router.move_previous(key=window.project_undo_service.adapter.key)
    window.undo_router.move_next(key=window.project_undo_service.adapter.key)
    qtbot.wait(60)
    assert set(small.canvas.visible_elements_map()) == shown
    small.close_view()


def test_dragging_one_of_the_named_objects_leaves_the_others(qtbot, window):
    left, right = window.add_region(1, (50, 50, 90, 60)), window.add_region(1, (300, 200, 90, 60))
    window.show_frame(0)
    small = _open(qtbot, window, window.place(1, left, right))
    assert not small.canvas.selection_subject.id and not small.canvas.selection_set
    _drag(small, (345, 230), (365, 240))
    assert (round(right.x1), round(right.y1)) == (320, 210) and (left.x1, left.y1) == (50, 50)
    small.close_view()


def test_an_object_made_in_a_small_canvas_stays_after_it_and_is_undone(qtbot, window):
    window.show_frame(0)
    small = _open(qtbot, window, window.place(3, boxes=((100, 100, 120, 80),)))
    small.buttons["create"].click()
    assert small.buttons["create"].isChecked() and not small.buttons["create_feature_region"].isChecked()
    small.buttons["create_feature_region"].click()
    assert small.buttons["create_feature_region"].isChecked() and not small.buttons["create"].isChecked()
    assert window.canvas_controller._universal_creation_spec.intent.value == "element"
    small.buttons["create"].click()
    _drag(small, (105, 105), (165, 145))
    assert len(window.selection_manager.elements) == 1
    made = next(iter(window.selection_manager.elements.values()))
    assert made.properties["geometry_source_frame_ref"] == window.address(3)
    assert not window.canvas_controller.selection_subject.id
    assert made.id not in window.canvas_controller.visible_elements_map()
    small.close_view()
    qtbot.wait(20)
    window.undo_router.move_previous(key=window.project_undo_service.adapter.key)
    assert not window.selection_manager.elements
    window.undo_router.move_next(key=window.project_undo_service.adapter.key)
    assert len(window.selection_manager.elements) == 1


def test_delete_takes_what_is_chosen_here_and_not_on_the_main_canvas(qtbot, window):
    here, there = window.add_region(0, (50, 50, 60, 40)), window.add_region(2, (200, 120, 90, 60))
    window.show_frame(0)
    window.canvas_controller.set_selection_subject(SelectionSubject.element(here.id))
    small = _open(qtbot, window, window.place(2, there))
    small.window().activateWindow()
    small.view.setFocus()
    QTest.keyClick(small.view, Qt.Key.Key_Delete)
    assert set(window.selection_manager.elements) == {here.id}
    assert window.canvas_controller.selection_subject == SelectionSubject.element(here.id)
    QTest.keyClick(small.view, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert set(window.selection_manager.elements) == {here.id, there.id}
    QTest.keyClick(small.view, Qt.Key.Key_Escape)
    assert not small.view.hasFocus()
    small.close_view()


def test_a_change_elsewhere_is_seen_and_a_deleted_object_is_no_longer_selected(qtbot, window):
    item = window.add_region(1, (100, 100, 80, 60))
    window.show_frame(1)
    small = _open(qtbot, window, window.place(1, item))
    small.canvas.set_selection_subject(SelectionSubject.element(item.id))
    window.canvas_controller.remove_element(item.id)
    qtbot.waitUntil(lambda: not small.canvas.selection_subject.id, timeout=1000)
    assert not small.canvas.visible_elements_map()
    small.close_view()


def test_icons_stand_beside_a_wide_picture_and_under_a_narrow_one(qtbot, window):
    item = window.add_region(0, (100, 100, 80, 60))
    small = _open(qtbot, window, window.place(0, item), width=640)
    assert small.strip.x() > small.area.geometry().right() and small.strip.height() > small.strip.width()
    wide = small.area.width()
    small.resize(size_for(340, small.strip_thickness(small)))
    assert small.strip.y() > small.area.geometry().bottom() and small.strip.width() > small.strip.height()
    assert small.area.width() == 340 < wide
    assert strip_at_side(640) and not strip_at_side(340)
    assert all(button.accessibleName() and button.toolTip() for button in small.buttons.values())
    small.close_view()


def test_a_new_width_is_filled_after_an_edit_but_the_zoom_of_the_person_stays(qtbot, window):
    item = window.add_region(0, (100, 100, 80, 60))
    small = _open(qtbot, window, window.place(0, item), width=340)
    _drag(small, (140, 130), (150, 135))
    narrow = small.view.scale_factor
    small.resize(size_for(640, small.strip_thickness(small)))
    assert small.view.scale_factor > narrow * 1.3
    small.view.setFocus()
    small._pan(QPoint(5, 5))
    wide = small.view.scale_factor
    small.resize(size_for(340, small.strip_thickness(small)))
    assert small.view.scale_factor == wide
    small.close_view()


def test_a_view_of_a_picture_already_read_looks_at_its_place(qtbot, window):
    item = window.add_region(0, (100, 100, 80, 60))
    window.show_frame(0)
    for _again in range(2):
        small = _open(qtbot, window, window.place(0, item))
        viewport, scale = small.area.viewport(), small.view.scale_factor
        x, y, width, height = look_at(small.canvas, small.place, 640, 400, viewport.width() / viewport.height())
        assert max(width * scale / viewport.width(), height * scale / viewport.height()) == pytest.approx(1, abs=.05)
        middle = small.view.mapTo(viewport, _at(small, x + width / 2, y + height / 2))
        assert (middle - viewport.rect().center()).manhattanLength() < 8
        small.close_view()


def test_pages_show_other_frames_and_the_main_canvas_keeps_its_own(qtbot, window):
    first, second = window.add_region(1, (100, 100, 80, 60)), window.add_region(3, (300, 200, 80, 60))
    window.show_frame(0)
    small = _open(qtbot, window, window.place(1, first), window.place(3, second))
    assert small.canvas.selection_subject == SelectionSubject.element(first.id)
    small.buttons["next"].click()
    qtbot.waitUntil(lambda: small.ready and small.canvas.image_source.frame_ref == window.address(3), timeout=5000)
    assert small.canvas.selection_subject == SelectionSubject.element(second.id)
    assert small.page_label.text() == "2/2" and not small.buttons["next"].isEnabled()
    assert window.canvas_controller.image_source.frame_ref == window.address(0)
    assert not window.canvas_controller.selection_subject.id
    small.close_view()


def test_the_wheel_belongs_to_the_chat_until_the_picture_is_clicked(qtbot, window):
    item = window.add_region(0, (100, 100, 80, 60))
    small = _open(qtbot, window, window.place(0, item))
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtWidgets import QApplication

    def turn():
        point = QPointF(20, 20)
        event = QWheelEvent(point, small.view.mapToGlobal(point), QPoint(), QPoint(0, 120), Qt.MouseButton.NoButton,
                            Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
        QApplication.sendEvent(small.view, event)
        return event.isAccepted()

    scale = small.view.scale_factor
    assert not turn()
    qtbot.wait(120)
    assert small.view.scale_factor == scale
    small.window().activateWindow()
    small.view.setFocus()
    turn()
    qtbot.waitUntil(lambda: small.view.scale_factor > scale, timeout=1000)
    small.close_view()


def test_one_menu_serves_both_canvases_and_offers_the_frequent_tools(qtbot, window):
    item = window.add_region(1, (100, 100, 80, 60))
    window.show_frame(1)
    small = _open(qtbot, window, window.place(1, item))
    contents = []
    for canvas in (window.canvas_controller, small.canvas):
        canvas.subject_menu.show_menu(str(item.id), [str(item.id)], QPoint(10, 10))
        menu = canvas.view._active_context_menus[-1]
        row = menu.actions()[0]
        assert row.objectName() == "canvasQuickCommands"
        contents.append(([action.text() for action in menu.actions()],
                         [button.objectName() for button in row.defaultWidget().findChildren(QToolButton)]))
        menu.close()
    assert contents[0] == contents[1]
    assert contents[0][1] == ["canvasQuick_" + name for name in MENU_COMMANDS if name]
    small.close_view()


def test_a_view_closed_in_the_middle_of_a_zoom_leaves_nothing_moving(qtbot, window):
    small = _open(qtbot, window, window.place(1, window.add_region(1, (100, 100, 80, 60))))
    zoom, gone = small.host.view_transform.smooth_wheel, []
    zoom.destroyed.connect(lambda: gone.append(True))
    small.host.smooth_wheel_zoom_at(QPointF(20, 20), 120)
    assert zoom.running
    small.close_view()
    qtbot.waitUntil(lambda: bool(gone), timeout=5000)


def test_owners_that_read_the_main_picture_are_not_offered_for_another_frame(qtbot, window):
    item = window.add_region(1, (100, 100, 80, 60))
    window.learning_workspace = object()
    window.show_frame(0)
    small = _open(qtbot, window, window.place(1, item))
    assert small.host.learning_workspace is None
    window.show_frame(1)
    assert small.host.learning_workspace is window.learning_workspace
    small.close_view()
