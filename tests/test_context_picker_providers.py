"""Owner candidates never become work selection and reject stale captures."""

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton, QVBoxLayout, QWidget

from ui_common.context_picker.contracts import Observation, Rect, TargetRef
from ui_common.context_picker.picker import ContextPicker
from ui_common.context_picker.providers import OwnerCandidate


class Provider:
    def __init__(self, button):
        self.button = button
        self.generation = 0
        self.fail_second = False
        self.captures = []

    def current_targets(self, surface_id):
        generation = self.generation
        origin = self.button.mapToGlobal(QPoint())
        bounds = QRect(origin, self.button.size())
        result = []
        for number in (1, 2):
            target = TargetRef("domain", "selector", f"element:object-{number}", project_id="project")

            def capture(target=target, number=number):
                if generation != self.generation or (number == 2 and self.fail_second):
                    raise ValueError("Owner changed")
                self.captures.append(number)
                return Observation(uuid4().hex, target, surface_id, datetime.now(timezone.utc).isoformat(),
                                   f"Object {number}", Rect(bounds.x(), bounds.y(), bounds.width(), bounds.height()),
                                   level="domain")

            result.append(OwnerCandidate(f"{surface_id}:canvas:{target.key}", surface_id,
                                         f"Object {number}", bounds, target, capture))
        return tuple(result)

    def targets_at(self, point, surface_id, widget):
        return self.current_targets(surface_id) if widget is self.button else ()


def setup_picker(qtbot):
    window = QWidget()
    window.resize(620, 460)
    layout = QVBoxLayout(window)
    button = QPushButton("Work action")
    layout.addWidget(button)
    layout.addStretch()
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    picker = ContextPicker(window)
    picker.register_surface(window, "selector:test")
    provider = Provider(button)
    picker.register_provider(window, provider)
    return window, button, picker, provider


def test_overlap_list_selects_owner_snapshot_without_work_action(qtbot):
    window, button, picker, provider = setup_picker(qtbot)
    clicks = []
    button.clicked.connect(lambda: clicks.append(True))
    assert picker.start(primary_surface=window)
    QTest.mouseClick(button, Qt.MouseButton.RightButton)
    combo = picker._panel.candidates
    qtbot.waitUntil(lambda: combo.view().isVisible())
    original = tuple(item.identity for item in picker._candidates)
    # Physical travel over other controls must not replace the opened list.
    for point in (QPoint(50, 100), QPoint(100, 200), QPoint(180, 280)):
        QTest.mouseMove(window, point)
        picker._poll_hover()
        assert tuple(item.identity for item in picker._candidates) == original
    row = combo.model().index(1, 0)
    QTest.mouseClick(combo.view().viewport(), Qt.MouseButton.LeftButton,
                     pos=combo.view().visualRect(row).center())
    assert combo.currentIndex() == 1
    QTest.mouseClick(picker._panel.toggle_button, Qt.MouseButton.LeftButton)
    assert len(picker.observations) == 1
    assert picker.observations[0].target.key == "element:object-2"
    assert provider.captures == [2]
    assert clicks == []
    picker.finish()


def test_stale_owner_capture_preserves_previous_snapshots(qtbot):
    window, button, picker, provider = setup_picker(qtbot)
    assert picker.start()
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    captured = picker.observations
    assert len(captured) == 1
    QTest.keyClick(picker._panel.candidates, Qt.Key.Key_Down)
    provider.fail_second = True
    with qtbot.waitSignal(picker.capture_failed):
        QTest.mouseClick(picker._panel.toggle_button, Qt.MouseButton.LeftButton)
    assert picker.observations == captured
    picker.cancel()


def test_current_selection_is_bounded_atomic_and_gesture_guarded(qtbot):
    window, _button, picker, provider = setup_picker(qtbot)
    assert picker.has_provider(window)
    with pytest.raises(ValueError, match="limit"):
        picker.capture_current(window, max_observations=1)
    assert provider.captures == []
    ready = [False]
    picker.register_surface(window, "selector:test", can_start=lambda: ready[0])
    with pytest.raises(ValueError, match="gesture"):
        picker.capture_current(window)
    assert provider.captures == []
    ready[0] = True
    snapshots = picker.capture_current(window)
    assert [item.target.key for item in snapshots] == ["element:object-1", "element:object-2"]
    assert picker.state == "idle" and picker.observations == ()
    provider.fail_second = True
    with pytest.raises(ValueError, match="Owner changed"):
        picker.capture_current(window)
    assert picker.observations == ()


def test_owner_cannot_return_another_target_or_surface(qtbot):
    window, _button, picker, provider = setup_picker(qtbot)
    candidate = provider.current_targets("selector:test")[0]
    mismatched = OwnerCandidate(candidate.identity, "other-window", candidate.label,
                                candidate.rect, candidate.target, candidate.capture)
    with pytest.raises(ValueError, match="changed"):
        mismatched.snapshot()
    original = provider.current_targets
    provider.current_targets = lambda _: original("other-window")
    with pytest.raises(ValueError, match="Invalid owner"):
        picker.capture_current(window)
