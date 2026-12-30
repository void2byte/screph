"""Preloading must not open a transport, change the warning or publish stale tracks."""
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
import threading
import time
import subprocess
import sys

import pytest

import screph_input
from screph_input import actuation, settings
from screph_input.input_devices import motion, relative_input, track_cache, track_preparation
from screph_input.input_devices.errors import InputCancelled, InputEmulationError
from screph_input.mouse_tracks import MouseTrack, save_mouse_tracks
from screph_input.session import GuiAutomationCancelled
from tests.input_safety_test_support import isolated_input_safety
from tests.test_automation_input_actions import Device


def recording(length):
    return MouseTrack(((0, 0), (length, 0)), (0, 40))


@pytest.fixture
def source(tmp_path, monkeypatch):
    path = save_mouse_tracks(tmp_path / "tracks.xml", [recording(10)])
    snapshot = dict(settings.default_input_emulation_settings(), mouse_tracks_file=str(path),
                    mouse_move_duration=.5)
    monkeypatch.setattr(settings, "load_input_emulation_settings", lambda **_: dict(snapshot))
    monkeypatch.setattr(track_cache, "_directory", lambda: tmp_path / "cache")
    return path, snapshot


class TestPointer(Device):
    __test__ = False
    validate_target = relative_input.RelativeInputEmulator.validate_target

    def __init__(self, snapshot):
        super().__init__()
        self.snapshot = snapshot

    @contextmanager
    def action(self, cancel_event):
        current = dict(self.snapshot)
        self.configure(current, cancel_event=cancel_event)
        yield self, current

    def initialize(self):
        self._apply_runtime_settings(self._settings())
        self._load_mouse_tracks()
        return super().initialize()


def live_owner(snapshot):
    live = actuation.create_gui_actuator(dict(actuation_mode="live", allow_live_actuation=True))
    owner = live._input_api()
    owner._preflight = None
    owner.input_emulator = TestPointer(snapshot)
    return live, owner.input_emulator


def test_imports_expose_preparation_without_creating_a_live_owner():
    subprocess.run([sys.executable, "-c", """
import sys, threading
import automation_runtime, screph_input
from automation_runtime.manager_gui import gui_automation
assert automation_runtime.prepare_mouse_tracks is gui_automation.prepare_mouse_tracks
assert automation_runtime.prepare_mouse_tracks is screph_input.prepare_mouse_tracks
assert screph_input.input_controller._actuator is None
assert not any(t.name.startswith('input-tracks') for t in threading.enumerate())
assert 'screph_input.input_devices.motion' not in sys.modules
"""], check=True, timeout=30)


def test_live_start_prepares_once_without_device_and_reuses_the_same_clock(source, monkeypatch):
    _, snapshot = source
    entered, release = threading.Event(), threading.Event()
    prepared = []
    prepare = motion._prepare_track_database

    def blocked(*args):
        entered.set()
        assert release.wait(5)
        prepared.append(prepare(*args))
        return prepared[-1]

    monkeypatch.setattr(motion, "_prepare_track_database", blocked)
    monkeypatch.setattr(relative_input, "_prepare_track_database", lambda *_: pytest.fail("rebuilt on action"))
    monkeypatch.setattr(relative_input, "_load_tracks", lambda *_: pytest.fail("reloaded on action"))
    first, a = live_owner(snapshot)
    second, b = live_owner(snapshot)
    try:
        assert entered.wait(3) and not a.events and not b.events
        with ThreadPoolExecutor(max_workers=1) as pool:
            early = pool.submit(first.move_to_area, (20, 30, 1, 1))
            try:
                assert not early.done() and not a.events
            finally:
                release.set()
            early.result(timeout=3)
        second.prepare_admission(deadline=time.monotonic() + 3)
        assert not b.events
        second.move_to_area((20, 30, 1, 1))
        assert len(prepared) == 1 and a._prepared_database is b._prepared_database is prepared[0]
        assert a.events == b.events == ["open", ("move", 20, 30)]
    finally:
        release.set()
        first.close()
        second.close()


@pytest.mark.parametrize("change", ["speed", "replace", "missing", "invalid"])
def test_public_preparation_rechecks_action_settings_before_dispatch(source, change):
    path, snapshot = source
    live, pointer = live_owner(snapshot)
    try:
        with actuation.gui_actuator_scope(live):
            screph_input.prepare_mouse_tracks()
            assert not pointer.events
            if change == "speed":
                snapshot["mouse_move_duration"] = .25
            elif change == "replace":
                save_mouse_tracks(path, [recording(65)])
            elif change == "missing":
                path.unlink()
            else:
                path.write_text("invalid", encoding="utf-8")
            if change in {"missing", "invalid"}:
                with pytest.raises(InputEmulationError):
                    screph_input.move_to(20, 30)
                assert not pointer.events and pointer._prepared_database is None
            else:
                screph_input.move_to(20, 30)
                assert pointer._prepared_database.factor == snapshot["mouse_move_duration"]
                assert pointer._prepared_database.source == (recording(65 if change == "replace" else 10),)
    finally:
        live.close()


def test_admission_deadline_and_close_interrupt_wait_without_opening_input(source, monkeypatch):
    _, snapshot = source
    pending = Future()
    assert pending.set_running_or_notify_cancel()
    monkeypatch.setattr(track_preparation, "start_track_preparation", lambda: pending)
    live, pointer = live_owner(snapshot)
    try:
        with pytest.raises(GuiAutomationCancelled, match="deadline"):
            live.prepare_admission(deadline=time.monotonic() + .1)
        entered = threading.Event()
        wait = track_preparation.wait

        def waiting_for_tracks(*args, **kwargs):
            entered.set()
            return wait(*args, **kwargs)

        monkeypatch.setattr(track_preparation, "wait", waiting_for_tracks)
        with ThreadPoolExecutor(max_workers=1) as pool:
            waiting = pool.submit(live.prepare_mouse_tracks)
            try:
                assert entered.wait(2)
                live.close()
                with pytest.raises(GuiAutomationCancelled, match="closed"):
                    waiting.result(timeout=1)
            finally:
                pending.set_exception(InputCancelled("test teardown"))
        assert not pointer.events
    finally:
        live.close()


@pytest.mark.parametrize("mode", ["record", "disabled"])
def test_passive_modes_have_no_background_reader(mode, monkeypatch):
    monkeypatch.setattr(track_preparation, "start_track_preparation", lambda: pytest.fail("started reader"))
    actuator = actuation.create_gui_actuator({"actuation_mode": mode})
    with actuation.gui_actuator_scope(actuator):
        screph_input.prepare_mouse_tracks()
    actuator.close()


def test_data_error_blocks_admission_before_opening_input(source):
    path, snapshot = source
    path.write_text("broken", encoding="utf-8")
    live, pointer = live_owner(snapshot)
    try:
        with pytest.raises(InputEmulationError):
            live.prepare_admission(deadline=time.monotonic() + 3)
        assert not pointer.events
        assert live._input_api()._admission is None
    finally:
        live.close()
