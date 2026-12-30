"""The Qt-free recorder of user actions: which rows and frames a recording gets."""

from __future__ import annotations

import gc
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from weakref import ref
from zipfile import ZipFile

import pytest

from action_recording_fakes import NativeInput, Overlay, Window, picture, window
from screph_action_recording import wire
from screph_action_recording.clock import RecordingClock
from screph_action_recording.events import UserActionEvent
from screph_action_recording.folder import RecordingFolder, create_recording_folder
from screph_action_recording.guard import RecordingGuard
from screph_action_recording.input_events import InputEvents
from screph_action_recording.options import RecordingOptions
from screph_action_recording.recorder import ActionRecorder
from screph_action_recording.sequence import ActionSequence, TakenFrame

WINDOWS = pytest.mark.skipif(os.name != "nt", reason="Windows pipes and processes")


class Desk:
    """A program whose picture changes at known moments and a sequence that records it."""

    def __init__(self, changes=(), **options):
        self.now = 0
        self.changes = [0, *changes]
        self.events, self.records, self.stored, self.later = [], [], [], []
        self.options = RecordingOptions(**options)
        self.sequence = ActionSequence(
            lambda: self.options, grab=self.grab, store=self.store, elapsed_ms=lambda: self.now,
            later=lambda delay, call: self.later.append((self.now + delay, call)),
            on_event=self.events.append, on_record=self.records.append)

    def grab(self):
        shown = max(moment for moment in self.changes if moment <= self.now)
        return TakenFrame(image=shown, content_ms=shown, key=shown)

    def store(self, frame):
        self.stored.append(frame.image)
        return len(self.stored) - 1, {}

    def at(self, moment: int):
        """Move the clock and run what became due on the way."""
        while due := sorted((item for item in self.later if item[0] <= moment), key=lambda item: item[0]):
            self.later.remove(due[0])
            self.now = max(self.now, due[0][0])
            due[0][1]()
        self.now = moment
        return self

    def send(self, moment: int, kind: str, *, delay: int = 2, **fields):
        self.at(moment + delay)
        number = getattr(self, "number", 0) + 1
        self.number = number
        self.sequence.handle(UserActionEvent(
            f"evt_{number:06d}", f"act_{number:06d}", kind, moment, moment / 1000, **fields))
        return self

    def picture_of(self, phase: str, action: str | None = None):
        rows = [row for row in self.records if row["phase"] == phase and (action is None or row["action_id"] == action)]
        assert len(rows) == 1, (phase, rows)
        return self.stored[rows[0]["frame_index"]]


def test_a_click_shows_the_window_before_at_and_after_it():
    # The program answers 30 ms after the press, long before the button is released.
    desk = Desk(changes=[1030, 1300])
    desk.at(900).sequence.ring_tick()
    desk.send(1000, "mouse_button_down", button="left", x=5, y=6)
    desk.send(1180, "mouse_button_up", button="left", x=5, y=6)
    desk.at(1500)

    assert [row["type"] for row in desk.events] == ["mouse_click"]
    assert desk.events[0]["duration_ms"] == 180
    assert (desk.picture_of("before"), desk.picture_of("action"), desk.picture_of("after")) == (0, 1030, 1300)


def test_a_late_reader_takes_the_before_frame_from_the_ring():
    desk = Desk(changes=[1030])
    desk.at(900).sequence.ring_tick()
    desk.send(1000, "mouse_button_down", delay=60, button="left")
    desk.send(1100, "mouse_button_up", button="left")
    before = next(row for row in desk.records if row["phase"] == "before")
    assert desk.stored[before["frame_index"]] == 0
    assert before["ring_buffer_age_ms"] == 100


def test_an_unchanged_picture_is_stored_once():
    desk = Desk()
    for moment in (1000, 2000):
        desk.send(moment, "mouse_button_down", button="left").send(moment + 50, "mouse_button_up", button="left")
    desk.at(3000)
    assert desk.stored == [0]
    assert [row["physical_capture"] for row in desk.records] == [True] + [False] * 5
    assert {row["frame_index"] for row in desk.records} == {0}
    assert desk.records[-1]["derived_from_phase"] == "before"


def test_a_key_combination_is_one_photographed_action():
    desk = Desk()
    desk.send(1000, "key_down", key="LeftCtrl", modifiers=())
    desk.send(1040, "key_down", key="S", modifiers=("LeftCtrl",))
    desk.send(1090, "key_up", key="S", modifiers=("LeftCtrl",))
    desk.send(1200, "key_up", key="LeftCtrl", modifiers=())
    desk.at(2000)
    clicks = [row for row in desk.events if row["type"] == "key_click"]
    assert [row["key"] for row in clicks if row["key"] == "S"] == ["S"]
    photographed = {row["action_id"] for row in desk.records}
    assert photographed <= {row["action_id"] for row in clicks}
    assert next(row["action_id"] for row in clicks if row["key"] == "S") in photographed


def test_notches_of_the_wheel_become_one_action():
    desk = Desk(changes=[1010, 1210])
    for moment in (1000, 1100, 1200):
        desk.send(moment, "mouse_wheel", delta=-120, axis="vertical", x=1, y=1)
    desk.at(2000)
    assert [(row["type"], row["delta"], row["wheel_event_count"]) for row in desk.events] == [("mouse_wheel", -360, 3)]
    assert desk.events[0]["time_range_ms"] == [1000, 1200]
    assert (desk.picture_of("before"), desk.picture_of("after")) == (0, 1210)


def test_typed_text_is_one_action_without_characters():
    desk = Desk()
    for offset, key in enumerate("ABC"):
        desk.send(1000 + offset * 100, "key_down", key=key).send(1050 + offset * 100, "key_up", key=key)
    desk.send(1500, "key_down", key="Enter")
    row, = desk.events
    assert (row["type"], row["text_input_event_count"], row["text_input_commit_reason"]) == ("text_input", 3, "enter")
    assert not any(json.dumps(row).count(f'"{key}"') for key in "ABC")
    assert [item["text_input_phase"] for item in desk.records] == ["start", "middle", "end"]


def test_a_password_leaves_neither_keys_nor_their_number():
    desk = Desk(group_text_input=False)
    for offset, key in enumerate("QWERTY"):
        desk.send(1000 + offset * 100, "key_down", key=key, protected=True)
    desk.sequence.flush("recording_stop")
    row, = desk.events
    assert row["type"] == "text_input" and row["protected"] is True
    text = json.dumps([row, desk.records])
    assert "text_input_event_count" not in text and "source_event_ids" not in text
    assert row["key"] is None


def test_a_requested_frame_stands_between_the_actions():
    desk = Desk(changes=[1500])
    desk.send(1000, "mouse_button_down", button="left").send(1050, "mouse_button_up", button="left")
    desk.at(1600).sequence.snapshot(note="menu is open")
    desk.send(2000, "mouse_button_down", button="left").send(2050, "mouse_button_up", button="left")
    assert [(row["type"], row["time_ms"]) for row in desk.events] == [
        ("mouse_click", 1050), ("snapshot", 1600), ("mouse_click", 2050)]
    assert desk.events[1]["note"] == "menu is open"
    assert desk.picture_of("snapshot") == 1500


# The path of the input


def test_input_events_are_numbered_on_the_recording_clock():
    wakes = []
    events = InputEvents(NativeInput, wake=lambda: wakes.append(1), queue_size=5)
    events.start()
    start = events.clock.now_ns()
    for offset, protected in enumerate((False, True, True, True, False, False)):
        events.push({"type": "key_down", "key": "A", "protected": protected, "event_ns": start + offset * 10_000_000})
    rows = list(events.drain())
    assert len(wakes) == 1
    assert [row.event_id for row in rows] == ["evt_000001", "evt_000002", "evt_000002", "evt_000002", "evt_000003"]
    assert rows[4].time_ms - rows[0].time_ms == 40
    assert events.diagnostics()["events_dropped"] == 1
    events.pause()
    events.push({"type": "key_down", "key": "A"})
    events.resume()
    assert list(events.drain()) == []


def test_only_input_of_the_chosen_window_is_recorded():
    guard = RecordingGuard()

    def send(kind, pid=7, recorded=window(), **fields):
        return guard.accept({"type": kind, "target": {"pid": pid, "window": pid * 10}, **fields}, window=recorded)

    assert send("mouse_button_down", button="left") is not None
    # The pointer left the window before the release: the click still ends.
    assert send("mouse_button_up", pid=9, button="left") is not None
    assert send("key_down", pid=9, key="A") is None
    assert send("key_up", pid=7, key="A") is None
    assert send("key_down", key="A", origin="automation") is None
    assert send("key_down", key="A", recorded=None) is None
    # The notice of the recording is a window of the recorder itself.
    assert send("mouse_button_down", pid=os.getpid(), button="right") is None
    assert send("mouse_button_up", pid=os.getpid(), button="right") is None
    assert guard.skipped == {"other_window": 1, "release_without_press": 1, "automation": 1, "window_unavailable": 1}
    assert RecordingGuard(include_automation=True).accept(
        {"type": "key_down", "key": "A", "origin": "automation"}, window=window()) is not None


class Sink:
    def __init__(self):
        self.frames, self.events, self.records, self.states = [], [], [], []

    def frame(self, index, _picture):
        self.frames.append(index)
        return {}

    def event(self, row):
        self.events.append(row)

    def record(self, row):
        self.records.append(row)

    def status(self, status):
        if not self.states or self.states[-1] != status["state"]:
            self.states.append(status["state"])


class Recording:
    """An ActionRecorder on its own thread with a scripted window and input."""

    def __init__(self, *, snapshot_owner=None, **options):
        self.sink, self.overlay, self.pause_keys = Sink(), Overlay(), False
        self.window, self.input = Window(None), InputEvents(NativeInput, wake=lambda: None)
        self.recorder = ActionRecorder(None, self.sink, options=RecordingOptions(**options), overlay=self.overlay,
                                       snapshot_owner=snapshot_owner, pause_keys_held=lambda: self.pause_keys,
                                       frames=self.window, input_events=self.input)
        # The ports work on the clock and the wake signal of the recorder itself.
        self.window.clock = self.input.clock = self.recorder.clock
        self.input._wake = self.recorder._wake.set
        self.thread = threading.Thread(target=self.recorder.run)

    def __enter__(self):
        self.thread.start()
        self.until(lambda: self.recorder.state == "recording" and self.sink.records)
        return self

    def __exit__(self, *_exc):
        self.recorder.stop()
        self.thread.join(10)
        assert not self.thread.is_alive()

    @staticmethod
    def until(condition, timeout=5.0):
        deadline = time.monotonic() + timeout
        while not condition():
            assert time.monotonic() < deadline, "the recorder did not get there"
            time.sleep(0.005)

    def push(self, *events):
        """Events of one moment: a click stays a click however busy the machine is."""
        moment = self.recorder.clock.now_ns()
        for event in events:
            self.input.push({"origin": "device", "event_ns": moment, **event})

    def key(self, *names, up=()):
        self.push(*({"type": "key_down", "key": name, "modifiers": names[:index]}
                    for index, name in enumerate(names)),
                  *({"type": "key_up", "key": name, "modifiers": ()} for name in up))

    def click(self):
        self.push(*({"type": f"mouse_button_{way}", "button": "left", "x": 1, "y": 2} for way in ("down", "up")))

    def types(self):
        return [row["type"] for row in self.sink.events]


def test_the_recorder_writes_a_recording_from_start_to_stop():
    with Recording() as run:
        run.click()
        run.until(lambda: any(row["phase"] == "after" for row in run.sink.records))
        run.recorder.pause()
        run.until(lambda: run.recorder.state == "paused")
        paused_at = run.recorder.clock.elapsed_ms()
        run.input.push({"type": "mouse_button_down", "button": "left"})
        run.recorder.resume()
        run.until(lambda: run.recorder.state == "recording")
        run.recorder.snapshot(details={"note": "asked"})
        run.until(lambda: "snapshot" in run.types())
    assert run.types() == ["mouse_click", "snapshot"]
    assert run.sink.states == ["starting", "recording", "paused", "recording", "stopping", "stopped"]
    assert [row["phase"] for row in run.sink.records] == [
        "session_start", "before", "action", "after", "snapshot", "session_stop"]
    assert run.sink.records[4]["time_ms"] >= paused_at
    assert len(run.sink.frames) == len({row["frame_index"] for row in run.sink.records})
    shown = run.overlay.calls
    assert shown[:4] == ["starting", "start", ("follow", 70), "recording"] and shown[-2:] == ["close", "stopped"]
    assert (shown.count("blink"), shown.count("saved")) == (len(run.sink.frames), 1)


def test_ctrl_alt_s_adds_a_frame_and_is_not_an_action():
    with Recording() as run:
        run.key("LeftCtrl", "LeftAlt", "S", up=("S", "LeftAlt", "LeftCtrl"))
        run.until(lambda: "snapshot" in run.types())
        run.key("F5", up=("F5",))
        run.until(lambda: "key_click" in run.types())
    assert run.types() == ["snapshot", "key_click"]
    assert run.sink.events[0]["requested_by"] == "hotkey"
    assert run.sink.events[1]["key"] == "F5"


def test_ctrl_alt_p_pauses_and_continues_without_reading_other_input():
    with Recording() as run:
        run.key("LeftCtrl", "LeftAlt", "P", up=("P", "LeftAlt", "LeftCtrl"))
        run.until(lambda: run.recorder.state == "paused")
        time.sleep(0.25)
        assert run.recorder.state == "paused"
        run.key("A", up=("A",))
        run.pause_keys = True
        run.until(lambda: run.recorder.state == "recording")
        run.pause_keys = False
        run.key("F5", up=("F5",))
        run.until(lambda: "key_click" in run.types())
    assert [row.get("key") for row in run.sink.events] == ["F5"]


def test_ctrl_alt_s_is_left_to_a_running_screph():
    with Recording(snapshot_owner=lambda: True) as run:
        run.key("LeftCtrl", "LeftAlt", "S", up=("S", "LeftAlt", "LeftCtrl"))
        run.key("F5", up=("F5",))
        run.until(lambda: "key_click" in run.types())
        # Screph passes the picture that the user has chosen on the frozen screen.
        run.recorder.snapshot(picture=picture(3), age_ms=50, details={"requested_by": "screen_snip"})
        run.until(lambda: "snapshot" in run.types())
    assert sorted(run.types()) == ["key_click", "snapshot"]
    assert next(row for row in run.sink.events if row["type"] == "key_click")["key"] == "F5"


def test_screph_is_found_by_the_name_it_really_uses():
    from screen_selector.tray.peer_channel import PEER_PREFIX
    from screph_action_recording.recorder import SCREPH_PIPE_PREFIX

    assert SCREPH_PIPE_PREFIX == PEER_PREFIX


def test_the_combination_that_pauses_input_emulation_takes_no_frame():
    with Recording() as run:
        run.key("LeftCtrl", "LeftAlt", "S")
        run.input.push({"type": "key_down", "key": "T", "modifiers": ("LeftCtrl", "LeftAlt")})
        for name in ("T", "S", "LeftAlt", "LeftCtrl"):
            run.input.push({"type": "key_up", "key": name, "modifiers": ()})
        time.sleep(0.6)
    assert "snapshot" not in run.types()


def test_a_lost_window_is_noted_and_found_again():
    with Recording() as run:
        run.window.available = False
        run.recorder.snapshot()
        run.until(lambda: "source_lost" in run.types())
        run.window.available = True
        run.until(lambda: "source_restored" in run.types())
    lost, restored = run.sink.events
    assert lost["reason"] == "window_minimized"
    assert restored["window"]["title"] == "Program"
    assert [call for call in run.overlay.calls if call[0] == "follow"] == [
        ("follow", 70), ("follow", None), ("follow", 70)]


# What the person at the recorded window sees


def test_the_frame_is_dashed_and_keeps_its_corners():
    from screph_action_recording.overlay import dashes

    side = dashes(300, 16, 10)
    gaps = {second[0] - first[1] for first, second in zip(side, side[1:])}
    assert (side[0][0], side[-1][1]) == (0, 300) and gaps <= {9, 10, 11}
    assert {end - start for start, end in side} == {16}
    assert dashes(20, 16, 10) == [(0, 20)]


def test_the_notice_names_what_is_recorded_and_where_it_goes(tmp_path):
    from screph_action_recording.notice import notice_texts
    from screph_action_recording.session import RecordingSession
    from screph_action_recording.machines import CommandMachine, LocalMachine
    from screph_action_recording import WindowChoice

    def request(machine, **settings):
        session = RecordingSession(machine, WindowChoice(process="program"), tmp_path, **settings)
        session._end("failed")
        return session, session._request

    here, asked = request(LocalMachine())
    assert str(here.path) in " ".join(asked["overlay"]["texts"]["lines"])
    assert asked["screph_takes_snapshots"] and "Ctrl+Alt+S" in asked["overlay"]["texts"]["recording"]
    _session, there = request(CommandMachine(["node"]), hotkeys=False)
    assert not there["screph_takes_snapshots"]
    assert "Ctrl+Alt" not in json.dumps(there["overlay"], ensure_ascii=False)
    assert request(LocalMachine(), overlay=False)[1]["overlay"] is None
    assert set(notice_texts()) == {"recording", "paused", "saved", "title", "lines", "footer"}


@WINDOWS
def test_an_older_windows_gets_no_overlay_instead_of_a_black_box(monkeypatch):
    from screph_action_recording.notice import notice_texts
    from screph_action_recording.overlay import RecordingOverlay

    monkeypatch.setattr(sys, "getwindowsversion", lambda: SimpleNamespace(build=18363))
    overlay = RecordingOverlay(notice_texts(), notice_seconds=0)
    assert not overlay.start(30) and "screen copies" in overlay.error


@WINDOWS
def test_the_overlay_stays_out_of_screen_copies_and_lets_clicks_through():
    """The windows are created outside of every screen: the test must not disturb a person."""
    import ctypes

    from screph_action_recording.notice import notice_texts
    from screph_action_recording.overlay import RecordingOverlay

    user32 = ctypes.WinDLL("user32")
    overlay = RecordingOverlay(notice_texts(), notice_seconds=0)
    overlay.surround((-30_000, -30_000, 400, 300))
    assert overlay.start(30), overlay.error
    try:
        windows = [*overlay._edges, overlay._badge]
        Recording.until(lambda: all(user32.IsWindowVisible(ctypes.c_void_p(item)) for item in windows), 30)
        for item in windows:
            affinity, style = ctypes.c_uint32(), user32.GetWindowLongW(ctypes.c_void_p(item), -20)
            user32.GetWindowDisplayAffinity(ctypes.c_void_p(item), ctypes.byref(affinity))
            assert affinity.value == 0x11
            assert style & 0x08000020 == 0x08000020  # No activation, transparent for the pointer.
        assert not user32.IsWindowVisible(ctypes.c_void_p(overlay._notice))
        # The badge stands in the middle of the bottom: the input warning has the top.
        x, y, width, height = overlay._shapes[overlay._badge]
        assert y + height == -29_700 and height < width <= 400 and abs(2 * x + width + 2 * 29_800) <= 1
        overlay.surround((-30_000, -30_000, 10, 10))
        overlay.follow(None)
        Recording.until(lambda: not any(user32.IsWindowVisible(ctypes.c_void_p(item)) for item in windows), 30)
    finally:
        overlay.close()
    assert not overlay._thread.is_alive() and not overlay.error


# The folder and the connection


def test_rows_follow_their_frames_and_name_a_failure(tmp_path, monkeypatch):
    from screph_action_recording import folder as module

    class TrackedPicture(wire.Picture):
        pass

    release = threading.Event()
    original = module.save_picture

    def slow(item, path, **options):
        if path.name == "frame_000000.png":
            assert release.wait(30)
        if path.name == "frame_000001.png":
            raise OSError("disk is full")
        original(item, path, **options)

    monkeypatch.setattr(module, "save_picture", slow)
    path = create_recording_folder(tmp_path / "new" / "place")
    recording = RecordingFolder(path, workers=2, queue_bytes=3 * len(picture().pixels))
    frames = []
    try:
        for index in range(3):
            frame = TrackedPicture(*wire.pack_picture(picture(index)))
            frames.append(ref(frame))
            assert recording.add_frame(index, frame)["status"] == "pending"
            del frame
            recording.add_record({"frame_index": index, "phase": "action"})
        # The first worker is blocked. The other has released both finished jobs by this barrier.
        recording._pool.submit(lambda: None).result(timeout=10)
        gc.collect()
        assert [frame() is not None for frame in frames] == [True, False, False]
        recording.lose_frame(3, "the connection is too slow")
        assert recording.add_frame(4, picture(width=24))["status"] == "failed"
        for index in (3, 4, 2, 1, 4):
            recording.add_record({"frame_index": index, "phase": "after"})
        recording.add_event({"type": "mouse_click", "action_id": "act_000001"})
        assert (path / "action_frame_index.jsonl").read_text(encoding="utf-8") == ""
    finally:
        release.set()
        recording.close()
    recording.close()
    gc.collect()
    assert all(frame() is None for frame in frames)
    assert not recording._saved and not recording._rows and recording._waiting_bytes == 0
    recording.write_manifest({"state": "finished"})

    rows = [json.loads(line) for line in (path / "action_frame_index.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [(row["frame_index"], row["disk_save_status"], row.get("disk_save_error", "")) for row in rows] == [
        (0, "written", ""), (1, "failed", "disk is full"), (2, "written", ""),
        (3, "failed", "the connection is too slow"), (4, "failed", "frame queue is full"),
        (2, "written", ""), (1, "failed", "disk is full"), (4, "failed", "frame queue is full")]
    assert {item.name for item in path.iterdir()} == {
        "frame_000000.png", "frame_000002.png", "action_events.jsonl", "action_frame_index.jsonl", "manifest.json"}
    manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    assert (manifest["action_count"], manifest["frame_count"], manifest["failed_frame_count"]) == (1, 5, 3)
    assert manifest["written_bytes"] == sum(file.stat().st_size for file in path.glob("*.png"))

    from PIL import Image
    with Image.open(path / "frame_000002.png") as saved:
        assert saved.size == (8, 4) and saved.getpixel((0, 0)) == (2, 2, 2)


class Trickle(io.RawIOBase):
    """A pipe that accepts and returns a few bytes at a time."""

    def __init__(self):
        self.data = bytearray()

    def write(self, data):
        self.data += bytes(data[:7])
        return min(7, len(data))

    def read(self, size=-1):
        part = bytes(self.data[:min(size, 5)])
        del self.data[:len(part)]
        return part


def test_messages_survive_a_stream_that_gives_a_few_bytes_at_a_time():
    pipe = Trickle()
    stream = wire.StreamWire(pipe, pipe)
    head, payload = wire.pack_picture(picture(9))
    stream.send({"type": "frame", "picture": head, "title": "Окно"}, payload)
    row, data = stream.receive()
    received = wire.Picture(row["picture"], data)
    assert (row["title"], received.pixels, received.width) == ("Окно", picture(9).pixels, 8)
    assert stream.receive() is None

    pipe.write(b"Welcome")
    pipe.write(b" to the")
    with pytest.raises(wire.WireError, match="Welcome to"):
        stream.receive()
    with pytest.raises(wire.WireError, match="invalid picture"):
        wire.Picture({**head, "width": 10**6}, payload)


@pytest.fixture
def machine():
    """A connection command that starts a real node with a scripted window and input."""
    from screph_action_recording.machines import CommandMachine

    node = Path(__file__).with_name("action_recording_fakes.py")
    return CommandMachine([sys.executable, "-B", str(node)], name="other machine")


def rows(path, name):
    return [json.loads(line) for line in (path / name).read_text(encoding="utf-8").splitlines()]


@WINDOWS
def test_a_recording_of_another_machine_fills_a_folder_here(machine, tmp_path):
    from screph_action_recording import RecordingFailed, WindowChoice, start_recording

    with start_recording(machine, window=WindowChoice(process="program"), output=tmp_path / "out",
                         options=RecordingOptions(ring_buffer_max_age_ms=0), description="Open the menu") as session:
        Recording.until(lambda: session.status()["frames"] >= 4, 60)  # A process of its own.
        session.pause()
        assert session.status()["state"] == "paused"
        # A picture taken by the caller a moment ago goes to its own place in time.
        session.snapshot(picture(200), age_ms=100, note="from the caller")
        session.resume()
    status = session.status()
    assert (status["state"], status["stop_reason"], status["actions"]) == ("finished", "requested", 1)
    assert status["overlay_error"].startswith("not shown: ")  # The texts arrived, the fake draws nothing.
    events = rows(session.path, "action_events.jsonl")
    assert [row["type"] for row in events] == ["mouse_click", "snapshot"]
    records = rows(session.path, "action_frame_index.jsonl")
    assert [row["phase"] for row in records] == [
        "session_start", "before", "action", "after", "snapshot", "session_stop"]
    assert all((session.path / row["path"]).is_file() for row in records)
    manifest = json.loads((session.path / "manifest.json").read_text(encoding="utf-8"))
    assert (manifest["state"], manifest["description"], manifest["window"]["title"]) == (
        "finished", "Open the menu", "Program")
    with pytest.raises(RecordingFailed) as ended:
        session.pause()
    assert ended.value.code == "recording_ended"

    with pytest.raises(RecordingFailed) as missing:
        start_recording(machine, window=WindowChoice(process="missing"), output=tmp_path / "out")
    assert missing.value.code == "window_not_found"


@WINDOWS
def test_a_lost_connection_keeps_what_was_recorded(machine, tmp_path):
    from screph_action_recording import WindowChoice, start_recording

    session = start_recording(machine, window=WindowChoice(process="program"), output=tmp_path,
                              options=RecordingOptions(ring_buffer_max_age_ms=0))
    Recording.until(lambda: session.status()["frames"] >= 4, 60)  # A process of its own.
    session._link.process.kill()
    assert session.wait(60)
    manifest = json.loads((session.path / "manifest.json").read_text(encoding="utf-8"))
    assert (session.state, manifest["state"], manifest["action_count"]) == ("interrupted", "interrupted", 1)
    assert [row["type"] for row in rows(session.path, "action_events.jsonl")] == ["mouse_click"]


@WINDOWS
def test_a_background_recording_is_controlled_from_another_process(machine, tmp_path, monkeypatch):
    from screph_action_recording import RecordingFailed, WindowChoice
    from screph_action_recording import control

    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "profile"))
    started = control.start_background_recording(
        machine, window=WindowChoice(process="program"), output=tmp_path / "out")
    try:
        command = [sys.executable, "-B", "-m", "screph_action_recording", "status", started.id]
        shown = subprocess.run(command, capture_output=True, timeout=60, cwd=Path(__file__).resolve().parents[1])
        assert json.loads(shown.stdout)["folder"] == str(started.folder)
        found = control.find_recording(started.folder)
        assert found.pause()["state"] == "paused"
        assert control.read_manifest(started.folder)["state"] == "paused"
        assert found.describe("Two menus")["state"] == "paused"
        manifest = control.read_manifest(started.folder)
        assert (manifest["state"], manifest["description"]) == ("paused", "Two menus")
        assert found.snapshot(picture(5), note="mine")["frames"] >= 2
    finally:
        assert started.stop()["state"] == "finished"
    assert control.read_manifest(started.folder)["description"] == "Two menus"
    assert control.active_recordings() == []
    with pytest.raises(RecordingFailed) as nothing:
        control.find_recording()
    assert nothing.value.code == "no_recording"


def test_modules_for_another_machine_need_nothing_else(tmp_path):
    """The bundle is complete: no Qt, settings, projects or other parts of Screph."""
    from screph_action_recording.deploy import PACKAGES, bundle

    with ZipFile(io.BytesIO(bundle().archive)) as archive:
        archive.extractall(tmp_path)
    assert {path.name for path in tmp_path.iterdir()} == set(PACKAGES)
    script = f'''
import sys
sys.path.insert(0, {str(tmp_path)!r})
for name in ("PySide6", "runtime", "screen_selector", "screph_storage", "settings_core", "win32api", "PIL", "cv2"):
    sys.modules[name] = None
import screph_action_recording.node, screph_action_recording.recorder, screph_action_recording.overlay
import screph_process.windows_interactive
import screph_capture.win32_window_worker, screph_capture.win32_capture_native
import screph_action_recording
assert screph_action_recording.__file__.startswith({str(tmp_path)!r})
'''
    done = subprocess.run([sys.executable, "-I", "-c", script], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr


def test_the_clock_counts_only_active_time():
    clock = RecordingClock()
    clock.start()
    first = clock.now_ns()
    clock.pause()
    held = clock.elapsed_ms()
    time.sleep(0.05)
    assert clock.elapsed_ms() == held
    clock.resume()
    assert clock.elapsed_ms(first) == held
