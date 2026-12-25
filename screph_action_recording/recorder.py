"""Records one window of this machine: input, frames and how they belong together."""

from __future__ import annotations

import ctypes
import heapq
import itertools
import logging
import os
import platform
import threading
import time

from .clock import RecordingClock
from .events import recording_command
from .guard import InputObserver, RecordingGuard, keys_held
from .input_events import InputEvents
from .options import RecordingOptions
from .sequence import ActionSequence, TakenFrame
from .win32_input import InputSourceError, Win32RawInput
from .window_source import WindowChoice, WindowFrames, WindowUnavailable, describe_window

logger = logging.getLogger(__name__)

_PAUSE_CODES = (0x11, 0x12, 0x50)  # Ctrl+Alt+P
# Every running Screph listens on a pipe with this prefix (screen_selector/tray/peer_channel.py).
SCREPH_PIPE_PREFIX = "screph-peer-"
# Ctrl+Alt+S+T pauses input emulation. A snapshot waits this long for the T.
_CHORD_WAIT_MS = 400
_USER_PRESENT_S = 1.5
_WATCH_S = 1.0
_PAUSED_LOOK_S = 0.1


def use_physical_pixels() -> None:
    """Window, pointer and frame coordinates must share one scale in this process."""
    if os.name == "nt":
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.SetProcessDpiAwarenessContext.argtypes = (ctypes.c_void_p,)
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # Per monitor, version 2.


def screph_is_running() -> bool:
    """A running Screph answers Ctrl+Alt+S itself and passes the chosen picture to the recording."""
    try:
        return any(name.startswith(SCREPH_PIPE_PREFIX) for name in os.listdir("\\\\.\\pipe\\"))
    except OSError:
        return False


class ActionRecorder:
    """Runs one recording on the thread that calls ``run``.

    ``sink`` receives the results: ``frame(index, picture) -> storage state``, ``event(row)``,
    ``record(row)`` and ``status(dict)``. ``pause``, ``resume``, ``snapshot`` and ``stop`` may be
    called from any thread.

    ``overlay`` is a ``RecordingOverlay`` or nothing: the recorder shows and closes it.
    With ``hotkeys`` Ctrl+Alt+S adds a frame and Ctrl+Alt+P pauses and continues the recording.
    ``snapshot_owner`` may tell that another program answers Ctrl+Alt+S now; then the recorder only
    leaves it out of the actions.

    The recorder must not share a process with Screph's input emulation: its emergency observer
    needs to be the only Raw Input keyboard owner there.
    """

    def __init__(self, choice: WindowChoice, sink, *, options: RecordingOptions | None = None,
                 include_automation: bool = False, automation_devices=(), hotkeys: bool = True,
                 snapshot_owner=None, overlay=None, frames=None, input_events=None, pause_keys_held=None):
        self.options = options or RecordingOptions()
        self.clock = RecordingClock()
        self.hotkeys = hotkeys
        self._snapshot_owner = snapshot_owner or (lambda: False)
        self._pause_keys_held = pause_keys_held or (lambda: keys_held(*_PAUSE_CODES))
        self._pause_keys_down = True
        self._sink = sink
        self._overlay = overlay
        self._wake = threading.Event()
        self._commands: list = []
        self._commands_lock = threading.Lock()
        self._due: list = []
        self._order = itertools.count()
        self._frames = frames or WindowFrames(choice, self.clock)
        self._guard = RecordingGuard(include_automation=include_automation)
        self._input = input_events or InputEvents(
            Win32RawInput, clock=self.clock, wake=self._wake.set, include_wheel=True,
            automation_devices=automation_devices, observe=InputObserver())
        self._sequence = ActionSequence(
            lambda: self.options, grab=self._frames.grab, store=self._store,
            elapsed_ms=self.clock.elapsed_ms, later=self._later,
            on_event=self._sink.event, on_record=self._sink.record, on_error=self._report_error)
        self.state = "new"
        self._frame_index = -1
        self._ring_at = 0.0
        self._watch_at = 0.0
        self._source_note = 0
        self._lost_reason = ""
        self._pending_snapshot: tuple[TakenFrame, int] | None = None
        self._chord_keys: set[str] = set()
        self._input_report: dict | None = None
        self._error = ""

    # Commands from any thread

    def pause(self) -> None:
        self._post(self._pause)

    def resume(self) -> None:
        self._post(self._resume)

    def snapshot(self, *, picture=None, age_ms: int = 0, details: dict | None = None) -> None:
        """Add a frame to the recording: a new one of the window, or the given picture.

        ``age_ms`` tells how long ago the picture was taken, ``details`` goes into its event row.
        """
        moment_ns = self.clock.now_ns() - max(0, age_ms) * 1_000_000
        self._post(lambda: self._take_snapshot(picture, moment_ns, details or {}))

    def stop(self) -> None:
        self._post(self._stop)

    def _post(self, command) -> None:
        with self._commands_lock:
            self._commands.append(command)
        self._wake.set()

    # The recording thread

    def run(self) -> None:
        """Record until ``stop``. Raises ``WindowUnavailable`` or ``InputSourceError`` at the start."""
        self._set_state("starting")
        try:
            self._frames.open()
            self._frames.find()
            self._frames.wait_for_picture()
            if self._overlay is not None:
                self._overlay.start()
                self._show_source()
            self.clock.start()
            self._input.start()
        except BaseException:
            self._close()
            raise
        try:
            self._set_state("recording")
            if self.options.capture_session_start_frame:
                self._sequence.phase_frame("session_start")
            while self.state != "stopping":
                self._wake.wait(self._wait_s())
                self._wake.clear()
                self._run_commands()
                for event in self._input.drain(self._accept):
                    self._sequence.handle(event)
                    self._run_due()
                self._run_due()
                self._read_ring()
                self._read_pause_keys()
                self._watch()
            self._finish()
        finally:
            self._close()

    def _finish(self) -> None:
        self._sequence.cancel_delayed()
        self._settle_snapshot()
        self._sequence.flush("recording_stop")
        if self.options.capture_session_stop_frame:
            self._sequence.phase_frame("session_stop")
        self.clock.pause()

    def _close(self) -> None:
        self._input_report = self._input.diagnostics()
        try:
            self._input.stop()
        finally:
            if self._overlay is not None:
                self._overlay.close()
            self._frames.close()
            self._set_state("stopped")

    def _run_commands(self) -> None:
        with self._commands_lock:
            commands, self._commands = self._commands, []
        for command in commands:
            command()

    def _pause(self) -> None:
        if self.state != "recording":
            return
        self._sequence.cancel_delayed()
        self._settle_snapshot()
        self._sequence.flush("pause")
        self._sequence.ring.clear()
        self._forget_held_input()
        self._input.pause()
        self.clock.pause()
        self._pause_keys_down = True  # They may still be held: only the next press continues.
        self._set_state("paused")

    def _resume(self) -> None:
        if self.state != "paused":
            return
        self._forget_held_input()
        self.clock.resume()
        self._input.resume()
        self._set_state("recording")

    def _forget_held_input(self) -> None:
        self._sequence.release_keys()
        self._guard.release_all()
        self._chord_keys.clear()

    def _stop(self) -> None:
        if self.state in {"recording", "paused"}:
            self._set_state("stopping")

    # Input

    def _accept(self, event: dict) -> dict | None:
        if self.hotkeys and self._command_chord(event):
            return None
        return self._guard.accept(event, window=self._frames.window)

    def _read_pause_keys(self) -> None:
        """A paused recording reads no input, so it looks only at the keys that continue it."""
        if self.state != "paused" or not self.hotkeys:
            return
        held = self._pause_keys_held()
        if held and not self._pause_keys_down:
            self._resume()
        self._pause_keys_down = held

    def _command_chord(self, event: dict) -> bool:
        """Answer a combination that is for the recorder, whatever window has the focus."""
        key = event.get("key")
        if event["type"] == "key_up":
            ours = key in self._chord_keys
            self._chord_keys.discard(key)
            return ours
        if event["type"] != "key_down":
            return False
        if key in self._chord_keys:
            return True
        command = recording_command(key, {*(event.get("modifiers") or ()), *self._chord_keys})
        if not command:
            return False
        self._sequence.forget_combination()
        if command == "pause":
            self._pause()
            return True
        if command == "input_pause":
            self._pending_snapshot = None  # The S before it asked for no frame.
        else:
            frame = None if self._snapshot_owner() else self._frames.grab()
            if frame is not None:
                self._pending_snapshot = pending = (frame, self.clock.elapsed_ms(event["event_ns"]))
                self._later(_CHORD_WAIT_MS, lambda: self._settle_snapshot(pending))
        self._chord_keys.add(key)
        return True

    def _settle_snapshot(self, expected=None) -> None:
        pending = self._pending_snapshot
        if pending is None or (expected is not None and pending is not expected):
            return
        self._pending_snapshot = None
        frame, moment = pending
        self._add_snapshot(frame, moment, requested_by="hotkey")

    def _take_snapshot(self, picture, moment_ns: int, details: dict) -> None:
        if self.state in {"recording", "paused"}:
            frame = TakenFrame(picture, {"capture_provenance": "supplied"}) if picture is not None else None
            self._add_snapshot(frame, self.clock.elapsed_ms(moment_ns), **details)

    def _add_snapshot(self, frame: TakenFrame | None, moment: int, **details) -> None:
        if self._sequence.snapshot(frame, time_ms=moment, **details) is not None and self._overlay is not None:
            self._overlay.saved()
        self._report_status()

    # Frames

    def _store(self, frame: TakenFrame) -> tuple[int, dict]:
        self._frame_index += 1
        if self._overlay is not None:
            self._overlay.blink()
        return self._frame_index, self._sink.frame(self._frame_index, frame.image)

    def _read_ring(self) -> None:
        if (self.state != "recording" or self.options.capture_before_strategy != "ring_buffer"
                or time.perf_counter() < self._ring_at or not self._user_present()):
            return
        self._sequence.ring_tick()
        self._ring_at = time.perf_counter() + max(20, self.options.ring_buffer_interval_ms) / 1000

    def _user_present(self) -> bool:
        """Frames kept for a possible action are read only while somebody uses the input devices."""
        last = max(self._input.source.last_user_ns, self._input.source.ready_ns)
        return self.clock.now_ns() - last < _USER_PRESENT_S * 1_000_000_000

    # Timing

    def _later(self, delay_ms: int, callback) -> None:
        heapq.heappush(self._due, (time.perf_counter() + delay_ms / 1000, next(self._order), callback))

    def _run_due(self) -> None:
        while self._due and self._due[0][0] <= time.perf_counter():
            heapq.heappop(self._due)[2]()

    def _wait_s(self) -> float:
        now = time.perf_counter()
        moments = [self._watch_at]
        if self.state == "paused" and self.hotkeys:
            moments.append(now + _PAUSED_LOOK_S)
        if self._due:
            moments.append(self._due[0][0])
        if (self.state == "recording" and self.options.capture_before_strategy == "ring_buffer"
                and self._user_present()):
            moments.append(self._ring_at)
        return max(0.0, min(moments) - now)

    # Condition of the source

    def _watch(self) -> None:
        if time.perf_counter() < self._watch_at:
            return
        self._watch_at = time.perf_counter() + _WATCH_S
        if self._input.source.error or not self._input.source.alive:
            raise InputSourceError("failed", self._input.source.error or "the input thread ended")
        if self._frames.window is None:
            if not self._lost_reason:
                self._lost_reason = self._frames.unavailable or "window_unavailable"
                self._note_source("source_lost", reason=self._lost_reason)
            self._frames.grab()
        if self._lost_reason and self._frames.window is not None:
            self._lost_reason = ""
            self._note_source("source_restored", window=describe_window(self._frames.window))
        self._show_source()
        self._report_status()

    def _show_source(self) -> None:
        if self._overlay is not None:
            window = self._frames.window
            self._overlay.follow(window.reference.native_id if window is not None else None)

    def _note_source(self, event_type: str, **details) -> None:
        self._source_note += 1
        moment = self.clock.elapsed_ms()
        self._sink.event({"event_id": f"src_{self._source_note:06d}", "action_id": "", "type": event_type,
                          "time_ms": moment, "time_seconds": round(moment / 1000, 3),
                          "source": "recorder", **details})

    def _set_state(self, state: str) -> None:
        self.state = state
        if self._overlay is not None:
            self._overlay.set_state(state)
        self._report_status()

    def _report_error(self, stage: str, error: Exception) -> None:
        self._error = f"{stage}: {error}"
        self._report_status()

    def _report_status(self) -> None:
        self._sink.status(self.status())

    def status(self) -> dict:
        window = self._frames.last_window
        read = self._frames.frames_read
        return {
            "state": self.state,
            "elapsed_ms": self.clock.elapsed_ms(),
            "window": describe_window(window) if window is not None else None,
            "window_unavailable": self._frames.unavailable,
            "frame_count": self._frame_index + 1,
            "skipped_events": dict(self._guard.skipped),
            "frames_read": read,
            "frame_read_ms": round(self._frames.read_ms / read, 1) if read else 0,
            "input": self._input_report or self._input.diagnostics(),
            "overlay_error": self._overlay.error if self._overlay is not None else "",
            "error": self._error,
        }

    def summary(self) -> dict:
        """What the manifest tells about how the recording was made."""
        status = self.status()
        return {
            "machine": {"name": platform.node(), "system": platform.platform()},
            "window": status["window"],
            "options": self.options.to_dict(),
            "event_stream": status["input"],
            "skipped_events": status["skipped_events"],
            "capture": {"frames_read": status["frames_read"], "frame_read_ms": status["frame_read_ms"]},
        }


__all__ = ["ActionRecorder", "use_physical_pixels", "WindowUnavailable", "InputSourceError"]
