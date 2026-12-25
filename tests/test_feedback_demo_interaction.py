"""The narrated feedback picker must keep the real pointer and target aligned."""

from contextlib import nullcontext
from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtGui import QCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton, QWidget

from application_test_lab.feedback_demo.interaction import select_widget
from ui_common.context_picker.picker import ContextPicker


class _Presentation:
    def __init__(self, host):
        self.host = host
        self.ex = None
        self.timing = SimpleNamespace(before_click=0, click_hold=0, feedback=0)
        self.cursor = SimpleNamespace(click_pulse=lambda: None,
                                      intent=lambda *_args, **_options: nullcontext())

    def point(self, _widget):
        # A narrated pointer overlay does not itself update the OS cursor.
        yield "pointer-overlay-moved"

    def key(self, widget, key):
        QTest.keyClick(widget, key)
        yield "tab-released"

    def _settle(self, _seconds):
        return None


def test_tab_keeps_requested_parent_when_hover_poll_runs_during_gesture(qtbot):
    window = QWidget()
    window.resize(460, 230)
    container = QWidget(window)
    container.setGeometry(20, 20, 210, 120)
    target = QPushButton("Target", container)
    target.setGeometry(20, 20, 100, 32)
    other = QPushButton("Other", window)
    other.setGeometry(270, 35, 110, 32)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)

    picker = ContextPicker(window)
    picker.register_surface(window, "main")
    picker.register_component(target, "target", "Target control")
    picker.register_component(container, "target-parent", "Target parent")
    picker.register_component(other, "other", "Other control")
    clicks = []
    target.clicked.connect(lambda: clicks.append("activated"))
    assert picker.start()
    try:
        # A stale global cursor over the other control gives the poll a
        # one-candidate list; the requested parent needs two candidates.
        QTest.mouseMove(other, other.rect().center())
        picker._poll_hover()
        assert [candidate.key for candidate in picker._candidates] == ["other"]
        old_position = QCursor.pos()

        presentation = _Presentation(window)
        execution = SimpleNamespace(
            feedback_workspace=SimpleNamespace(picker=picker), presentation=presentation
        )
        presentation.ex = execution
        flow = select_widget(execution, target, key="target-parent")
        assert next(flow) == "pointer-overlay-moved"
        assert QCursor.pos() == old_position
        assert next(flow) == "tab-released"
        assert QCursor.pos() == target.mapToGlobal(target.rect().center())
        picker._poll_hover()  # The real 120 ms hover poll between yielded gestures.

        while True:
            try:
                next(flow)
            except StopIteration as completed:
                observation = completed.value
                break
        assert observation.target.key == "target-parent"
        assert picker.observations == (observation,)
        assert clicks == []
        assert picker.state == "selecting"
    finally:
        picker.cancel()
