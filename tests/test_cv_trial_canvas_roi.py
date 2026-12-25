"""Native trial ROI gestures use Canvas mapping without authoring annotations."""
from copy import deepcopy
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent, QPixmap
from PySide6.QtWidgets import QApplication, QCheckBox, QScrollArea

from screen_selector.cv.frame_trials.canvas_roi import TrialCanvasRoi, integer_rect
from screen_selector.selector.ui.canvas.widgets.canvas import CanvasWidgetView
from screen_selector.selector.domain.models import ScreenElement


@pytest.fixture
def roi(qtbot):
    view = CanvasWidgetView()
    view.setMinimumSize(1, 1)
    view.set_base_pixmap(QPixmap(500, 350))
    view.scale_factor = 2
    view.resize(1000, 700)
    scroll = QScrollArea()
    scroll.setWidget(view)
    scroll.resize(350, 260)
    scroll.show()
    qtbot.addWidget(scroll)
    owner = QObject(view)
    owner.panel = SimpleNamespace(mw=SimpleNamespace(canvas_controller=SimpleNamespace(primary_view=view)))
    owner.panel.apply_to_full_image_chk = QCheckBox(view)
    owner.panel.apply_to_full_image_chk.hide()
    owner.pin_session = SimpleNamespace(rects={}, default_rect=(40, 40, 40, 30), current_key="one")
    owner.changes = []
    def changed(rect):
        owner.changes.append(rect)
        owner.pin_session.rects[owner.pin_session.current_key] = rect
    owner.roi_changed = changed
    adapter = TrialCanvasRoi(owner)
    adapter.activate(owner.pin_session.default_rect)
    adapter.source_changed("one")
    yield owner, view, adapter, scroll
    adapter.deactivate()


def test_move_resize_zoom_scroll_and_per_source_geometry_are_transient(qtbot, roi):
    owner, view, adapter, scroll = roi
    view.elements_to_draw = {"ordinary": ScreenElement(40, 40, 80, 70, id="ordinary")}
    before = deepcopy(view.elements_to_draw["ordinary"].__dict__)
    ordinary_presses = []
    view.mouse_press_signal.connect(lambda event: ordinary_presses.append(event))
    scroll.horizontalScrollBar().setValue(35)
    scroll.verticalScrollBar().setValue(28)
    qtbot.mousePress(view, Qt.MouseButton.LeftButton, pos=QPoint(120, 110))
    qtbot.mouseMove(view, QPoint(146, 122))
    qtbot.mouseRelease(view, Qt.MouseButton.LeftButton, pos=QPoint(146, 122))
    assert adapter.current_rect == (53, 46, 40, 30)
    assert owner.changes == [(53, 46, 40, 30)]
    qtbot.mousePress(view, Qt.MouseButton.LeftButton, pos=QPoint(186, 152))
    qtbot.mouseMove(view, QPoint(206, 168))
    qtbot.mouseRelease(view, Qt.MouseButton.LeftButton, pos=QPoint(206, 168))
    assert adapter.current_rect == (53, 46, 50, 38)
    assert view.elements_to_draw["ordinary"].__dict__ == before
    assert not ordinary_presses
    owner.pin_session.current_key = "two"
    adapter.source_changed("two")
    assert adapter.current_rect == (40, 40, 40, 30)
    owner.pin_session.current_key = "one"
    adapter.source_changed("one")
    assert adapter.current_rect == (53, 46, 50, 38)
    assert len(owner.changes) == 2
    adapter.deactivate()
    qtbot.mouseClick(view, Qt.MouseButton.LeftButton, pos=QPoint(120, 110))
    assert len(ordinary_presses) == 1
    assert view.elements_to_draw["ordinary"].__dict__ == before


def test_cancel_and_source_switch_do_not_commit_pending_drag(qtbot, roi):
    owner, view, adapter, _scroll = roi
    qtbot.mousePress(view, Qt.MouseButton.LeftButton, pos=QPoint(120, 110))
    qtbot.mouseMove(view, QPoint(149, 123))
    qtbot.keyClick(view, Qt.Key.Key_Escape)
    assert adapter.current_rect == (40, 40, 40, 30)
    assert not owner.changes
    owner.pin_session.rects["smaller"] = (100, 90, 60, 40)
    view.set_base_pixmap(QPixmap(30, 25))
    adapter.source_changed("smaller")
    assert adapter.current_rect == (100, 90, 60, 40)
    assert not owner.changes


def test_rect_commit_rounds_source_pixels_without_clamping():
    assert integer_rect((5.4, -8.6, 10.8, 20.1)) == (5, -9, 11, 21)
    assert integer_rect((2, 3, -5, -8)) == (-3, -5, 5, 8)
    assert integer_rect((2, 3, 0, 0)) == (2, 3, 1, 1)
    with pytest.raises(ValueError, match="finite"):
        integer_rect((float("nan"), 3, 5, 8))


def test_shift_redraw_works_inside_existing_rectangle(qtbot, roi):
    owner, view, adapter, _scroll = roi
    qtbot.mousePress(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier, pos=QPoint(100, 100))
    qtbot.mouseMove(view, QPoint(130, 120))
    qtbot.mouseRelease(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier, pos=QPoint(130, 120))
    assert adapter.current_rect == (50, 50, 15, 10)
    assert owner.changes == [(50, 50, 15, 10)]


def test_full_image_has_no_roi_handles_and_preserves_per_image_rect(roi):
    owner, _view, adapter, _scroll = roi
    owner.panel.apply_to_full_image_chk.setChecked(True)
    assert adapter._hit(QPoint(120, 110)) is None
    assert adapter._widget_rect().width() == 1000
    assert adapter._widget_rect().height() == 700
    assert adapter.current_rect == (40, 40, 40, 30)
    owner.panel.apply_to_full_image_chk.setChecked(False)
    assert adapter._hit(QPoint(120, 110)) == "move"
    assert not owner.changes


def test_source_loading_hides_rect_and_new_tool_cursor_survives(qtbot, roi):
    _owner, view, adapter, _scroll = roi
    # Hover delivery must not depend on another test window owning the OS cursor.
    point = QPointF(120, 110)
    QApplication.sendEvent(view, QMouseEvent(QEvent.Type.MouseMove, point,
        QPointF(view.mapToGlobal(point.toPoint())), Qt.MouseButton.NoButton,
        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
    assert view._input_cursor_override == Qt.CursorShape.SizeAllCursor
    view.set_custom_cursor(Qt.CursorShape.CrossCursor)
    adapter.pause_for_source()
    assert adapter.overlay.isHidden()
    assert view._input_cursor_override is None
    assert view._tool_cursor_shape == Qt.CursorShape.CrossCursor
    adapter.source_changed("two")
    assert not adapter.overlay.isHidden()
    assert adapter.current_rect == (40, 40, 40, 30)


def test_create_tool_receives_ordinary_gesture_inside_trial_roi(qtbot, roi):
    from screen_selector.shared.enums import InteractionMode
    owner, view, adapter, _scroll = roi
    owner.panel.mw.canvas_controller.get_mode = lambda: InteractionMode.CREATE
    ordinary_presses = []
    view.mouse_press_signal.connect(lambda event: ordinary_presses.append(event))
    qtbot.mousePress(view, Qt.MouseButton.LeftButton, pos=QPoint(120, 110))
    qtbot.mouseMove(view, QPoint(146, 122))
    qtbot.mouseRelease(view, Qt.MouseButton.LeftButton, pos=QPoint(146, 122))
    assert len(ordinary_presses) == 1
    assert not owner.changes
    assert adapter.current_rect == (40, 40, 40, 30)
