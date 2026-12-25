"""Focused playback phase and pause checks without CV workers or audio."""
from types import SimpleNamespace
from contextlib import contextmanager

import numpy as np
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QComboBox, QPushButton, QWidget

from screen_selector.cv.panel.constants import MODE_KEY_ROLE
from screen_selector.cv.practice.demo_playback import DemoPlayback


class Jobs(QObject):
    completed = Signal(object, object, object)

    def __init__(self):
        super().__init__()
        self.is_running = False
        self.active_request = None
        self.cancellations = 0

    def cancel(self, _reason):
        self.cancellations += 1
        self.is_running = False


class Panel(QWidget):
    def __init__(self):
        super().__init__()
        self.mode_box = QComboBox(self)
        self.mode_box.addItem("other")
        self.mode_box.setItemData(0, "other", MODE_KEY_ROLE)
        self.mode_box.addItem("single")
        self.mode_box.setItemData(1, "single_method", MODE_KEY_ROLE)
        self.apply_now_btn = QPushButton(self)
        self.param_btn = QPushButton(self)
        self.parameters = []
        self.method_params_editor = SimpleNamespace(
            parameter_widget=lambda _name: self.param_btn,
            update_params=self.parameters.append)
        self.context_ports = SimpleNamespace(jobs=Jobs())
        self.last_mask = np.zeros((2, 2), dtype=np.uint8)
        self.applies = 0
        self.receipt = SimpleNamespace(method_id="Edges")

    def apply(self):
        self.applies += 1
        jobs = self.context_ports.jobs
        jobs.active_request = object()
        jobs.is_running = True

    def current_result_receipt(self):
        return self.receipt


class Cursor:
    def __init__(self):
        self.points = []
        self.pulses = 0
        self.keys = []
        self.stops = 0
        self.pauses = 0
        self.resumes = 0
        self.timing = None
        self.intents = []
        self._intent = None

    @contextmanager
    def intent(self, kind, **options):
        self._intent = {"kind": kind, **options}
        self.intents.append(self._intent)
        try:
            yield
        finally:
            self._intent = None

    def point(self, _resolve, duration, *, reduced_motion, adaptive=True):
        assert self._intent is not None  # Forecast exists before pointer travel.
        self.points.append((duration, adaptive))
        return duration

    def click_pulse(self):
        self.pulses += 1

    def key_pulse(self, text):
        self.keys.append(text)

    def stop(self):
        self.stops += 1

    def pause(self):
        self.pauses += 1

    def resume(self):
        self.resumes += 1


def playback(qtbot, action):
    panel = Panel()
    qtbot.addWidget(panel)
    panel.show()
    cursor = Cursor()
    exercise = SimpleNamespace(initial_params=(), changed_params=(), method_id="Edges")
    player = DemoPlayback(panel, exercise, cursor, lambda _target: None, panel)
    player.steps = ((action, None),)
    return player, panel, cursor


def advance(player):
    player.timer.stop()
    player._advance_phase()


def test_click_has_travel_pre_action_and_feedback_barrier(qtbot):
    player, panel, cursor = playback(qtbot, "mode")
    changes = []
    panel.mode_box.currentIndexChanged.connect(changes.append)
    player.play()
    assert player._phase == "travel" and player.timer.isActive()
    assert panel.mode_box.currentIndex() == 0
    player.pause()
    travel_remaining = player._phase_remaining_ms
    player.play()
    assert cursor.points[-1] == (travel_remaining, False)
    assert cursor.intents[0] == cursor.intents[1]
    assert cursor.intents[0]["identity"] == ("practice", 0)
    assert player.timer.remainingTime() <= travel_remaining + 20
    assert cursor.pauses == cursor.resumes == 1
    advance(player)
    assert player._phase == "before_action" and panel.mode_box.currentIndex() == 0
    assert player.timer.interval() == player._ms(player._timing().before_click)
    advance(player)
    assert player._phase == "feedback" and panel.mode_box.currentIndex() == 1
    assert cursor.pulses == 1 and changes == [1]
    assert player.index == 0 and not player._step_action_done
    player.pause()
    remaining = player._phase_remaining_ms
    assert player.state == "paused" and remaining > 0 and not player.timer.isActive()
    player.play()
    assert player.timer.isActive() and player.timer.remainingTime() <= remaining + 20
    assert cursor.pauses == cursor.resumes == 2
    assert cursor.pulses == 1 and changes == [1]
    advance(player)
    assert player.state == "complete" and player.index == 1
    player.close()


def test_job_completes_while_paused_without_repeating_apply(qtbot):
    player, panel, cursor = playback(qtbot, "calculate")
    player.play()
    advance(player)
    advance(player)
    assert panel.applies == 1 and cursor.pulses == 1
    assert player.pending is panel.context_ports.jobs.active_request
    player.pause()
    panel.context_ports.jobs.is_running = False
    panel.context_ports.jobs.completed.emit(
        player.pending, object(), SimpleNamespace(accepted=True))
    assert player.state == "paused" and player._phase == "feedback"
    assert not player.timer.isActive() and player.index == 0
    player.play()
    assert panel.applies == 1 and player.timer.isActive()
    advance(player)
    assert player.state == "complete" and len(player.results) == 1
    player.close()


def test_parameter_uses_key_feedback_without_synthetic_input(qtbot):
    player, panel, cursor = playback(qtbot, "mode")
    player.steps = (("parameter", ("threshold1", 42)),)
    player.play()
    advance(player)
    advance(player)
    assert panel.parameters == [{"threshold1": 42}]
    assert cursor.pulses == 1 and cursor.keys == ["42"]
    timing = player._timing()
    expected = max(timing.click_pulse, timing.key_hold + timing.key_feedback)
    assert player.timer.interval() == player._ms(expected)
    advance(player)
    assert player.state == "complete" and panel.parameters == [{"threshold1": 42}]
    player.close()
