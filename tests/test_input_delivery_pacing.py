"""Delivery speed of recorded motion: fake firmware, fake clocks, no native input."""
import math
import struct
from types import SimpleNamespace

import pytest

from screph_input.mouse_tracks import MouseTrack, save_mouse_tracks
from screph_input.input_devices import (
    hid_protocol, hid_transport as hid, motion, relative_input, thread_priority, track_cache)
from screph_input.input_devices.errors import InputEmulationError
from screph_input.input_devices.pause import InputMotionInterrupted
from screph_input.input_devices.protocol import (
    FLAG_CLICK_LEFT, FLAG_KEYPRESS, FLAG_KEYRELEASE, FLAG_MOUSEPRESS, FLAG_MOUSERELEASE, FLAG_MOVE)
from tests.input_safety_test_support import isolated_input_safety, input_dispatch_ticket
from tests.test_input_hid_reopen_ack import CachedFeatureDevice, Clock, ack, clock, transport
from tests.test_input_recorded_waypoint_following import START, Plant


def _probed_emulator(owner, clock, events):
    device = CachedFeatureDevice(clock, ack(7, hid.COMMAND_HEARTBEAT), delay_reads=1)
    device.calls = events
    owner._platform.assert_dispatch_ready = lambda: events.append("probe")
    emulator = hid_protocol.ArduinoHidInputEmulator()
    emulator.transport = transport(device)
    return emulator, device


def test_native_probe_runs_immediately_before_every_effect_report(isolated_input_safety, clock):
    events = []
    emulator, device = _probed_emulator(isolated_input_safety, clock, events)
    effects = [(FLAG_MOVE, dict(x=2)), (FLAG_MOVE, dict(x=1)), (FLAG_CLICK_LEFT, {}),
               (FLAG_KEYPRESS, dict(key=ord("a"))), (FLAG_MOUSEPRESS, dict(key=1))]
    for flag, arguments in effects:
        emulator._send_command(flag, **arguments)
    sets = [index for index, event in enumerate(events) if event == "SET"]
    assert len(sets) == len(effects) == events.count("probe")
    assert all(events[index - 1] == "probe" for index in sets)
    # Releases stay dispatchable without admission, exactly as before.
    for flag in (FLAG_KEYRELEASE, FLAG_MOUSERELEASE):
        emulator._send_command(flag, key=1)
    assert events.count("probe") == len(effects) and events.count("SET") == len(effects) + 2


def test_trajectory_checkpoints_between_reports_do_not_probe(isolated_input_safety, clock, monkeypatch):
    events = []
    emulator, device = _probed_emulator(isolated_input_safety, clock, events)

    def cursor():
        x = y = 0
        for report in device.writes:
            if report[4] == FLAG_MOVE:
                dx, dy = struct.unpack_from("<hh", report, 5)
                x, y = x + dx, y + dy
        return x, y

    monkeypatch.setattr(emulator, "get_cursor_position", cursor)
    monkeypatch.setattr(emulator, "_wait", lambda _seconds: emulator._checkpoint())
    emulator._send_movement_commands([(2, 0, 6)] * 12, (0, 0))
    reports = events.count("SET")
    assert cursor() == (24, 0) and reports >= 5
    # Waits, observations and row checkpoints add no probe of their own.
    assert events.count("probe") == reports
    assert all(events[index - 1] == "probe" for index, event in enumerate(events) if event == "SET")


def test_checkpoint_still_stops_on_latch_and_cancellation(isolated_input_safety):
    import threading
    from screph_input.input_devices import emergency
    from screph_input.input_devices.errors import InputCancelled
    emulator = relative_input.RelativeInputEmulator()
    emulator._checkpoint()
    emulator._cancel_event = threading.Event()
    emulator._cancel_event.set()
    with pytest.raises(InputCancelled):
        emulator._checkpoint()
    emulator._cancel_event = None
    isolated_input_safety.latch("test panic")
    with pytest.raises(emergency.InputEmergencyStopped):
        emulator._checkpoint()


def test_consecutive_moves_reuse_the_confirmed_mailbox_only_inside_the_stream(clock):
    device = CachedFeatureDevice(clock, ack(40, hid.COMMAND_HEARTBEAT), delay_reads=1)
    link = transport(device)

    def exchange(command, **arguments):
        device.calls.clear()
        link.send_command(command, **arguments)
        return device.calls[:device.calls.index("SET")]

    assert exchange(FLAG_MOVE, x=1) == ["GET"]           # Nothing confirmed on this handle yet.
    assert exchange(FLAG_MOVE, x=1) == []                 # Known mailbox: SET at once.
    assert exchange(FLAG_CLICK_LEFT) == ["GET"]           # Every discrete effect reads it.
    assert exchange(FLAG_MOVE, x=1) == []
    clock.sleep(hid.FEATURE_MAILBOX_REUSE_SECONDS + .001)
    assert exchange(FLAG_MOVE, x=1) == ["GET"]           # Old knowledge is read again.
    sequences = [report[3] for report in device.writes]
    assert sequences == list(range(sequences[0], sequences[0] + 5))
    assert link.move_totals["snapshots_reused"] == 2
    assert link.move_totals["exchanges"] == 4
    assert link.control_totals["exchanges"] == 1


def test_failed_exchange_forgets_the_mailbox(clock):
    device = CachedFeatureDevice(clock, ack(40, hid.COMMAND_HEARTBEAT), delay_reads=1)
    link = transport(device)
    link.send_command(FLAG_MOVE, x=1)
    device.stalled.add(FLAG_MOVE)
    with pytest.raises(hid.HidTransportError, match="Timed out"):
        link.send_command(FLAG_MOVE, x=1)
    device.stalled.clear()
    device.calls.clear()
    link.send_command(FLAG_MOVE, x=1)
    assert device.calls[:2] == ["GET", "SET"]


def test_heartbeat_yields_to_recent_command_contact(monkeypatch, clock):
    link = transport(CachedFeatureDevice(clock))
    sent = []
    monkeypatch.setattr(link, "_exchange", lambda command, **_kw: sent.append(command))

    class Stop:
        def __init__(self, rounds):
            self.rounds = rounds
        def wait(self, seconds):
            clock.sleep(seconds)
            self.rounds -= 1
            return self.rounds < 0
        def is_set(self):
            return False

    link._last_contact = clock.monotonic() + hid.HEARTBEAT_INTERVAL_SECONDS  # Contact during the wait.
    link._heartbeat_loop(Stop(1))
    assert sent == []
    link._heartbeat_loop(Stop(1))
    assert sent == [hid.COMMAND_HEARTBEAT]


def _replayed(plant, commands):
    plant._send_movement_commands(commands, START)
    return plant.last_movement_diagnostic


def test_slow_transport_joins_overdue_samples_and_keeps_the_recorded_clock(monkeypatch):
    commands = [(1, 0, 3)] * 300                         # 0.9 s recording, 7.5 ms per ACK.
    plant = Plant(monkeypatch)
    diagnostic = _replayed(plant, commands)
    assert abs(plant.get_cursor_position()[0] - (START[0] + 300)) <= 1   # Public arrival tolerance.
    assert diagnostic["joined_samples"] > 100
    assert max(abs(x) for _t, x, _y in plant.reports) <= 5 and all(y == 0 for _t, _x, y in plant.reports)
    assert all(b[0] - a[0] >= .003 - 1e-9 for a, b in zip(plant.reports, plant.reports[1:]))
    assert plant.now <= .9 + .03                          # Was one ACK per sample pair: well over 1.1 s.
    assert plant.now >= .9 - 1e-6                         # No sample is taken before its recorded time.


def test_transport_faster_than_the_recording_joins_nothing(monkeypatch):
    commands = [(2, 0, 8)] * 40
    plant = Plant(monkeypatch)
    diagnostic = _replayed(plant, commands)
    assert diagnostic["joined_samples"] == 0
    assert [(x, y) for _t, x, y in plant.reports] == [(2, 0)] * 40


def test_joined_reports_follow_the_curve_within_one_pixel(monkeypatch):
    commands = [(1, 0, 3)] * 23 + [(0, 1, 3)] * 23 + [(-1, 1, 3)] * 17
    plant = Plant(monkeypatch)
    diagnostic = _replayed(plant, commands)
    assert diagnostic["joined_samples"]
    x, y = START
    planned = [(x, y)]
    for dx, dy, _delay in commands:
        x, y = x + dx, y + dy
        planned.append((x, y))
    visited = [START] + [point for point in plant.observed if point != START]

    def distance(point, a, b):
        ax, ay, bx, by = *a, *b
        length = (bx - ax) ** 2 + (by - ay) ** 2
        position = 0 if not length else max(0, min(1, ((point[0] - ax) * (bx - ax) + (point[1] - ay) * (by - ay)) / length))
        return math.hypot(point[0] - ax - position * (bx - ax), point[1] - ay - position * (by - ay))

    assert max(abs(a - b) for a, b in zip(plant.get_cursor_position(), planned[-1])) <= 1
    # The planner's one-pixel grouping rule plus the one-pixel arrival tolerance.
    assert all(min(distance(point, a, b) for a, b in zip(visited, visited[1:])) <= 2.0 for point in planned)
    assert all(max(abs(dx), abs(dy)) <= 5 for _t, dx, dy in plant.reports)


@pytest.mark.parametrize("carried", [True, False])
def test_pointer_carried_off_the_leg_monitor_is_a_takeover_pause(monkeypatch, isolated_input_safety, carried):
    plant = Plant(monkeypatch)
    leg = (-1920, 0, START[0] + 5, 1080)
    # Carried far away by the operator, or slipped two pixels over the edge by itself.
    shift = 400 if carried else 4
    plant.after_delivery = lambda: plant.position.__setitem__(0, plant.position[0] + shift)
    expected = InputMotionInterrupted if carried else InputEmulationError
    with pytest.raises(expected) as failure:
        plant._replay_movement_commands([(2, 0, 6)] * 20, START, monitor_rect=leg)
    assert len(plant.reports) == 1                        # Nothing is sent after the pointer left.
    assert isolated_input_safety.pause.requested.is_set() is carried
    if not carried:
        assert not isinstance(failure.value, InputMotionInterrupted)
        assert "left recorded leg monitor" in str(failure.value)


class _Function:
    def __init__(self, call):
        self.call = call
    def __call__(self, *args):
        return self.call(*args)


class _Kernel:
    def __init__(self, priority=0):
        self.priority, self.calls = priority, []
        self.GetCurrentThread = _Function(lambda: 1)
        self.GetThreadPriority = _Function(lambda _thread: self.priority)
        self.SetThreadPriority = _Function(self._set)

    def _set(self, _thread, value):
        self.calls.append(value)
        self.priority = value
        return 1


@pytest.mark.parametrize("initial,expected", [(0, [2, 0]), (-1, [2, -1]), (2, []), (15, [])])
def test_pacing_priority_raises_only_the_calling_thread_and_restores_it(monkeypatch, initial, expected):
    kernel = _Kernel(initial)
    monkeypatch.setattr(thread_priority.sys, "platform", "win32")
    monkeypatch.setattr(thread_priority.ctypes, "WinDLL", lambda *_a, **_kw: kernel, raising=False)
    with pytest.raises(RuntimeError):
        with thread_priority.input_pacing_priority():
            with thread_priority.input_pacing_priority():   # Nested stretches change nothing.
                assert kernel.priority == max(initial, 2)
            assert kernel.priority == max(initial, 2)
            raise RuntimeError("replay failed")
    assert kernel.calls == expected and kernel.priority == initial


def _recording(size, period=6):
    return MouseTrack(tuple((x, (x * x) % 7) for x in range(size + 1)),
                      tuple(period * x for x in range(size + 1)))


@pytest.fixture
def cache(monkeypatch, tmp_path):
    monkeypatch.setattr(track_cache, "_directory", lambda: tmp_path / "cache")
    monkeypatch.setattr(track_cache, "_parsed", {})
    parsed = []
    parse = track_cache.load_mouse_tracks
    monkeypatch.setattr(track_cache, "load_mouse_tracks",
                        lambda path: parsed.append(path) or parse(path))
    return SimpleNamespace(directory=tmp_path / "cache", parsed=parsed)


def test_track_set_is_parsed_once_and_then_read_from_the_cache(cache, tmp_path, monkeypatch):
    tracks = [_recording(40), _recording(90)]
    path = save_mouse_tracks(tmp_path / "set.xml", tracks)
    assert motion._load_tracks(path) == tracks and len(cache.parsed) == 1
    assert motion._load_tracks(path) == tracks and len(cache.parsed) == 1   # Process memory.
    monkeypatch.setattr(track_cache, "_parsed", {})
    assert motion._load_tracks(path) == tracks and len(cache.parsed) == 1   # Disk entry.

    save_mouse_tracks(path, tracks[:1])                    # Other bytes are another set.
    assert motion._load_tracks(path) == tracks[:1] and len(cache.parsed) == 2

    monkeypatch.setattr(track_cache, "_parsed", {})
    for entry in cache.directory.glob("*.tracks"):         # Damage is detected, never trusted.
        entry.write_bytes(entry.read_bytes()[:-3] + b"xyz")
    assert motion._load_tracks(path) == tracks[:1] and len(cache.parsed) == 3

    path.write_text("invalid XML", encoding="utf-8")
    with pytest.raises(InputEmulationError):
        motion._load_tracks(path)


def test_replay_copy_contains_only_path_and_elapsed_time(cache, tmp_path, monkeypatch):
    original = MouseTrack(((700, -40), (675, 30), (680, -44)), (123456789, 123456790, 123516789),
                          (321, 654, 100, 40))
    path = save_mouse_tracks(tmp_path / "personal.xml", [original])
    xml = path.read_bytes()
    expected = MouseTrack(((0, 0), (-25, 70), (-20, -4)), (0, 1, 60000))
    assert motion._load_tracks(path) == [expected]
    binary, = cache.directory.glob("*.tracks")
    payload = binary.read_bytes()[len(track_cache._FORMAT) + 32:]
    assert payload == struct.pack("<IH6i4H", 1, 3, 0, 0, -25, 70, -20, -4, 0, 1, 60000, 0)
    monkeypatch.setattr(track_cache, "_parsed", {})
    assert motion._load_tracks(path) == [expected] and len(cache.parsed) == 1
    assert path.read_bytes() == xml
    assert motion._transform_track_points(original, (111, 73)) == motion._transform_track_points(expected, (111, 73))


def test_measured_clock_survives_xml_binary_and_preparation(cache, tmp_path, monkeypatch):
    monkeypatch.setattr(motion, '_PREPARED_CACHE_MIN_POINTS', 0)
    original = MouseTrack(tuple((3 * i, 0) for i in range(101)), tuple(range(0, 606, 6)),
                          recorded_clock=((20, 118), (80, 223), (100, 430)))
    path = save_mouse_tracks(tmp_path / "clock.xml", [original])
    source = tuple(motion._load_tracks(path))
    assert source == (original,)
    fresh = motion._prepare_track_database(source, .1)
    monkeypatch.setattr(track_cache, '_parsed', {})
    restored = tuple(motion._load_tracks(path))
    assert restored == source and len(cache.parsed) == 1
    monkeypatch.setattr(motion, '_prepare_track', lambda *_: pytest.fail('unexpected clock rebuild'))
    assert motion._prepare_track_database(restored, .1).tracks == fresh.tracks


@pytest.mark.parametrize("anchors", [((1, 20),), ((2, 0),), ((1, 10), (2, 10)), ((2, 60001),)])
def test_invalid_measured_clock_is_rejected(anchors):
    from screph_input.mouse_tracks import MouseTrackError
    with pytest.raises(MouseTrackError):
        MouseTrack(((0, 0), (1, 0), (2, 0)), (0, 3, 6), recorded_clock=anchors).validate()


@pytest.mark.parametrize("kind, data", [
    ("tracks", b'[{"value": 3}]'),
    ("tracks", struct.pack("<IH", 1, 65535)),
    ("tracks", struct.pack("<IH4i2H", 1, 2, 0, 0, 1, 1, 0, 60001)),
    ("tracks", struct.pack("<IH4i2H", 1, 2, 0, 0, 0, 0, 0, 5)),
    ("tracks", struct.pack("<IH4i2H", 1, 2, 0, 0, 1, 1, 0, 5) + b"unexpected"),
    ("tracks", struct.pack("<IH6i3H", 1, 3, 0, 0, 1, 1, 2, 2, 0, 10, 5)),
    ("prepared", struct.pack("<IIIIddBB", 1, 0, 1, 0, 3., 0., 1, 1)),  # Missing timing.
    ("prepared", struct.pack("<IIIIddBBdId", 1, 0, 1, 0, 3., 0., 1, 1, 3., 1, math.nan)),
    ("prepared", struct.pack("<IIIIddBBdId", 1, 0, 1, 0, 3., math.inf, 1, 1, 3., 1, 3.)),
    ("prepared", struct.pack("<IIIIddBBdId", 1, 0, 1, 0, 3., 0., 1, 2, 3., 1, 3.)),  # Invalid ordinary flag.
    ("prepared", struct.pack("<IIIIddBBdIdbbd", 1, 0, 1, 1, 3., 0., 1, 1, 3., 1, 3., 6, 0, 3.)),
])
def test_binary_track_cache_rejects_invalid_data_even_with_matching_checksum(cache, kind, data):
    import hashlib

    cache.directory.mkdir()
    path = track_cache._entry(kind, "test")
    path.write_bytes(track_cache._FORMAT + hashlib.sha256(data).digest() + data)
    assert track_cache.read_entry(kind, "test") is None


def test_binary_prepared_clock_reuses_source_points_and_preserves_duplicate_ticks(cache, monkeypatch):
    monkeypatch.setattr(motion, "_PREPARED_CACHE_MIN_POINTS", 0)
    source = (MouseTrack(((0, 0), (3, 0), (5, 2), (6, 3), (12, 5)), (0, 0, 6, 6, 12)),
              MouseTrack(((0, 0), (1_000_000, 0)), (0, 50)), _recording(60))
    fresh = motion._prepare_track_database(source, .4)
    monkeypatch.setattr(motion, "_prepare_track", lambda *_: pytest.fail("unexpected rebuild"))
    restored = motion._prepare_track_database(source, .4)
    assert restored.tracks == fresh.tracks
    assert restored.tracks[0].points == ((0, 0), (6, 3), (12, 5))
    assert restored.tracks[1].points is source[2].points
    assert restored.tracks[2].reference_commands is None


def test_prepared_clock_of_a_large_set_is_restored_exactly(cache, monkeypatch):
    source = tuple(_recording(size) for size in range(300, 340))      # Above the cache threshold.
    assert sum(len(track.points) for track in source) >= motion._PREPARED_CACHE_MIN_POINTS
    fresh = motion._prepare_track_database(source, .4)
    assert list(cache.directory.glob("*.prepared"))
    with monkeypatch.context() as patch:
        patch.setattr(motion, "_prepare_track", lambda *_a: pytest.fail("prepared again"))
        restored = motion._prepare_track_database(source, .4)
    for name in ("source", "factor", "tracks", "distances"):
        assert getattr(restored, name) == getattr(fresh, name), name
    assert all(a.source is b.source for a, b in zip(restored.tracks, fresh.tracks))
    # The index is rebuilt with the set and has no equality of its own.
    index, expected = restored.curvature_index, fresh.curvature_index
    assert index.tracks == expected.tracks and index.curvatures == expected.curvatures
    band = (index.curvatures[0], index.curvatures[-1])
    assert index.distance_band(*band) == expected.distance_band(*band)
    # Another factor or another set is another entry.
    compiled = []
    prepare = motion._prepare_track
    monkeypatch.setattr(motion, "_prepare_track", lambda track, factor: compiled.append(factor) or prepare(track, factor))
    motion._prepare_track_database(source, .5)
    motion._prepare_track_database(source[:-1] + (_recording(400),), .4)
    assert compiled.count(.5) == len(source) and compiled.count(.4) == len(source)


def test_small_set_is_prepared_directly_without_a_cache_entry(cache):
    source = (_recording(30), _recording(60))
    motion._prepare_track_database(source, .5)
    assert not list(cache.directory.glob("*.prepared"))
