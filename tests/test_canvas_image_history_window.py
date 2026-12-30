"""Image history arrows in the real Selector window with Capture frames."""

import itertools

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import QWidget

from screen_selector.selector.application.canvas.source_identity import source_properties
from screen_selector.selector.domain.models import ScreenElement


def test_agent_result_on_the_learning_tab_keeps_its_image_after_the_presentation(
        qtbot, monkeypatch, tmp_path):
    """The reported defect: the image the agent worked with went back after it finished."""
    from ai_agent.ui.selector_action_navigation import SelectorActionNavigation
    from screen_selector.selector.domain.image_source import CanvasImageSource
    from tests.test_image_edit_agent import _window

    window = _window(qtbot, monkeypatch, tmp_path)
    try:
        canvas, capture, tabs = window.canvas_controller, window.screen_capture_widget, window.capture_tabs
        ticks = itertools.count()  # the user looked at the frame long enough
        window.canvas_image_history._clock = lambda: next(ticks) * 5.0
        shot = QImage(320, 200, QImage.Format.Format_RGB32)
        shot.fill(QColor("#e6e6e6"))
        assert capture.add_captured_frame(QPixmap.fromImage(shot))
        qtbot.waitUntil(lambda: canvas.image_source is not None and bool(canvas.image_source.frame_ref),
                        timeout=10000)
        frame_ref = canvas.image_source.frame_ref
        learning = window.learning_workspace
        sample = QImage(200, 120, QImage.Format.Format_RGB32)
        sample.fill(QColor("#4080c0"))
        # Entering the tab opens the latest dataset sample (no dataset is built here).
        monkeypatch.setattr(learning, "_open_latest_dataset_sample_if_available",
                            lambda: canvas.set_image_source(CanvasImageSource.from_qimage(
                                sample, source_ref="dataset/sample.png")))
        user_page = tabs.currentWidget()
        assert user_page is not learning.learning_page
        restores = []
        navigation = SelectorActionNavigation(window.cv_panel_widget)
        target = learning.learning_page.findChildren(QWidget)[0]
        assert navigation.reveal(target, current=lambda: True, remember=restores.append)
        assert tabs.currentWidget() is learning.learning_page
        assert canvas.image_source.source_ref == "dataset/sample.png"  # the agent works on it
        for restore in reversed(restores):  # the presentation ends
            restore()
        assert canvas.image_source.source_ref == "dataset/sample.png"
        assert tabs.currentWidget() is learning.learning_page
        # The arrows lead back to the frame shown before.
        assert window.canvas_image_history.step("primary", -1) is True
        qtbot.waitUntil(lambda: canvas.image_source.frame_ref == frame_ref, timeout=10000)
    finally:
        window.close()


def test_history_restores_source_without_reapplying_histogram_levels(qtbot, monkeypatch, tmp_path):
    from tests.test_image_edit_agent import _window

    window = _window(qtbot, monkeypatch, tmp_path)
    try:
        history = window.canvas_image_history
        canvas = window.canvas_controller
        presentations = window.canvas_presentation_controller
        ticks = itertools.count()
        history._clock = lambda: next(ticks) * 5.0

        def add_frame(color):
            previous = getattr(canvas.image_source, "frame_ref", None)
            image = QImage(320, 200, QImage.Format.Format_RGB32)
            image.fill(QColor(color))
            assert window.screen_capture_widget.add_captured_frame(QPixmap.fromImage(image))
            qtbot.waitUntil(lambda: canvas.image_source is not None
                            and canvas.image_source.frame_ref != previous, timeout=10000)
            return canvas.image_source.frame_ref

        first = add_frame("#4080c0")
        channels = window.image_analysis_widget.histogram_widget.channel_combo
        channels.setCurrentIndex(channels.findData("gray"))
        qtbot.waitUntil(lambda: presentations.assignment("primary") != "source")
        assert presentations.assign("primary", "source").ok
        assert channels.currentData() == "rgb"
        ids = {spec.presentation_id for spec in presentations.specs()}
        second = add_frame("#c08040")
        primary = history.history("primary")
        count = len(primary.entries)
        for direction, ref in ((-1, first), (1, second), (-1, first)):
            assert history.step("primary", direction)
            qtbot.waitUntil(lambda: canvas.image_source.frame_ref == ref, timeout=10000)
            assert primary.current.display.image_key == ref
            assert presentations.assignment("primary") == "source"
            assert {spec.presentation_id for spec in presentations.specs()} == ids
            assert len(primary.entries) == count
    finally:
        window.close()


def test_real_selector_window_returns_to_frames_per_pane(qtbot, monkeypatch, tmp_path):
    from tests.test_image_edit_agent import _window

    window = _window(qtbot, monkeypatch, tmp_path)
    try:
        canvas, capture = window.canvas_controller, window.screen_capture_widget
        history = window.canvas_image_history
        # Every observation stays on screen long enough to be kept.
        ticks = itertools.count()
        history._clock = lambda: next(ticks) * 5.0

        def shown(ref):
            qtbot.waitUntil(lambda: canvas.image_source is not None
                            and canvas.image_source.frame_ref == ref, timeout=10000)

        refs = []
        for color in ("#e6e6e6", "#d2d2e6", "#e6d2d2"):
            previous = getattr(canvas.image_source, "frame_ref", None)
            shot = QImage(320, 200, QImage.Format.Format_RGB32)
            shot.fill(QColor(color))
            assert capture.add_captured_frame(QPixmap.fromImage(shot))
            qtbot.waitUntil(lambda: canvas.image_source is not None
                            and canvas.image_source.frame_ref != previous, timeout=10000)
            refs.append(str(canvas.image_source.frame_ref))

        # The agent seeks the first frame and marks it up, then moves on.
        capture.go_to_frame(0)
        shown(refs[0])
        canvas.create_element(ScreenElement(20, 20, 120, 90, name="panel",
                                            properties=source_properties(canvas)))
        capture.go_to_frame(2)
        shown(refs[2])

        primary = history.history("primary")
        assert [entry.display.image_key for entry in primary.entries][-3:] == [refs[2], refs[0], refs[2]]
        assert [entry.acted for entry in primary.entries][-3:] == [False, True, False]

        pane = window.canvas_workspace.pane("primary")
        bar = history.bar("primary")
        assert pane.navigation_widget is bar and bar.isVisibleTo(window)
        assert bar.parentWidget() is pane.top_row and pane.top_row.isVisibleTo(window)
        assert bar.history_button.text() == f"{len(primary.entries)}/{len(primary.entries)}"

        # The bold arrow skips to the frame with markup, the thin one steps back.
        qtbot.mouseClick(bar.jump_back_button, Qt.MouseButton.LeftButton)
        shown(refs[0])
        qtbot.waitUntil(lambda: primary.current.display.image_key == refs[0] and primary.current.acted)
        count = len(primary.entries)
        qtbot.mouseClick(bar.step_forward_button, Qt.MouseButton.LeftButton)
        shown(refs[2])
        qtbot.waitUntil(lambda: primary.cursor == count - 1)
        assert len(primary.entries) == count  # navigation adds nothing

        rows = history.menu_rows("primary")
        assert rows[0].current and rows[1].acted and rows[0].icon is not None

        # A second area gets its own arrows and its own history.
        result = window.canvas_workspace.set_layout(window.canvas_workspace.SPLIT_VERTICAL_LAYOUT)
        assert result.ok
        second = next(p for p in window.canvas_workspace.panes() if p.pane_id != "primary")
        second_history = history.history(second.pane_id)
        assert second.navigation_widget is history.bar(second.pane_id)
        assert [entry.display.image_key for entry in second_history.entries] == [refs[2]]
        assert second.header.isVisibleTo(window) and pane.header.isVisibleTo(window)
        assert history.bar(second.pane_id).parentWidget() is second.top_row
    finally:
        window.close()
