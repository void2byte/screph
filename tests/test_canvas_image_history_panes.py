"""Per-pane image history: recording, arrows, list and navigation through owners."""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QColor, QImage, QUndoCommand, QUndoStack
from PySide6.QtWidgets import QMainWindow, QScrollArea, QWidget

from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.selector.ui.canvas.workspace.pane_widget import CanvasPaneWidget
from screen_selector.selector.ui.shell.canvas_image_history import SelectorCanvasImageHistory


def _image(color):
    image = QImage(32, 20, QImage.Format.Format_RGBA8888)
    image.fill(QColor(color))
    return image


def _frame_source(index, timeline="timeline-1"):
    ref = f"asset@rev:{index}"
    return SimpleNamespace(
        image=_image("#%02x4060" % (index * 20 % 255)), frame_ref=ref, source_ref="asset@rev",
        context=SimpleNamespace(metadata={"preview_timeline_context": {
            "timeline_id": timeline, "frame_index": index, "frame_ref": ref}}))


class FakeCanvas(QObject):
    source_image_changed = Signal(object)
    project_data_loaded = Signal()

    def __init__(self):
        super().__init__()
        self.image_source = None

    def set_image_source(self, source):
        self.image_source = source
        self.source_image_changed.emit(source)


class FakeWorkspace(QObject):
    pane_removed = Signal(str)

    def __init__(self, panes):
        super().__init__()
        self.panes = panes
        self.initializers = []

    def register_pane_initializer(self, owner, initializer):
        for pane in self.panes:
            initializer(pane)
        self.initializers.append((owner, initializer))

    def unregister_pane_initializer(self, owner):
        self.initializers = [item for item in self.initializers if item[0] is not owner]


class FakePresentations(QObject):
    assignment_changed = Signal(str, str)

    def __init__(self):
        super().__init__()
        self.assignments = {}
        self.specs = {"source": SimpleNamespace(label="Исходное"),
                      "canny": SimpleNamespace(label="Canny")}

    def assignment(self, pane_id):
        return self.assignments.get(pane_id, "source")

    def spec(self, presentation_id):
        return self.specs.get(presentation_id)

    def assign(self, pane_id, presentation_id):
        self.assignments[pane_id] = presentation_id
        self.assignment_changed.emit(pane_id, presentation_id)


class FakeUndo(QObject):
    state_changed = Signal()

    def __init__(self):
        super().__init__()
        self.stack = QUndoStack(self)
        # The project history counts every move of its position, as the real service does.
        self.navigation_revision = 0
        self.stack.indexChanged.connect(self._moved)

    def _moved(self, _index):
        self.navigation_revision += 1

    def record(self):
        self.stack.push(QUndoCommand("edit"))
        self.state_changed.emit()


class FakeMapping:
    timeline_id = "timeline-1"

    def __init__(self, count):
        self.count = count

    def _placement(self, index):
        return SimpleNamespace(source_frame_ref=SourceFrameRef("asset", "rev", index),
                               timeline_frame_index=index)

    def resolve_placement(self, index):
        if not 0 <= index < self.count:
            raise LookupError(index)
        return self._placement(index)

    def project_source_ref(self, ref):
        return [self._placement(ref.source_frame_ordinal)] if ref.source_frame_ordinal < self.count else []


class FakeCapture:
    def __init__(self, canvas, count=10):
        self.canvas = canvas
        self.state = "stopped"
        self.seeks = []
        manager = SimpleNamespace(timeline_id="timeline-1", timeline_revision=1, external_source_generation=0,
                                  current_frame=0, get_frame_count=lambda: count,
                                  timeline_mapping_service=lambda: FakeMapping(count))
        self.manager = manager
        self.controller = SimpleNamespace(model=SimpleNamespace(frame_manager=manager),
                                          recording_state=lambda: self.state)

    def is_media_import_pending(self):
        return False

    def go_to_frame(self, index):
        self.seeks.append(index)
        self.manager.current_frame = index
        self.canvas.set_image_source(_frame_source(index))

    def show_current_frame(self):
        self.canvas.set_image_source(_frame_source(self.manager.current_frame))
        return True


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        self.now += 5.0  # every observation stays on screen long enough
        return self.now


@pytest.fixture
def selector(qtbot):
    window = QMainWindow()
    qtbot.addWidget(window)
    panes = []
    for pane_id in ("primary", "view_b"):
        pane = CanvasPaneWidget(pane_id=pane_id, canvas_view=QWidget(), scroll_area=QScrollArea())
        panes.append(pane)
    host = QWidget(window)
    window.setCentralWidget(host)
    for pane in panes:
        pane.setParent(host)
    canvas = FakeCanvas()
    window.canvas_controller = canvas
    window.canvas_workspace = FakeWorkspace(panes)
    window.canvas_presentation_controller = FakePresentations()
    window.project_undo_service = FakeUndo()
    window.screen_capture_widget = FakeCapture(canvas)
    canvas.set_image_source(_frame_source(0))
    history = SelectorCanvasImageHistory(window, clock=Clock(), wall_clock=lambda: 1_700_000_000.0)
    yield SimpleNamespace(window=window, canvas=canvas, panes=panes, history=history,
                          capture=window.screen_capture_widget,
                          presentations=window.canvas_presentation_controller,
                          undo=window.project_undo_service)
    history.shutdown()


def _keys(selector, pane_id="primary"):
    return [entry.display.identity for entry in selector.history.history(pane_id).entries]


def test_every_pane_gets_its_own_arrows_above_the_canvas(selector):
    for pane in selector.panes:
        bar = selector.history.bar(pane.pane_id)
        assert pane.navigation_widget is bar
        assert bar.parentWidget() is pane.top_row
        # Single layout: the options header stays hidden, the arrows do not.
        assert pane.header.isHidden() and not pane.top_row.isHidden()
    buttons = selector.history.bar("primary")
    assert buttons.history_button.text() == "1/1"
    assert not buttons.step_back_button.isEnabled()
    assert buttons.step_back_button.accessibleName()


def test_the_agent_leaves_the_frame_on_screen_and_the_arrows_return_to_earlier_ones(selector):
    for index in (3, 5):  # the agent seeks frames while it works
        selector.capture.go_to_frame(index)
    assert _keys(selector) == [("asset@rev:0", "source"), ("asset@rev:3", "source"), ("asset@rev:5", "source")]
    assert selector.history.step("primary", -1)
    assert selector.capture.seeks[-1] == 3
    assert selector.history.history("primary").cursor == 1
    bar = selector.history.bar("primary")
    assert bar.history_button.text() == "2/3"
    assert bar.step_forward_button.isEnabled()
    # Stepping back is navigation, not a new entry.
    assert len(selector.history.history("primary").entries) == 3


def test_bold_arrows_skip_to_frames_with_actions(selector):
    selector.capture.go_to_frame(2)
    selector.undo.record()  # markup created on frame 2
    for index in (4, 6, 8):
        selector.capture.go_to_frame(index)
    selector.undo.record()  # and on frame 8
    selector.capture.go_to_frame(9)
    bar = selector.history.bar("primary")
    assert bar.jump_back_button.isEnabled() and not bar.jump_forward_button.isEnabled()
    assert selector.history.jump("primary", -1)
    assert selector.capture.seeks[-1] == 8
    assert selector.history.jump("primary", -1)
    assert selector.capture.seeks[-1] == 2
    assert not bar.jump_back_button.isEnabled()
    rows = selector.history.menu_rows("primary")
    assert [row.text.split(" · ")[0] for row in rows][:2] == ["Кадр 10", "Кадр 9"]
    assert [row.acted for row in rows] == [False, True, False, False, True, False]
    assert [row.current for row in rows].index(True) == 4


def test_each_pane_records_its_own_presentation_and_returns_to_it(selector):
    selector.presentations.assign("view_b", "canny")
    assert _keys(selector, "view_b") == [("asset@rev:0", "source"), ("asset@rev:0", "canny")]
    assert _keys(selector) == [("asset@rev:0", "source")]
    assert selector.history.step("view_b", -1)
    assert selector.presentations.assignment("view_b") == "source"
    assert selector.capture.seeks == []  # same image: no seek
    assert selector.history.history("view_b").cursor == 0
    # Returning to a processed view of another frame seeks and reassigns once.
    selector.capture.go_to_frame(4)
    history = selector.history.history("view_b")
    assert selector.history.go_to_entry("view_b", history.entries[1].entry_id)
    assert selector.capture.seeks[-1] == 0
    assert selector.presentations.assignment("view_b") == "canny"
    assert history.cursor == 1 and len(history.entries) == 3
    assert "Canny" in selector.history.menu_rows("view_b")[1].text


def test_busy_capture_refuses_and_reports(selector):
    selector.capture.go_to_frame(3)
    selector.capture.state = "recording"
    assert not selector.history.step("primary", -1)
    assert selector.capture.seeks == [3]
    assert "записи" in selector.window.statusBar().currentMessage()
    assert selector.history.history("primary").pending_entry_id is None


def test_a_refused_step_back_keeps_the_presentation_of_the_image_on_screen(selector):
    selector.presentations.assign("view_b", "canny")
    selector.capture.go_to_frame(4)
    selector.presentations.assign("view_b", "source")
    history = selector.history.history("view_b")
    assert _keys(selector, "view_b")[-2:] == [("asset@rev:4", "canny"), ("asset@rev:4", "source")]
    entries, cursor = len(history.entries), history.cursor
    selector.capture.state = "recording"

    assert not selector.history.go_to_entry("view_b", history.entries[1].entry_id)  # frame 1 as Canny

    assert selector.presentations.assignment("view_b") == "source"
    assert (len(history.entries), history.cursor) == (entries, cursor)
    assert "записи" in selector.window.statusBar().currentMessage()


def test_actions_past_the_undo_limit_still_mark_their_image(selector):
    selector.undo.stack.setUndoLimit(2)
    for _ in range(3):
        selector.undo.record()  # full from here on: the stack's index and count stand still
    assert (selector.undo.stack.index(), selector.undo.stack.count()) == (2, 2)
    selector.capture.go_to_frame(5)
    selector.undo.record()
    assert (selector.undo.stack.index(), selector.undo.stack.count()) == (2, 2)
    selector.capture.go_to_frame(7)

    rows = selector.history.menu_rows("primary")

    assert [row.text.split(" · ")[0] for row in rows] == ["Кадр 8", "Кадр 6", "Кадр 1"]
    assert [row.acted for row in rows] == [False, True, True]


def test_a_recent_image_outside_the_timeline_is_shown_again(selector):
    snip = SimpleNamespace(image=_image("#ff0000"), frame_ref="", source_ref="",
                           context=SimpleNamespace(metadata={}))
    selector.canvas.set_image_source(snip)
    selector.capture.go_to_frame(2)
    assert selector.history.step("primary", -1)
    assert selector.canvas.image_source is snip
    assert selector.history.history("primary").cursor == 1


def test_a_frame_removed_from_the_timeline_is_listed_but_not_reachable(selector):
    selector.capture.go_to_frame(7)
    selector.capture.manager.get_frame_count = lambda: 5
    selector.capture.manager.timeline_revision = 2
    selector.capture.manager.timeline_mapping_service = lambda: FakeMapping(5)
    selector.capture.go_to_frame(4)
    history = selector.history.history("primary")
    assert history.step_target(-1, reachable=selector.history.reachable) == 0
    rows = selector.history.menu_rows("primary")
    assert [row.enabled for row in rows] == [True, False, True]


def test_the_drop_down_list_shows_thumbnails_marks_and_returns_on_click(selector, qtbot):
    from PySide6.QtCore import Qt

    selector.capture.go_to_frame(2)
    selector.undo.record()
    selector.capture.go_to_frame(6)
    bar = selector.history.bar("primary")
    bar._fill_menu()
    view = bar.history_list
    texts = [view.item(row).text() for row in range(view.count())]
    assert texts[0].startswith("Кадр 7") and texts[0].endswith("сейчас")
    assert [view.item(row).font().bold() for row in range(view.count())] == [False, True, False]
    assert view.currentRow() == 0 and not view.item(0).icon().isNull()
    assert view.iconSize().width() >= 48
    rect = view.visualItemRect(view.item(2))
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
    assert selector.capture.seeks[-1] == 0
    seeks = len(selector.capture.seeks)
    view.itemActivated.emit(view.item(1))  # the same click reported as activation
    assert len(selector.capture.seeks) == seeks
    assert selector.history.history("primary").cursor == 0
    bar._fill_menu()
    assert view.item(2).text().endswith("сейчас")


def test_a_new_document_clears_every_pane(selector):
    selector.capture.go_to_frame(3)
    selector.canvas.project_data_loaded.emit()
    for pane_id in ("primary", "view_b"):
        assert _keys(selector, pane_id) == [("asset@rev:3", "source")]
    selector.history.history("primary")
    selector.window.canvas_workspace.pane_removed.emit("view_b")
    assert selector.history.history("view_b") is None
