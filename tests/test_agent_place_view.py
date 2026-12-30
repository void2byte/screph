"""Agent activity is passive. Only a person's explicit timeline choice moves the frame."""

from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import QLabel, QMainWindow, QScrollArea, QVBoxLayout, QWidget
from shiboken6 import delete

from ai_agent.chat.frame_read import AgentPlace, AgentRegion
from ai_agent.ui.agent_pixels import PixelComparison
from ai_agent.ui.agent_place_view import REGIONS, RUN, SEEK, AgentPlaceView, agent_initials
from ai_agent.ui.agent_roster import FREE, AgentRow
from screen_selector.cv.timeline.agent_marks import (
    COMPUTED, FACTS, FAILED, MARKED, MOVED, OUTDATED, PROPOSED, READ, RUNNING)
from screen_selector.cv.timeline.navigation_strip import TimelineNavigationStrip
from screen_selector.cv.timeline.settings import TimelineModuleSettings
from screen_selector.cv.timeline.widget import CVAdvancedTimelineWidget
from screen_selector.selector.ui.canvas.workspace.image_history_bar import CanvasImageHistoryBar
from screen_selector.selector.ui.canvas.workspace.pane_widget import CanvasPaneWidget

CLAUDE, SCREPH = "agent:talk", "screph:own"
DONE = datetime(2026, 12, 27, 14, 2, tzinfo=timezone.utc)


class Frames(QObject):
    def get_frame_count(self):
        return 200

    def has_timeline_thumbnail_source(self):
        return True

    def peek_timeline_thumbnail(self, frame, **_size):
        return self.get_timeline_preview_source(frame)

    def get_timeline_preview_source(self, frame):
        image = QImage(160, 90, QImage.Format.Format_RGB32)
        image.fill(QColor.fromHsv(frame * 31 % 360, 120, 170))
        return image

    def get_frame(self, frame):
        return QPixmap.fromImage(self.get_timeline_preview_source(frame))


class Places(QObject):
    """The contract of ``AgentPlaces``; a target is the zero-based frame itself."""

    changed = Signal()
    comparison_changed = Signal()
    pixels_changed = Signal()
    remark_sent = Signal(object, object)
    reset = Signal()

    def __init__(self):
        super().__init__()
        self.records, self.requests, self.cancelled, self.gone = {}, [], 0, set()
        self.refusal, self.returned, self.dialogues, self.runs = "", [], [], []
        self.pixel_requests, self.pixels_cancelled, self.remarks = [], 0, []

    def tell(self, key, frame, phase="running", delivered=None, reason="", **facts):
        self.records.pop(key, None)
        self.records[key] = AgentPlace(agent_key=key, target=frame, phase=phase, image_delivered=delivered,
                                       reason=reason, finished_at=None if phase == "running" else DONE,
                                       **facts)
        self.changed.emit()

    def places(self):
        return tuple(sorted(self.records.values(), key=lambda place: place.sequence, reverse=True))

    def locate(self, target):
        return (None, "Кадр удалён из клипа.") if target in self.gone else (target, "")

    def can_return(self, place):
        return not self.refusal, self.refusal

    def return_to_origin(self, place):
        self.returned.append(place.origin)
        return not self.refusal, self.refusal or "Снова открыт кадр 124."

    def open_dialogue(self, place):
        self.dialogues.append(place.operation_id)
        return False, "Диалог закрыт."

    def open_run(self, place):
        self.runs.append(place.operation_id)
        return True, ""

    run_record = compared = None
    pixels_gone = ""

    remark_refusal = ""

    def can_remark(self, place):
        return not self.remark_refusal, self.remark_refusal

    def compose_remark(self, place, spots):
        self.remarks.append((place.operation_id, spots))
        return True, ""

    def can_open_pixels(self, place):
        return not self.pixels_gone, self.pixels_gone

    def open_pixels(self, place, callback):
        self.pixel_requests.append((place.operation_id, callback))

    def cancel_pixels(self):
        self.pixels_cancelled += 1

    def run_comparison(self, place):
        self.compared = place
        return None, "Редактор CV закрыт."

    def run_details(self, place):
        self.runs.append(place.operation_id)
        return self.run_record, "" if self.run_record else "Параметры этого запуска больше не хранятся."

    def open_snapshot(self, target, callback):
        self.requests.append((target, callback))

    def cancel_snapshot(self):
        self.cancelled += 1


class Roster(QObject):
    changed = Signal()
    rows = (AgentRow(SCREPH, FREE, "Агент Screph", "Агент Screph · ключ API", ""),
            AgentRow(CLAUDE, FREE, "Claude Code", "Claude Code · screph", ""))


@pytest.fixture
def desk(qtbot, monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr("screen_selector.cv.timeline.selection.persistence.timeline_selection_state_path",
                        lambda: tmp_path / "selection.json")
    main = QMainWindow()
    qtbot.addWidget(main)
    body = QWidget()
    layout = QVBoxLayout(body)
    pane = CanvasPaneWidget(pane_id="primary", canvas_view=QLabel("Canvas"), scroll_area=QScrollArea())
    pane.set_navigation_widget(CanvasImageHistoryBar("primary", tuple))
    timeline = CVAdvancedTimelineWidget(settings=TimelineModuleSettings(presentation_mode="expanded"),
                                        frame_source=Frames())
    layout.addWidget(pane, 1)
    layout.addWidget(timeline)
    main.setCentralWidget(body)
    main.canvas_workspace = pane
    pane.primary_pane = lambda: pane
    main.resize(1000, 700)
    main.show()
    timeline.set_frame_count(200)
    timeline.set_current_frame(123)
    timeline.set_visible_range(118, 130)
    places = Places()
    view = AgentPlaceView(main, places, timeline, Roster(main))
    qtbot.waitExposed(main)
    yield SimpleNamespace(main=main, pane=pane, timeline=timeline, strip=timeline.timeline_canvas, places=places,
                          view=view, caption=view.caption)
    timeline.cleanup()


def marks(desk):
    return {item.mark.key: item for item in desk.strip.placed_agent_marks()}


def _open_details(caption):
    caption._fill_menu()
    details = next(action for action in caption.agent_menu.actions() if action.objectName() == "agentPlaceDetails")
    assert details.isEnabled()
    details.trigger()


def test_agent_accent_tracks_the_chosen_valid_frame_and_respects_the_filter(desk):
    desk.places.tell(SCREPH, 119)
    desk.places.tell(CLAUDE, 127, "done", True)
    desk.view.choose(CLAUDE)
    assert desk.strip._agent_frame() == 127
    assert not marks(desk)[SCREPH].mark.focused
    desk.timeline.set_frame_scope((2, 39, 119, 123, 150), source_token=1)
    desk.view.refresh()
    assert desk.strip._agent_frame() is None
    desk.view.choose(SCREPH)
    assert desk.strip._agent_frame() == 119
    desk.places.tell(SCREPH, 119, "done", kind=RUN, stale=True)
    desk.view.refresh()
    assert marks(desk)[SCREPH].mark.state == OUTDATED and desk.strip._agent_frame() is None


def test_strip_glow_follows_thumbnail_edges_and_the_exact_cursor_in_a_run(desk, qtbot):
    # Give the painter a ready image at every scale, independent of the
    # parent timeline's asynchronous thumbnail preparation and zoom limits.
    desk.places.tell(CLAUDE, 126)
    desk.view.refresh()
    strip = TimelineNavigationStrip(Frames())
    qtbot.addWidget(strip)
    strip.resize(960, 64)
    strip.set_frame_count(200)
    strip.set_agent_marks([marks(desk)[CLAUDE].mark])
    strip.show()
    qtbot.waitExposed(strip)
    strip.set_visible_range(125, 127)
    rect = strip._timeline_rect()
    tile = next(cell for cell, frame in strip._tile_frames(rect) if frame == 126)
    assert not tile.intersects(strip.placed_agent_marks()[0].rect)

    def red(img, x, y):
        scale = img.devicePixelRatio()
        color = img.pixelColor(int(x * scale), int(y * scale))
        return color.red() - color.green()

    wide = strip.grab().toImage()
    x, y = tile.center().x(), tile.center().y()
    assert red(wide, tile.left() + .6, y) > red(wide, tile.left() + 3., y) > red(wide, x, y)
    assert red(wide, x, tile.bottom() - .6) > red(wide, x, y)
    for compact in (False, True):
        strip.set_collapsed(compact)
        strip.resize(960, strip.sizeHint().height())
        strip.set_visible_range(0, 199)
        body = strip._selection_overlay_rect()
        x, y = strip._x_from_frame(126), body.top() + 3.
        assert not strip.placed_agent_marks()[0].rect.contains(x, y)
        narrow = strip.grab().toImage()
        assert red(narrow, x, y) > 130
        for side in (-1, 1):
            assert red(narrow, x, y) > red(narrow, x + 3 * side, y)
    strip.set_visible_range(45, 80)
    assert strip._agent_frame() is None and strip.placed_agent_marks()[0].beyond == 1


def test_two_agents_read_while_the_person_keeps_the_frame(desk, qtbot):
    before = (desk.timeline._state.current_frame, desk.strip._visible_start_frame, desk.strip._visible_end_frame)
    height, moved = desk.pane.top_row.height(), []
    desk.timeline.go_to_frame_requested.connect(moved.append)
    assert desk.caption.isHidden()
    desk.places.tell(CLAUDE, 127)
    desk.view.refresh()
    assert desk.caption.state_line._line == "кадр 128 · читает" and marks(desk)[CLAUDE].mark.state == RUNNING
    desk.places.tell(SCREPH, 119)
    desk.view.refresh()
    assert desk.caption._shown == CLAUDE  # a running read of the shown agent is not taken off the screen
    desk.places.tell(SCREPH, 119, "done", False, "Агент получает только описание кадра.")
    desk.view.refresh()
    assert marks(desk)[CLAUDE].mark.state == RUNNING and marks(desk)[SCREPH].mark.state == FACTS
    assert [marks(desk)[key].mark.label for key in (CLAUDE, SCREPH)] == ["CC", "АS"]
    for key, frame in ((CLAUDE, 127), (SCREPH, 119)):
        assert desk.strip.frame_marker_rect(frame).contains(marks(desk)[key].rect.center())
    assert "без изображения" in desk.strip.accessibleDescription()
    desk.places.tell(CLAUDE, 127, "done", True)
    desk.view.refresh()
    assert marks(desk)[CLAUDE].mark.state == READ

    assert not moved
    assert before == (desk.timeline._state.current_frame, desk.strip._visible_start_frame,
                      desk.strip._visible_end_frame)
    assert desk.pane.top_row.height() == height
    qtbot.mouseClick(desk.strip, Qt.MouseButton.LeftButton, pos=marks(desk)[CLAUDE].rect.center().toPoint())
    assert moved == [127] and desk.timeline._state.current_frame == 127
    assert not desk.places.requests and desk.view._frame_window is None
    qtbot.mouseClick(desk.strip, Qt.MouseButton.LeftButton,
                     pos=desk.strip.frame_marker_rect(121).center().toPoint())
    assert moved == [127, 121]


def test_edge_mark_activates_its_agent_and_exact_frame_but_a_replaced_mark_does_not(desk, qtbot):
    desk.places.tell(CLAUDE, 127)
    desk.places.tell(SCREPH, 39)
    desk.view.choose(CLAUDE)
    activated = []
    desk.view.timeline_frame_activated.connect(activated.append)
    edge = marks(desk)[SCREPH]
    assert edge.beyond == -1
    qtbot.mouseClick(desk.strip, Qt.MouseButton.LeftButton, pos=edge.rect.center().toPoint())
    assert activated == [39] and desk.view.shown_key() == SCREPH
    assert desk.timeline._state.current_frame == 39
    old_point = marks(desk)[SCREPH].rect.center().toPoint()
    desk.places.tell(SCREPH, 72)  # refresh is still pending
    qtbot.mouseClick(desk.strip, Qt.MouseButton.LeftButton, pos=old_point)
    assert activated == [39] and desk.timeline._state.current_frame == 39
    assert not desk.places.requests and desk.view._frame_window is None


def test_words_tell_a_picture_from_data_refusal_and_cancel(desk):
    told = {}
    for name, facts in {"picture": (127, "done", True), "data": (127, "done", False), "failed": (127, "failed"),
                        "cancelled": (127, "cancelled"), "unknown": (127, "unknown"),
                        "refused": (None, "refused", None, "Доступ закрыт.")}.items():
        desk.places.tell(CLAUDE, *facts)
        desk.view.refresh()
        told[name] = desk.caption.state_line._line
    assert len(set(told.values())) == 6 and "передано" in told["picture"]
    assert not any("передано" in text for name, text in told.items() if name != "picture")
    # The refusal takes the frame of the read before it off the strip.
    assert not marks(desk) and "128" not in told["refused"]
    assert not desk.caption.show_button.isEnabled() and desk.caption.show_button.toolTip() == "Доступ закрыт."


def test_a_frame_out_of_sight_is_named_and_a_hidden_one_is_not_drawn_elsewhere(desk):
    desk.places.tell(CLAUDE, 127, "done", True)
    desk.places.tell(SCREPH, 39)
    desk.view.refresh()
    away = marks(desk)[SCREPH]
    assert away.beyond == -1 and away.text == "АS 40"
    desk.timeline.set_frame_scope((2, 39, 123, 150), source_token=1)
    desk.view.refresh()
    assert set(marks(desk)) == {SCREPH}
    assert next(line for line in desk.view.lines if line.frame == 127).text.startswith("кадр 128, скрыт фильтром")
    desk.places.gone.add(39)
    desk.places.changed.emit()
    desk.view.refresh()
    assert not marks(desk) and desk.caption.show_button.toolTip() == "Кадр удалён из клипа."


def test_the_frame_window_stays_on_its_frame_and_closes_with_the_project(desk):
    desk.places.tell(CLAUDE, 127, "done", True)
    desk.view.refresh()
    _open_details(desk.caption)
    window = desk.view._frame_window
    assert window.isVisible() and window.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    (target, receive), = desk.places.requests
    desk.places.tell(CLAUDE, 140)
    desk.view.refresh()
    picture = QImage(64, 36, QImage.Format.Format_RGB32)
    picture.fill(QColor("teal"))
    receive(picture, "")
    assert target == 127 and "128" in window.windowTitle() and window.image_view.image.size() == picture.size()

    window.close()
    assert window.image_view.image is None
    _open_details(desk.caption)
    window.close()
    assert desk.places.cancelled == 1
    desk.places.requests[-1][1](picture, "")  # a late picture of a closed window
    assert window.image_view.image is None and not window.isVisible()
    _open_details(desk.caption)
    asked = len(desk.places.requests)
    desk.places.records.clear()
    desk.view.open_details(CLAUDE)  # the access is gone, the line on the screen is not yet
    assert len(desk.places.requests) == asked
    desk.places.reset.emit()
    assert window.isHidden() and desk.caption.isHidden() and not marks(desk)


def test_the_choice_of_the_person_holds_until_the_agent_is_gone(desk):
    desk.places.tell(CLAUDE, 127, "done", True)
    desk.places.tell(SCREPH, 119, "done", False)
    desk.view.refresh()
    assert desk.caption._shown == SCREPH and "и ещё 1" in desk.caption._names[0]
    desk.caption._fill_menu()
    next(action for action in desk.caption.agent_menu.actions() if "Claude" in action.text()).trigger()
    desk.places.tell(SCREPH, 120)
    desk.view.refresh()
    assert desk.caption._shown == CLAUDE
    del desk.places.records[CLAUDE]
    desk.view.refresh()
    assert desk.caption._shown == SCREPH


def test_a_jump_of_the_agent_offers_the_way_back_of_the_person(desk):
    caption = desk.caption
    desk.places.tell(CLAUDE, 127, kind=SEEK)
    desk.view.refresh()
    assert caption.state_line._line == "кадр 128 · переходит" and not caption.back_button.text()
    desk.places.tell(CLAUDE, None, "refused", None, "Нет согласия.", kind=SEEK, origin=123)
    desk.view.refresh()
    assert "открыт" not in caption.state_line._line and not caption.back_button.text() and not marks(desk)

    desk.places.tell(CLAUDE, 127, "done", kind=SEEK, origin=123)
    desk.view.refresh()
    assert "открыт агентом" in caption.state_line._line and marks(desk)[CLAUDE].mark.state == MOVED
    assert caption.back_button.text() == "К кадру 124" and caption.back_button.isEnabled()
    moved = []
    desk.timeline.go_to_frame_requested.connect(moved.append)
    caption.back_button.click()
    assert desk.places.returned == [123] and not moved  # the owner moves the frame, not the view
    caption.back_button.hide()  # there is no room for it: the menu has the command
    caption._fill_menu()
    next(action for action in caption.agent_menu.actions() if action.text() == "К кадру 124").trigger()
    assert desk.places.returned == [123, 123]
    assert desk.main.statusBar().currentMessage() == "Снова открыт кадр 124."

    desk.places.refusal = "Вы уже открыли другой кадр."
    desk.timeline.set_current_frame(121)
    assert desk.view._refresh.isActive()
    desk.view.refresh()
    assert not caption.back_button.isEnabled() and caption.back_button.toolTip() == desk.places.refusal


def regions(state="proposed"):
    return dict(kind=REGIONS, source_size=(1920, 1080), regions=(
        AgentRegion("a", "Кнопка <b>", "rect", ((192, 108), (384, 216)), state),
        AgentRegion("b", "Круг", "ellipse", ((960, 540), (1152, 972)), state),
        AgentRegion("c", "Угол", "polygon", ((1700, 1000), (1900, 1000), (1900, 1070)), state)))


def test_the_window_follows_one_agent_until_the_person_works_in_it(desk, qtbot):
    desk.places.tell(CLAUDE, 127, "done", True)
    desk.view.refresh()
    desk.view.follow_agent(CLAUDE)
    window, frame = desk.view._frame_window, desk.timeline._state.current_frame
    window.move(40, 50)
    place, targets = window.pos(), lambda: [target for target, _ in desk.places.requests]
    for target in (128, 129):  # a quick series: the first one keeps its time, then the last one comes
        desk.places.tell(CLAUDE, target)
        desk.places.tell(SCREPH, 119)
        desk.view.refresh()
    assert targets() == [127]
    qtbot.waitUntil(lambda: targets() == [127, 129], timeout=5000)
    assert window.pos() == place and desk.timeline._state.current_frame == frame
    assert "130" in window.windowTitle() and window.follow_button.isChecked()

    shot = QImage(960, 540, QImage.Format.Format_RGB32)
    shot.fill(QColor("gray"))
    desk.places.requests[-1][1](shot, "")
    window.spot_bar.buttons["point"].click()
    assert not window.follow_button.isChecked()
    window.image_view.spot_drawn.emit("point", ((412, 88),))
    desk.places.tell(CLAUDE, 131)
    desk.view._next_step.stop()
    desk.view.refresh()
    assert targets() == [127, 129] and window.spots[0].points == ((412, 88),)  # nothing leaves the hand
    window.spot_bar.send_button.click()
    (operation, spots), = desk.places.remarks
    assert operation == desk.view._window_line.place.operation_id and spots == window.spots
    step = desk.view._window_line.place
    desk.places.remark_sent.emit(step, ())
    assert window.spots  # other places
    desk.places.remark_sent.emit(step, window.spots)
    assert not window.spots
    window.image_view.spot_drawn.emit("rect", ((10, 10), (30, 40)))
    desk.places.remark_refusal = "Диалог агента больше недоступен."
    desk.view.refresh()
    assert not window.spot_bar.send_button.isEnabled() and window.spots
    window.follow_button.click()
    assert targets()[-1] == 131 and not window.spots  # the places belonged to the former step
    window.close()
    assert not window.follow_button.isChecked()


def test_pixels_open_on_request_and_leave_with_their_owner(desk):
    facts = dict(kind="image_edit.apply_operation", method="Размытие", pixel_kind="draft", source_size=(80, 60))
    desk.places.tell(CLAUDE, None, "done", **facts)
    desk.view.refresh()
    assert "Размытие: готово" in desk.caption.state_line._line and not desk.caption.show_button.isEnabled()
    desk.caption.show_button.click()
    assert desk.view._frame_window is None
    _open_details(desk.caption)  # without a frame the pixels are what there is to see
    window = desk.view._frame_window
    assert "черновик" in window.windowTitle() and window.pictures.currentWidget() is window.pixels
    (operation, answer), = desk.places.pixel_requests
    assert operation == desk.places.records[CLAUDE].operation_id
    picture = QImage(80, 60, QImage.Format.Format_RGBA8888)
    picture.fill(QColor("red"))
    answer(PixelComparison(picture, picture, picture, changed=4), "")
    assert window.pixels.view.image is not None and window.pixels.note.text() == "Изменено 4 px"
    desk.places.pixels_gone = "Снимки этого шага больше не хранятся."
    desk.places.pixels_changed.emit()
    assert window.pixels.view.image is None and window.pixels._data is None and window.pixels_button.isEnabled()
    window.pixels_button.click()
    desk.places.pixels_changed.emit()
    assert window.pictures.currentWidget() is window.image_view and not window.pixels_button.isEnabled()

    desk.places.pixels_gone = ""
    desk.places.tell(CLAUDE, 127, "done", kind=RUN, method="Порог", pixel_kind="mask")
    desk.view.refresh()
    desk.view.open_details(CLAUDE)
    assert window.pictures.currentWidget() is window.image_view and window.pixels_button.isVisible()
    window.pixels_button.click()
    assert len(desk.places.pixel_requests) == 2
    window.close()
    assert desk.places.pixels_cancelled == 1 and not window.pixels_button.isChecked()


def test_an_edit_shows_both_outlines_and_the_shift_of_every_edge(desk):
    before = (AgentRegion("a", "Кнопка", "rect", ((100, 100), (220, 140)), "before"),
              AgentRegion("b", "Знак", "rect", ((500, 500), (600, 600)), "before"),
              AgentRegion("c", "Линия", "polyline", ((10, 10), (50, 50)), "before"))
    after = (AgentRegion("a", "Кнопка", "rect", ((112, 97.5), (232, 140)), "proposed"),
             AgentRegion("b", "Знак", "ellipse", ((500, 500), (600, 600)), "proposed"),
             AgentRegion("c", "Линия", "polyline", ((10.01, 10), (50, 50)), "proposed"))
    facts = dict(kind="canvas.set_object_bbox", source_size=(1920, 1080), before_regions=before)
    desk.places.tell(CLAUDE, 127, "proposed", regions=after, **facts)
    desk.view.refresh()
    assert desk.caption.state_line._line == "кадр 128 · предлагает изменить объектов: 3"
    assert marks(desk)[CLAUDE].mark.state == PROPOSED
    desk.view.open_details(CLAUDE)
    window, shot = desk.view._frame_window, QImage(960, 540, QImage.Format.Format_RGB32)
    shot.fill(QColor("gray"))
    desk.places.requests[-1][1](shot, "")
    table, image = window.edit_details, window.image_view
    rows = [[table.topLevelItem(row).text(column) for column in range(6)] for row in range(3)]
    assert rows[0] == ["1 Кнопка", "+12", "−2.5", "+12", "0", "120×40 → 120×42.5"]
    assert rows[1][1:5] == ["0"] * 4 and "границы те же, форма изменена" in rows[1][5]
    assert rows[2][1] == "≈0"  # moved, only less than the table can show
    assert not table.isHidden() and {len(items) for items in image._shapes.values()} == {5}
    table.setCurrentItem(table.topLevelItem(1))
    assert image._shapes["a"][0].opacity() < 1 == image._shapes["b"][0].opacity()

    done = tuple(replace(region, state="applied") for region in after)
    place = desk.places.records[CLAUDE]
    desk.places.records[CLAUDE] = replace(place, phase="applied", regions=done, finished_at=DONE)
    desk.view.refresh()
    assert "изменено объектов: 3" in window.caption.text() and marks(desk)[CLAUDE].mark.state == MARKED
    assert table.currentItem() is table.topLevelItem(1) and image._shapes["a"][0].opacity() < 1
    for phase in ("rejected", "cancelled", "failed"):
        desk.places.records[CLAUDE] = replace(place, phase="proposed")
        desk.view.refresh()
        assert image._shapes and not table.isHidden()
        desk.places.records[CLAUDE] = replace(place, phase=phase, regions=(), before_regions=(), finished_at=DONE)
        desk.view.refresh()
        assert not image._shapes and table.isHidden(), phase
    for phase, said in (("proposed", "предлагает правку объектов"), ("applied", "объекты изменены")):
        desk.places.tell(CLAUDE, 127, phase, None, "Объекты не на этом кадре.", kind="canvas.move_objects")
        desk.view.refresh()
        assert said in desk.caption.state_line._line and "Объекты не на" in desk.caption.state_line.toolTip()


def test_proposed_regions_lie_on_the_snapshot_and_leave_with_a_refusal(desk, qtbot):
    desk.places.tell(CLAUDE, 127, "proposed", **regions())
    desk.view.refresh()
    assert desk.caption.state_line._line == "кадр 128 · предлагает рамок: 3"
    assert marks(desk)[CLAUDE].mark.state == PROPOSED and marks(desk)[CLAUDE].text == "CC?"
    desk.view.open_details(CLAUDE)
    window = desk.view._frame_window
    image = window.image_view
    assert not image.region_rects()  # there is no picture yet
    shot = QImage(960, 540, QImage.Format.Format_RGB32)
    shot.fill(QColor("gray"))
    desk.places.requests[-1][1](shot, "")
    boxes = [image._shapes[key][0].path().boundingRect().getRect() for key in "abc"]
    assert boxes == [(96, 54, 96, 54), (480, 270, 96, 216), (850, 500, 100, 35)]  # in the pixels of the snapshot
    assert len(image.region_rects()) == 3

    desk.places.records[CLAUDE] = replace(desk.places.records[CLAUDE], phase="applied", finished_at=DONE,
                                          regions=regions("applied")["regions"])
    desk.view.refresh()
    assert marks(desk)[CLAUDE].mark.state == MARKED and "добавлено рамок: 3" in window.caption.text()
    assert image._shapes["a"][1].pen().style() == Qt.PenStyle.SolidLine
    for phase in ("rejected", "cancelled", "failed"):  # the state of the regions is not trusted then
        desk.places.records[CLAUDE] = replace(desk.places.records[CLAUDE], phase=phase, regions=regions()["regions"])
        desk.view.refresh()
        assert not image._shapes and len(image.scene().items()) == 1 and image.image is not None
    qtbot.mouseClick(window.dialogue_button, Qt.MouseButton.LeftButton)
    assert desk.places.dialogues == [desk.places.records[CLAUDE].operation_id]
    assert desk.main.statusBar().currentMessage() == "Диалог закрыт."

    desk.places.tell(CLAUDE, 127, "proposed", **regions())
    desk.view.refresh()
    desk.view.open_details(CLAUDE)
    desk.places.requests[-1][1](shot, "")
    desk.places.tell(CLAUDE, 120)  # other work: the outcome of the proposal is not known here
    desk.view.refresh()
    assert not image._shapes and "в диалоге" in window.caption.text()
    window.dialogue_button.click()
    assert desk.places.dialogues[-1] == desk.places.records[CLAUDE].operation_id  # not of the proposal


def test_a_cv_run_is_told_until_its_own_end_and_none_differs_from_nothing(desk, qtbot):
    facts = dict(kind=RUN, method="Порог", source_size=(1920, 1080))
    desk.places.tell(CLAUDE, 12, **facts)
    desk.view.refresh()
    assert desk.caption.state_line._line == "кадр 13 · считает: Порог"
    boxes = tuple(replace(region, state="found") for region in regions()["regions"])
    for found, stale, said, state in (
            (3, False, "Порог: найдено 3", COMPUTED), (0, False, "Порог: найдено 0", COMPUTED),
            (None, False, "Порог: готово", COMPUTED), (3, True, "результат устарел · Порог", OUTDATED)):
        desk.places.tell(CLAUDE, 125, "done", found=found, stale=stale, regions=boxes if found else (), **facts)
        desk.view.refresh()
        assert said in desk.caption.state_line._line and marks(desk)[CLAUDE].mark.state == state
    desk.view.open_details(CLAUDE)
    window, shot = desk.view._frame_window, QImage(960, 540, QImage.Format.Format_RGB32)
    shot.fill(QColor("gray"))
    desk.places.requests[-1][1](shot, "")
    assert len(window.image_view.region_rects()) == 3
    shown = desk.places.records[CLAUDE].operation_id
    desk.places.tell(CLAUDE, 125, "failed", None, "Метод не выбран.", **facts)
    desk.view.refresh()
    assert marks(desk)[CLAUDE].mark.state == FAILED and "Метод не выбран." in desk.caption.state_line.toolTip()
    qtbot.mouseClick(window.run_button, Qt.MouseButton.LeftButton)
    window.run_details.toggle.click()
    assert desk.places.runs == [shown, shown]  # the run in the window, not the newer one
    assert "не хранятся" in window.run_details.note.text() and desk.places.compared is None
    desk.places.run_record = {"mode": "", "outcome": "done", "problem_step": None, "steps": [], "error": None,
                              "recipe": {"params": {"level": 3}}}
    window.run_details.read_again()
    assert desk.places.compared.operation_id == shown and "закрыт" in window.run_details.comparison.text()
    desk.places.compared = None
    desk.places.comparison_changed.emit()
    assert desk.places.compared.operation_id == shown
    desk.places.run_record = None
    desk.places.tell(CLAUDE, 125, "done", True)
    desk.view.refresh()
    desk.view.open_details(CLAUDE)
    assert window.run_button.isHidden() and window.run_details.isHidden()

    requests, asked = len(desk.places.requests), len(desk.places.runs)
    for target, gone in ((None, set()), (125, {125})):  # an image off the timeline, a removed frame
        desk.places.gone = gone
        desk.places.tell(CLAUDE, target, "done", found=0, **facts)
        desk.view.refresh()
        assert not desk.caption.show_button.isEnabled()
        desk.caption._fill_menu()
        assert not next(action for action in desk.caption.agent_menu.actions()
                        if action.objectName() == "agentPlaceDetails").isEnabled()
        assert "Подробности шага" not in desk.caption.show_button.toolTip()
        desk.places.tell(CLAUDE, target, "done", found=0, run_id="run", **facts)
        desk.view.refresh()
        assert not desk.caption.show_button.isEnabled()
        _open_details(desk.caption)
        assert window.isVisible() and window.run_details.toggle.isChecked() and "запуск CV" in window.windowTitle()
    assert len(desk.places.requests) == requests and len(desk.places.runs) == asked + 2
    window.close()
    assert not window.windowTitle() and not window.caption.text() and window.image_view._regions == ((), None)
    assert desk.view._window_line is None and window.run_details.isHidden()


def test_a_companion_is_told_where_the_agent_is_and_what_to_keep_free(desk):
    assert desk.view.anchors() == ()
    desk.places.tell(SCREPH, 119)
    desk.places.tell(CLAUDE, 127, "proposed", **regions())
    desk.view.refresh()
    desk.view.choose(CLAUDE)
    found = {anchor.kind: anchor for anchor in desk.view.anchors()}
    assert set(found) == {"caption", "mark"} and found["mark"].widget is desk.strip
    assert found["mark"].rect == marks(desk)[CLAUDE].rect.toAlignedRect()
    assert marks(desk)[SCREPH].rect.toAlignedRect() in found["mark"].avoid
    assert desk.strip.current_frame_rect().toAlignedRect() in found["mark"].avoid
    assert desk.caption.state_line.geometry() in found["caption"].avoid
    assert [anchor.kind for anchor in desk.view.anchors(SCREPH)] == ["mark"]
    desk.view.open_details(CLAUDE)
    shot = QImage(960, 540, QImage.Format.Format_RGB32)
    shot.fill(QColor("gray"))
    heard = []
    desk.view.anchors_changed.connect(lambda: heard.append(True))
    desk.places.requests[-1][1](shot, "")
    assert heard and [a.region_id for a in desk.view.anchors() if a.kind == "region"] == ["a", "b", "c"]
    desk.view._frame_window.close()
    assert not [a for a in desk.view.anchors() if a.kind == "region"]
    desk.places.records.clear()
    desk.view.refresh()
    assert desk.view.anchors() == ()


def test_a_narrow_row_keeps_the_frame_longer_than_the_name(desk):
    desk.places.tell(CLAUDE, 127, "done", True)
    desk.view.refresh()
    caption, wide = desk.caption, desk.caption.sizeHint().width()
    _full, short, least, _back, show = caption._widths
    for width, name, frame, button in ((wide, "CC · Claude Code", True, True), (wide - 10, "CC", True, True),
                                       (short + least + show, "CC", True, False), (short + 6, "CC", False, False)):
        caption.resize(width, 22)
        assert caption.agent_button.text() == name, width
        assert (not caption.state_line.isHidden(), not caption.show_button.isHidden()) == (frame, button), width
    assert caption.sizeHint().width() == wide and caption.minimumSizeHint().width() == 0


def test_another_timeline_takes_the_marks_and_a_destroyed_one_is_forgotten(desk, qtbot):
    desk.places.tell(CLAUDE, 127, "done", True)
    desk.view.refresh()
    activated = []
    desk.view.timeline_frame_activated.connect(activated.append)
    desk.view.bind_timeline(None)
    assert not marks(desk) and desk.caption.isVisible()  # the words stay without a timeline
    desk.strip.agent_mark_activated.emit(CLAUDE)
    desk.timeline.frame_activated.emit(127)
    assert not desk.places.requests and not activated
    other = CVAdvancedTimelineWidget(frame_source=Frames())
    other.set_frame_count(200)
    desk.view.bind_timeline(other)
    assert [mark.frame for mark in other.timeline_canvas._agent_marks] == [127]
    other.cleanup()
    delete(other)
    desk.view.refresh()  # a timer of the view may come after the end of the timeline
    desk.view.bind_timeline(QLabel("simple timeline", desk.main))
    desk.view.bind_timeline(desk.timeline)
    assert set(marks(desk)) == {CLAUDE}
    desk.strip.agent_mark_activated.emit(CLAUDE)
    assert activated == [127] and desk.view._frame_window is None


def test_marks_at_one_frame_do_not_cover_each_other(desk):
    desk.places.tell(CLAUDE, 127, "done", True)
    desk.places.tell(SCREPH, 127)
    for collapsed in (False, True):
        desk.strip.set_collapsed(collapsed)
        desk.view.refresh()
        first, second = (item.rect for item in marks(desk).values())
        assert not first.intersects(second) and desk.strip.rect().toRectF().contains(first.united(second))


def test_agents_of_one_name_get_different_initials():
    assert agent_initials([("a", "Claude Code"), ("b", "Claude Code"), ("c", "Codex")]) == {
        "a": "CC", "b": "CC2", "c": "CO"}
