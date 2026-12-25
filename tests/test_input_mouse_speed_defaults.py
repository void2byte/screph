"""Shared mouse timing defaults and next-operation settings; zero device input."""
from contextlib import nullcontext
import json
from types import SimpleNamespace
import threading

import pytest

from screph_input.mouse_tracks import MouseTrack
from screph_input import settings
from screph_input.input_devices import protocol, relative_input, wrapper
from screph_input.timeout_profile import effective_settings


@pytest.mark.parametrize('duration', [None, 1.3])
def test_default_speed_divides_move_and_drag_duration_by_1_4(monkeypatch, duration):
    defaults = settings.default_input_emulation_settings()
    assert defaults['mouse_move_duration'] == pytest.approx(1 / 1.4)
    assert defaults['typing_speed'] == 1.0
    device = relative_input.RelativeInputEmulator()
    assert device.get_typing_speed_factor() == 1.0
    device._tracks = [MouseTrack(((0, 0), (10, 4), (20, 0)), (0, 650, 1300))]
    monkeypatch.setattr(relative_input.desktop, 'list_monitors', lambda: [{'rect': (0, 0, 100, 100)}])
    monkeypatch.setattr(device, 'refresh_windows_mouse_tuning', lambda **_kw: None)
    accelerated = device._commands_for_delta((20, 0), (0, 0), duration_seconds=duration)
    device.set_mouse_speed_factor(1.0)  # Explicit API factors retain their meaning.
    previous = device._commands_for_delta((20, 0), (0, 0), duration_seconds=duration)
    if duration is None:
        accelerated, previous = accelerated.commands, previous.commands
    assert sum(c[2] for c in accelerated) == pytest.approx(sum(c[2] for c in previous) / 1.4)
    for commands in (accelerated, previous):
        assert (sum(c[0] for c in commands), sum(c[1] for c in commands)) == (20, 0)
        minimum_delay_ms = protocol.MOTION_MIN_INTERVAL_SECONDS * 1000
        assert all(max(abs(c[0]), abs(c[1])) <= 3 and c[2] >= minimum_delay_ms - 1e-9 for c in commands)


@pytest.mark.parametrize(
    ('stored_duration', 'expected'),
    [(None, 1 / 1.4), (1.0, 1 / 1.4), (1 / 1.3, 1 / 1.4), (0.25, 0.25), (1.7, 1.7)],
)
def test_saved_settings_inherit_new_library_speed_without_overriding_custom_speed(
    monkeypatch, tmp_path, stored_duration, expected
):
    path = tmp_path / 'input.json'
    monkeypatch.setattr(settings, 'settings_file_path', lambda: path)
    stored = {'port': 'COM12', 'typing_speed': 1.25}
    if stored_duration is not None:
        stored['mouse_move_duration'] = stored_duration
    path.write_text(json.dumps({'INPUT_EMULATION': stored}), encoding='utf-8')
    before = path.read_bytes()
    loaded = settings.load_input_emulation_settings(allow_missing=False)
    assert loaded['mouse_move_duration'] == pytest.approx(expected)
    assert loaded['typing_speed'] == 1.25
    assert loaded['port'] == 'COM12'
    assert path.read_bytes() == before


def test_new_saved_default_follows_next_library_default(monkeypatch, tmp_path):
    path = tmp_path / 'input.json'
    monkeypatch.setattr(settings, 'settings_file_path', lambda: path)
    settings.save_input_emulation_settings(settings.default_input_emulation_settings())
    monkeypatch.setattr(settings, 'DEFAULT_MOUSE_MOVE_DURATION', 0.6)
    assert settings.load_input_emulation_settings(allow_missing=False)['mouse_move_duration'] == 0.6


def test_existing_wrapper_reads_owner_speed_change_on_next_action(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, 'settings_file_path', lambda: tmp_path / 'input.json')
    history = SimpleNamespace(track_write=lambda *args, **kw: nullcontext())
    original = {**settings.default_input_emulation_settings(), 'mouse_move_duration': 1.0, 'typing_speed': 1.25}
    settings.save_input_emulation_settings(original, history=history)
    snapshots = []
    backend = SimpleNamespace(configure=lambda snapshot, **_kw: snapshots.append(dict(snapshot)))
    owner = wrapper.InputEmulatorWrapper(hid_backend=backend)
    with owner.action(threading.Event()) as (_device, active):
        updated = settings.update_input_emulation_settings(
            lambda current: {**current, 'mouse_move_duration': current['mouse_move_duration'] / 1.3},
            history=history,
        )
        assert active['mouse_move_duration'] == snapshots[-1]['mouse_move_duration'] == 1.0
    with owner.action(threading.Event()) as (_device, following):
        assert following == effective_settings(updated) == snapshots[-1]
        assert following['mouse_move_duration'] == pytest.approx(1 / 1.3)
        assert following['typing_speed'] == 1.25
        assert following['connection_mode'] == original['connection_mode']
