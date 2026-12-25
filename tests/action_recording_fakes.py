"""A recorded window, its input and its overlay for the tests of screph_action_recording.

Run as a program it is a node of another machine whose window and input are scripted. It stays free
of pytest: the tests start it as a separate process.
"""

from __future__ import annotations

from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from screph_action_recording.sequence import TakenFrame


def picture(value: int = 0, width: int = 8, height: int = 4):
    return SimpleNamespace(width=width, height=height, stride=width * 3, pixel_format="bgr8",
                           pixels=bytes([value % 256]) * (width * 3 * height))


class NativeInput:
    """A native source driven by the test."""

    provider = "test_input"
    error, unread_events, thread_id = "", 0, 1
    started_ns = ready_ns = last_message_ns = last_event_ns = last_user_ns = 0

    def __init__(self, deliver, **_options):
        self.deliver, self.alive, self.enabled = deliver, False, False

    def start(self, timeout=2.0):
        self.alive = self.enabled = True

    def stop(self, timeout=1.0):
        self.alive = self.enabled = False


def window(pid=7, handle=70):
    return SimpleNamespace(process_id=pid, reference=SimpleNamespace(native_id=handle))


class Window:
    """Stands in for the captured window: a new picture on every read."""

    def __init__(self, clock):
        self.clock, self.window, self.last_window = clock, None, None
        self.unavailable, self.frames_read, self.read_ms, self.available = "", 0, 0.0, True

    def open(self):
        pass

    def find(self):
        rect = SimpleNamespace(left=0, top=0, width=8, height=4)
        self.window = self.last_window = SimpleNamespace(
            process_id=7, title="Program", class_name="c", minimized=False, rect=rect,
            reference=SimpleNamespace(native_id=70))

    def wait_for_picture(self):
        pass

    def grab(self):
        if not self.available:
            self.window, self.unavailable = None, "window_minimized"
            return None
        if self.window is None:
            self.find()
            self.unavailable = ""
        self.frames_read += 1
        return TakenFrame(picture(self.frames_read), content_ms=self.clock.elapsed_ms(), key=self.frames_read)

    def close(self):
        self.window = None


class Overlay:
    """Keeps what the recorder shows instead of drawing it on the screen of the person who runs the tests."""

    def __init__(self, texts=None, *, notice_seconds=0.0):
        self.calls, self.error = [], "" if texts is None else f"not shown: {texts['title']}"

    def start(self):
        self.calls.append("start")

    def close(self):
        self.calls.append("close")

    def blink(self):
        self.calls.append("blink")

    def saved(self):
        self.calls.append("saved")

    def set_state(self, state):
        self.calls.append(state)

    def follow(self, native_id):
        if ("follow", native_id) != next((call for call in reversed(self.calls) if call[0] == "follow"), None):
            self.calls.append(("follow", native_id))


def _node() -> None:
    from screph_action_recording import node, overlay, recorder
    from screph_action_recording.input_events import InputEvents

    windows = []

    def build(choice, clock):
        found = Window(clock)
        windows.append(found)
        if choice.process == "missing":
            def find():
                raise recorder.WindowUnavailable("window_not_found", "The chosen window is not open")
            found.find = find
        return found

    def scripted(_source, **options):
        events = InputEvents(NativeInput, clock=options["clock"], wake=options["wake"])

        def click():
            # However slow the machine is, the click comes after the start frame and one more for "before".
            while not events.active or windows[0].frames_read < 2:
                events.source.ready_ns = events.clock.now_ns()  # Earlier frames are read for a present user.
                time.sleep(0.01)
            time.sleep(0.3)
            moment = events.clock.now_ns()
            for kind in ("mouse_button_down", "mouse_button_up"):
                events.push({"type": kind, "button": "left", "x": 1, "y": 2, "event_ns": moment})
        threading.Thread(target=click, daemon=True).start()
        return events

    recorder.WindowFrames, recorder.InputEvents, overlay.RecordingOverlay = build, scripted, Overlay
    recorder.InputObserver = recorder.use_physical_pixels = lambda: None
    node.main()


if __name__ == "__main__":
    _node()
