from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPoint, QPointF, QRect, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QPushButton, QScrollArea, QScrollBar, QWidget
from shiboken6 import isValid

from application_test_lab.guided_tour.overlay import TourCursor, TourOverlay
from application_test_lab.guided_tour.scenario import load
from application_test_lab.guided_tour.steps_canvas import CanvasSteps
from ui_common.demo_timing import DemoTiming
from application_test_lab.guided_tour.visibility import clipped_rect, input_point, reveal_together
from application_test_lab.guided_tour.clock import ActiveClock


class Probe(CanvasSteps):
    timing = DemoTiming()
    parameters = {'reduced_motion': True}
    cancel_requested = False

    def __init__(self):
        self.now = 0.
        self.clock = ActiveClock(lambda: self.now)

    def _settle(self, seconds):
        deadline = self.clock.elapsed() + seconds
        return lambda: self.clock.elapsed() >= deadline, 'hold', deadline + 5


def _drain(flow, probe):
    """Poll the same yielded condition across simulated presentation turns."""
    for request in flow:
        if isinstance(request, tuple):
            while not request[0]():
                probe.now += .04
                yield None
        else:
            yield request


def test_stretched_checkbox_targets_clickable_indicator_and_label(qtbot):
    host = QWidget()
    host.resize(900, 120)
    qtbot.addWidget(host)
    checkbox = QCheckBox("Allow upload", host)
    checkbox.setGeometry(20, 20, 850, 40)
    host.show()
    QApplication.processEvents()
    point = input_point(checkbox, host)
    assert point.x() < checkbox.width() // 2
    QTest.mouseClick(checkbox, Qt.MouseButton.LeftButton, pos=point)
    assert checkbox.isChecked()


def test_reveal_waits_for_pending_window_layout_without_clicking_hidden_target(qtbot):
    from application_test_lab.guided_tour.visibility import reveal_target
    host=QWidget();host.resize(500,200)
    qtbot.addWidget(host)
    button=QPushButton('Mode',host);button.setGeometry(600,20,100,30)
    host.show()
    QApplication.processEvents()
    tour=SimpleNamespace(host=host,panel_focus=None,timing=DemoTiming(),
        overlay=SimpleNamespace(avoid=lambda rectangle:None),_settle=lambda seconds:('settle',seconds))
    flow=reveal_target(tour,button)
    assert next(flow)[0]=='settle'
    # The posted layout makes the same control accessible on the next turn.
    button.move(350,20)
    assert list(flow)==[]
    assert host.rect().contains(button.geometry())


def test_new_target_stays_clear_even_when_old_cursor_has_no_free_space(qtbot):
    host = QWidget()
    host.resize(860, 520)
    qtbot.addWidget(host)
    host.show()
    overlay = TourOverlay(host)
    step = load(chapter='video_import')['steps'][0]
    overlay.present(step, step['narration'])
    overlay.follow_cursor(QPointF(430, 170))
    target = QRect(12, 410, 836, 22)
    overlay.avoid(target)
    assert not overlay.geometry().intersects(target)
    assert host.rect().contains(overlay.geometry())


def test_collapsed_cv_group_opens_by_visible_heading_before_delivery_click(qtbot):
    from PySide6.QtWidgets import QVBoxLayout
    from screen_selector.cv.panel.panel_block import PanelBlock
    host = QWidget()
    host.resize(1280, 800)
    qtbot.addWidget(host)
    layout = QVBoxLayout(host)
    group = PanelBlock('Delivery', parent=host)
    body = QVBoxLayout()
    button = QPushButton('Code')
    body.addWidget(button)
    group.setContentLayout(body)
    layout.addWidget(group)
    group.set_display_mode('collapsed')
    host.show()
    QApplication.processEvents()
    assert not button.isVisible()
    probe = Probe()
    probe.host = host
    probe.overlay, probe.cursor = TourOverlay(host), TourCursor(host)
    clicked = []
    button.clicked.connect(lambda: clicked.append(True))
    try:
        for _ in _drain(probe._click_widget(button), probe):
            QApplication.processEvents()
        assert group.display_mode() == 'open'
        assert clicked == [True]
    finally:
        probe.cursor.stop()
        probe.overlay.dispose()


def test_nested_dock_scrolls_before_click_and_never_uses_hidden_center(qtbot):
    host = QWidget(); host.resize(1280, 720); qtbot.addWidget(host)
    outer = QScrollArea(host); outer.setGeometry(20, 20, 700, 620)
    outer_content = QWidget(); outer_content.resize(1100, 1500); outer.setWidget(outer_content)
    inner = QScrollArea(outer_content); inner.setGeometry(540, 900, 440, 280)
    content = QWidget(); content.resize(900, 1500); inner.setWidget(content)
    button = QPushButton('Destination', content); button.setGeometry(710, 1300, 150, 40)
    host.show(); QApplication.processEvents()
    assert button.isVisible() and clipped_rect(button, host).isEmpty()
    probe = Probe(); probe.host = host
    probe.overlay = TourOverlay(host); probe.cursor = TourCursor(host)
    probe.cursor.position_changed.connect(probe.overlay.follow_cursor)
    step = load(chapter='canvas_project')['steps'][1]
    probe.overlay.present(step, step['narration'])
    clicked = []
    button.clicked.connect(lambda: clicked.append(input_point(button, host)))
    positions = []
    try:
        for _ in _drain(probe._click_widget(button), probe):
            QApplication.processEvents()
            positions.append(tuple(bar.value() for area in (outer, inner)
                                   for bar in (area.horizontalScrollBar(), area.verticalScrollBar())))
        assert len(set(positions)) > 20
        assert len(clicked) == 1
        assert all(value > 0 for value in positions[-1])
        point = clicked[0]
        assert clipped_rect(button, host).contains(point)
        assert button.mapTo(host, point) == probe.cursor.target_rect.center()
    finally:
        probe.cursor.stop(); probe.overlay.dispose()


def test_unscrollable_clipped_control_is_rejected_before_input(qtbot):
    host = QWidget(); host.resize(1280, 720); qtbot.addWidget(host)
    block = QWidget(host); block.setGeometry(20, 20, 200, 100)
    button = QPushButton('Outside', block); button.setGeometry(20, 300, 150, 40)
    host.show(); QApplication.processEvents()
    assert button.isVisible()
    with pytest.raises(RuntimeError, match='видимой области'):
        input_point(button, host)


def test_top_control_in_tall_inner_viewport_is_revealed_in_short_outer_dock(qtbot):
    host = QWidget()
    host.resize(760, 400)
    qtbot.addWidget(host)
    outer = QScrollArea(host)
    outer.setGeometry(10, 10, 730, 350)
    outer_content = QWidget()
    outer_content.resize(700, 1700)
    outer.setWidget(outer_content)
    inner = QScrollArea(outer_content)
    inner.setGeometry(0, 319, 680, 600)
    content = QWidget()
    content.resize(650, 786)
    inner.setWidget(content)
    button = QPushButton('Expand graph', content)
    button.setGeometry(300, 94, 140, 28)
    host.show()
    QApplication.processEvents()
    outer.verticalScrollBar().setValue(446)
    assert clipped_rect(button, host).isEmpty()
    probe = Probe()
    probe.host = host
    probe.overlay, probe.cursor = TourOverlay(host), TourCursor(host)
    probe.overlay.set_hints_enabled(False)
    clicked = []
    button.clicked.connect(lambda: clicked.append(clipped_rect(button, host)))
    try:
        for _ in _drain(probe._click_widget(button), probe):
            QApplication.processEvents()
        assert clicked == [button.rect()]
        assert inner.verticalScrollBar().value() == 0
        assert outer.verticalScrollBar().value() < 446
    finally:
        probe.cursor.stop()
        probe.overlay.dispose()


@pytest.mark.parametrize('outer_height', (620, 568))
def test_selected_heading_and_preview_stay_visible_across_nested_scrolls(qtbot, outer_height):
    host = QWidget()
    host.resize(760, 720)
    qtbot.addWidget(host)
    outer = QScrollArea(host)
    outer.setGeometry(10, 10, 730, outer_height)
    content = QWidget()
    content.resize(700, 1700)
    outer.setWidget(content)
    stage = QScrollArea(content)
    stage.setGeometry(0, 319, 350, 600)
    steps = QWidget()
    steps.resize(320, 649)
    stage.setWidget(steps)
    heading = QPushButton('Selected operation', steps)
    heading.setGeometry(10, 600, 250, 24)
    combo = QPushButton('Preview selection', content)
    combo.setGeometry(400, 340, 220, 24)
    preview = QWidget(content)
    preview.setGeometry(400, 384, 220, 200)
    host.show()
    QApplication.processEvents()
    outer.verticalScrollBar().setValue(600)
    assert clipped_rect(combo, host).isEmpty()
    probe = Probe()
    probe.host = host
    probe.overlay, probe.cursor = TourOverlay(host), TourCursor(host)
    try:
        for _ in _drain(reveal_together(probe, (heading, combo, preview)), probe):
            QApplication.processEvents()
        assert stage.verticalScrollBar().value() > 0
        assert outer.verticalScrollBar().value() < 600
        assert all(clipped_rect(widget, host) == widget.rect() for widget in (heading, combo, preview))
    finally:
        probe.cursor.stop()
        probe.overlay.dispose()


def test_joint_frame_temporarily_grows_dock_to_fit_both_controls(qtbot):
    from PySide6.QtWidgets import QDockWidget, QMainWindow
    from application_test_lab.guided_tour.panel_focus import CapturePanelFocus

    host = QMainWindow()
    host.resize(1280, 900)
    qtbot.addWidget(host)
    canvas = QWidget()
    canvas.setMinimumHeight(150)
    host.setCentralWidget(canvas)
    dock = QDockWidget('Processing', host)
    area = QScrollArea(dock)
    content = QWidget()
    content.resize(800, 1700)
    area.setWidget(content)
    dock.setWidget(area)
    host.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, dock)
    host.capture_dock = dock
    first, last = QPushButton('Preview', content), QPushButton('Selected step', content)
    first.setGeometry(450, 319, 220, 24)
    last.setGeometry(10, 850, 250, 24)
    host.show()
    host.resizeDocks([dock], [180], Qt.Orientation.Vertical)
    QApplication.processEvents()
    original_height = dock.height()
    probe = Probe()
    probe.host = host
    probe.overlay, probe.cursor = TourOverlay(host), TourCursor(host)
    probe.panel_focus = CapturePanelFocus(host, probe._settle)
    try:
        for _ in _drain(probe.panel_focus.focus(first), probe):
            QApplication.processEvents()
        initial_frame_height = dock.height()
        for _ in _drain(reveal_together(probe, (first, last)), probe):
            QApplication.processEvents()
        assert dock.height() > initial_frame_height
        assert all(clipped_rect(widget, host) == widget.rect() for widget in (first, last))
        probe.panel_focus.close()
        QApplication.processEvents()
        assert abs(dock.height() - original_height) <= 2
    finally:
        probe.panel_focus.close()
        probe.cursor.stop()
        probe.overlay.dispose()


def test_joint_frame_rejects_controls_that_cannot_fit_together(qtbot):
    host = QWidget()
    host.resize(500, 300)
    qtbot.addWidget(host)
    area = QScrollArea(host)
    area.setGeometry(10, 10, 480, 280)
    content = QWidget()
    content.resize(440, 1000)
    area.setWidget(content)
    first, last = QPushButton('First', content), QPushButton('Last', content)
    first.setGeometry(10, 10, 150, 24)
    last.setGeometry(10, 900, 150, 24)
    host.show()
    QApplication.processEvents()
    probe = Probe()
    probe.host = host
    probe.overlay, probe.cursor = TourOverlay(host), TourCursor(host)
    try:
        with pytest.raises(RuntimeError, match='не помещаются вместе'):
            for _ in _drain(reveal_together(probe, (first, last)), probe):
                QApplication.processEvents()
    finally:
        probe.cursor.stop()
        probe.overlay.dispose()


def test_target_reflow_during_scroll_is_revealed_before_click(qtbot):
    host = QWidget()
    host.resize(700, 400)
    qtbot.addWidget(host)
    area = QScrollArea(host)
    area.setGeometry(10, 10, 680, 380)
    content = QWidget()
    content.resize(640, 1600)
    button = QPushButton('Reflowing control', content)
    button.setGeometry(20, 500, 180, 40)
    area.setWidget(content)
    host.show()
    QApplication.processEvents()
    reflowed = []

    def reflow(value):
        if value and not reflowed:
            reflowed.append(True)
            button.move(20, 1000)

    area.verticalScrollBar().valueChanged.connect(reflow)
    probe = Probe()
    probe.host = host
    probe.overlay, probe.cursor = TourOverlay(host), TourCursor(host)
    probe.overlay.set_hints_enabled(False)
    clicked = []
    button.clicked.connect(lambda: clicked.append(clipped_rect(button, host)))
    try:
        for _ in _drain(probe._click_widget(button), probe):
            QApplication.processEvents()
        assert reflowed == [True]
        assert clicked == [button.rect()]
    finally:
        probe.cursor.stop()
        probe.overlay.dispose()


def test_scroll_target_survives_native_scrollbar_replacement(qtbot):
    host = QWidget()
    host.resize(700, 400)
    qtbot.addWidget(host)
    area = QScrollArea(host)
    area.setGeometry(10, 10, 680, 380)
    content = QWidget()
    content.resize(640, 1600)
    button = QPushButton('Control on the newly laid out tab', content)
    button.setGeometry(20, 1000, 180, 40)
    area.setWidget(content)
    host.show()
    QApplication.processEvents()
    old_bar = area.verticalScrollBar()
    replaced = []

    def replace_on_next_turn(value):
        if value and not replaced:
            replaced.append(True)
            QTimer.singleShot(0, lambda: area.setVerticalScrollBar(QScrollBar(Qt.Orientation.Vertical, area)))

    old_bar.valueChanged.connect(replace_on_next_turn)
    probe = Probe()
    probe.host = host
    probe.overlay, probe.cursor = TourOverlay(host), TourCursor(host)
    probe.overlay.set_hints_enabled(False)
    clicked = []
    button.clicked.connect(lambda: clicked.append(clipped_rect(button, host)))
    try:
        for _ in _drain(probe._click_widget(button), probe):
            QApplication.processEvents()
        assert replaced == [True] and not isValid(old_bar)
        assert area.verticalScrollBar().value() > 600
        assert clicked == [button.rect()]
    finally:
        probe.cursor.stop()
        probe.overlay.dispose()


def test_opaque_cover_is_not_mistaken_for_visible_target(qtbot):
    host = QWidget(); host.resize(500, 300); qtbot.addWidget(host)
    button = QPushButton('Covered', host); button.setGeometry(20, 20, 150, 40)
    cover = QWidget(host); cover.setGeometry(button.geometry()); cover.raise_()
    host.show(); QApplication.processEvents()
    with pytest.raises(RuntimeError, match='перекрыта'):
        input_point(button, host)


def test_lower_panel_expands_scrolls_before_click_and_returns_space_to_canvas(qtbot):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QDockWidget, QMainWindow
    from application_test_lab.guided_tour.panel_focus import CapturePanelFocus

    host = QMainWindow()
    host.resize(1280, 900)
    qtbot.addWidget(host)
    canvas = QWidget(host)
    canvas.setMinimumHeight(150)
    host.setCentralWidget(canvas)
    dock = QDockWidget('Tools', host)
    dock.setMinimumHeight(100)
    area = QScrollArea(dock)
    content = QWidget()
    content.resize(800, 1800)
    button = QPushButton('Visible action', content)
    button.setGeometry(20, 1600, 180, 40)
    area.setWidget(content)
    dock.setWidget(area)
    host.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, dock)
    host.capture_dock = dock
    host.show()
    host.resizeDocks([dock], [220], Qt.Orientation.Vertical)
    QApplication.processEvents()
    original_height = dock.height()
    probe = Probe()
    probe.host = host
    probe.overlay, probe.cursor = TourOverlay(host), TourCursor(host)
    probe.overlay.set_hints_enabled(False)
    probe.panel_focus = CapturePanelFocus(host, probe._settle)
    clicked = []
    button.clicked.connect(lambda: clicked.append(clipped_rect(button, host)))
    try:
        heights = []
        for _ in _drain(probe._click_widget(button), probe):
            QApplication.processEvents()
            heights.append(dock.height())
        assert len(set(heights)) >= 8
        assert dock.height() > original_height + 100
        assert area.verticalScrollBar().value() > 0
        assert clicked == [button.rect()]
        for _ in _drain(probe.panel_focus.focus(canvas), probe):
            QApplication.processEvents()
        QApplication.processEvents()
        assert abs(dock.height() - original_height) <= 2
        # Cancellation during the next expansion still restores the dock.
        expansion = probe.panel_focus.focus(button)
        next(expansion)
        QApplication.processEvents()
        expansion.close()
        probe.panel_focus.close()
        QApplication.processEvents()
        assert abs(dock.height() - original_height) <= 2
    finally:
        probe.panel_focus.close()
        probe.cursor.stop()
        probe.overlay.dispose()


def test_cv_methods_source_stays_whole_while_lower_panel_resizes(qtbot):
    from PySide6.QtGui import QImage, QPixmap
    from PySide6.QtWidgets import QDockWidget, QMainWindow

    from application_test_lab.guided_tour.panel_focus import CapturePanelFocus, FullSourceFraming
    from screen_selector.selector.ui.canvas.widgets.canvas import CanvasWidgetView
    from screen_selector.selector.ui.zoom.zoom_manager import ZoomManager

    host = QMainWindow()
    host.resize(1280, 720)
    qtbot.addWidget(host)
    view = CanvasWidgetView()
    image = QImage(640, 360, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.white)
    view.set_base_pixmap(QPixmap.fromImage(image))
    area = QScrollArea(host)
    area.setWidgetResizable(False)
    area.setWidget(view)
    host.setCentralWidget(area)
    dock = QDockWidget('CV', host)
    dock.setMinimumHeight(100)
    tool_area = QScrollArea(dock)
    tool_content = QWidget()
    tool_content.resize(800, 1800)
    tool_area.setWidget(tool_content)
    dock.setWidget(tool_area)
    host.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, dock)
    host.capture_dock = dock
    host.active_scroll_area = area
    host.active_canvas_view = view
    zoom = ZoomManager()
    host.view_transform = SimpleNamespace(
        focus_canvas_bounds=lambda bounds: zoom.fit_bounds_to_viewport(view, area, bounds))
    host.show()
    host.resizeDocks([dock], [180], Qt.Orientation.Vertical)
    QApplication.processEvents()
    original_height = dock.height()

    probe = Probe()
    focus = CapturePanelFocus(host, probe._settle)
    framing = FullSourceFraming(
        SimpleNamespace(selector=host, scene=SimpleNamespace(view=view), panel_focus=focus),
        (640, 360))
    framing.fit()
    QApplication.processEvents()
    assert framing.visible()

    for _ in _drain(focus.focus(tool_area), probe):
        QApplication.processEvents()
    assert dock.height() > original_height + 100
    assert not framing.visible()
    for _ in _drain(focus.restore(), probe):
        QApplication.processEvents()
    framing.fit()
    framing.install()
    for _ in _drain(focus.focus(tool_area), probe):
        QApplication.processEvents()
        assert framing.visible()
    assert framing.visible()
    framing.close()
    assert focus.after_resize is None


def test_cv_source_framing_restores_prior_resize_callback_between_chapters():
    from application_test_lab.guided_tour.panel_focus import FullSourceFraming

    original = lambda: None
    focus = SimpleNamespace(after_resize=original)
    tour = SimpleNamespace(panel_focus=focus)
    for _ in range(2):
        framing = FullSourceFraming(tour, (640, 360))
        framing.install()
        assert focus.after_resize is framing.callback
        framing.close()
        assert focus.after_resize is original
