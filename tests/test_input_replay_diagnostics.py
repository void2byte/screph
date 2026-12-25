"""Fake delayed cursor/ACK only; no native desktop, receiver or hardware."""
from contextlib import contextmanager, nullcontext
from types import SimpleNamespace

import pytest

from screph_input import observation_events as events
from screph_input.input_devices import relative_input as relative
from screph_input.input_devices.actions import InputActions
from screph_input.input_devices.errors import InputEmulationError


class DelayedDevice(relative.RelativeInputEmulator):
    def __init__(self, clock, multiplier):
        super().__init__()
        self.clock = clock
        self._replay_timeout_multiplier = multiplier
        self.cursor = (0, 0)
        self.commands = []
        self.mouse_presses = []
        self.transport = SimpleNamespace(ack_timeout_multiplier=3, last_exchange_diagnostic=None)
    def _check_cancelled(self):
        pass
    _checkpoint = _check_cancelled
    def _check_motion_pause(self):
        pass
    def get_cursor_position(self):
        return self.cursor
    def validate_target(self, *a):
        pass
    def _wait(self, seconds):
        self.clock[0] += seconds
    def _send_command(self, flag, *, x, y):
        self.commands.append((flag, x, y))
        self.clock[0] += .045
        self.cursor = (self.cursor[0] + x, self.cursor[1] + y)
        self.transport.last_exchange_diagnostic = dict(command=flag, multiplier=3,
            timeout_ms=1500, ack_confirmed=True, elapsed_ms=45)
    def move_to(self, *a):
        self._send_movement_commands([(3, 0, 4)] * 148, (0, 0))
    def mouse_down(self, button):
        self.mouse_presses.append(button)


def fake_clock(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(relative, 'time', SimpleNamespace(perf_counter=lambda: clock[0]))
    return clock


def test_factor_three_extends_finite_budget_without_replaying_commands(monkeypatch):
    clock = fake_clock(monkeypatch)
    first = DelayedDevice(clock, 2)
    with pytest.raises(InputEmulationError, match='replay deadline'):
        first.move_to()
    failed = first.last_movement_diagnostic
    assert failed['budget_s'] == pytest.approx(5.828)
    assert failed['elapsed_s'] >= failed['budget_s']
    assert failed['reports_attempted'] == failed['reports_acknowledged'] < 148
    clock[0] = 0
    second = DelayedDevice(clock, 3)
    second.move_to()
    assert second.last_movement_diagnostic['budget_s'] == pytest.approx(8.742)
    assert second.last_movement_diagnostic['status'] == 'replayed'
    assert second.commands[:len(first.commands)] == first.commands
    assert len(second.commands) == 148 and second.cursor == (444, 0)


def test_failed_move_persists_actual_metrics_without_mouse_down(monkeypatch):
    clock = fake_clock(monkeypatch)
    device = DelayedDevice(clock, 2)
    emitted = []
    observation = events.ActionObservation(SimpleNamespace(
        producer_created_at=123, submit=emitted.append), 'click')
    monkeypatch.setattr(events, '_window', lambda: {'hwnd': 10, 'pid': 20})
    monkeypatch.setattr(events, 'begin_action', lambda action: observation)
    owner = InputActions(emulator=SimpleNamespace())
    owner._safety = SimpleNamespace(check=lambda: None,
        operation_scope=lambda receiver, cancel, warning, prepared: nullcontext(),
        pause=SimpleNamespace(cursor_motion=nullcontext, takeover_count=0))
    owner._prepare = lambda *a: None
    owner._guard_dispatch = lambda *a: None
    @contextmanager
    def owned():
        yield device, dict(connection_mode='hid', replay_timeout_multiplier=2, ack_timeout_multiplier=3)
    owner._owned_action = owned
    with pytest.raises(InputEmulationError, match='replay deadline'):
        owner.click_in_area((1, 1, 10, 10))
    assert not device.mouse_presses
    assert len(emitted) == 1
    event = emitted[0]
    assert event['status'] == 'failed' and event['dispatch_phases'] == {'move': 1}
    proof = event['diagnostic']
    assert proof['effective_replay_timeout_multiplier'] == 2
    assert proof['effective_ack_timeout_multiplier'] == 3
    movement = proof['movements']['records'][0]
    assert movement['expanded_commands'] == 148 and movement['status'] == 'failed'
    assert movement['command_ack_total_s'] == pytest.approx(movement['reports_acknowledged'] * .045)
    assert movement['command_ack_max_s'] == pytest.approx(.045)
    assert proof['last_exchange']['ack_confirmed'] is True
    assert event['pause'] == dict(wait_count=0, wait_s=0.0, movement_replans=0)


def test_diagnostics_are_frozen_bounded_and_cannot_change_dispatch(monkeypatch):
    emitted = []
    observation = events.ActionObservation(SimpleNamespace(producer_created_at=1, submit=emitted.append), 'move')
    monkeypatch.setattr(events, '_window', lambda: None)
    original = {'movements': {'records': [{'budget_s': 3}]}}
    observation.diagnostics(original)
    original['movements']['records'][0]['budget_s'] = 9
    assert observation.diagnostic['movements']['records'][0]['budget_s'] == 3
    observation.diagnostics({'bad': object()})
    observation.dispatch('move')
    observation.paused(.25)
    observation.movement_replanned()
    observation.complete()
    observation.finish('failed')
    assert emitted[0]['diagnostic'] == {'error': 'diagnostic_unavailable'}
    assert emitted[0]['pause'] == dict(wait_count=1, wait_s=.25, movement_replans=1)
    observation.diagnostics({'oversized': 'x' * 32769})
    assert observation.diagnostic == {'error': 'diagnostic_size_bound'}


def test_movement_history_is_bounded_and_excludes_previous_action(monkeypatch):
    clock = fake_clock(monkeypatch)
    device = DelayedDevice(clock, 3)
    for _ in range(18):
        device._send_movement_commands([], (0, 0))
    recent = device.recent_movement_diagnostics(0)
    assert recent['truncated'] and len(recent['records']) == 16
    assert device.recent_movement_diagnostics(18) == dict(records=[], truncated=False)
    assert [x['sequence'] for x in device.recent_movement_diagnostics(17)['records']] == [18]
