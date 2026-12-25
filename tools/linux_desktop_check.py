"""Check screph_capture and screph_input on a real Linux X11 desktop.

    python tools/linux_desktop_check.py read    nothing is clicked, typed, created or shown
    python tools/linux_desktop_check.py live    takes the pointer and the keyboard for about a minute

``live`` opens its own window, activates it and sends every input into it; what
the window received is compared with what was sent. The operator's keys are
imitated through XTEST, a different device from the virtual ones. Needs
numpy, Pillow and defusedxml, and for ``live`` write access to /dev/uinput
(screph_input/linux_access). The exit code is the number of failed checks.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import signal
import statistics
import struct
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

CONFIG = dict(actuation_mode="live", allow_live_actuation=True, allowed_input_backends=["uinput"])
TEXT = "Hello, SCREPH 2026! [a-z] {A:Z} /path_1.txt"
failed = 0


def check(name, passed, detail=""):
    global failed
    failed += not passed
    print(f"[{'ok' if passed else 'FAIL'}] {name}" + (f": {detail}" if detail != "" else ""), flush=True)
    return passed


def milliseconds(action, count=30):
    times = []
    for _ in range(count):
        started = time.perf_counter()
        action()
        times.append((time.perf_counter() - started) * 1000)
    return f"median {statistics.median(times):.1f} ms, worst {max(times):.1f} ms over {count}"


class CheckWindow:
    """A managed window that repaints itself continuously and records the input it receives."""

    title, size = "Screph input check", (640, 400)

    def __init__(self):
        from screph_process.linux_x11 import ATOM, X11Connection
        self.x11 = X11Connection()
        self.window = self.x11.generate_id()
        events = 1 | 2 | 1 << 2 | 1 << 3 | 1 << 6 | 1 << 17  # keys, buttons, motion, structure
        self.x11.request(1, struct.pack("<IIhhHHHHIIII", self.window, self.x11.root, 200, 200, *self.size, 0, 1, 0,
                                        0x2 | 0x800, 0x204060, events), reply=False)  # CreateWindow
        raw = self.title.encode()
        for name, kind, data in (("_NET_WM_NAME", self.x11.atom("UTF8_STRING"), raw),
                                 ("WM_CLASS", 31, b"screph-check\0ScrephCheck\0")):
            self.x11.request(18, struct.pack("<IIIB3xI", self.window, self.x11.atom(name), kind, 8, len(data)) + data,
                             reply=False)
        self.x11.request(18, struct.pack("<IIIB3xI", self.window, self.x11.atom("WM_PROTOCOLS"), ATOM, 32, 1)
                         + struct.pack("<I", self.x11.atom("WM_DELETE_WINDOW")), reply=False)
        self.x11.request(8, struct.pack("<I", self.window), reply=False)  # MapWindow
        self.keys, self.buttons, self.motion = [], [], []
        self.paint = True
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self):
        color = 0
        while not self._stop.wait(0.005):
            while (event := self.x11.poll_event()) is not None:
                kind, detail = event[0] & 0x7F, event[1]
                if kind in (2, 3):
                    self.keys.append((detail, kind == 2))
                elif kind in (4, 5):
                    self.buttons.append((detail, kind == 4))
                elif kind == 6:
                    self.motion.append(struct.unpack_from("<hh", event, 24))
            if self.paint:
                color = (color + 1) % 200
                self.x11.request(2, struct.pack("<III", self.window, 0x2, 0x204000 + color), reply=False)
                self.x11.request(61, struct.pack("<IhhHH", self.window, 0, 0, 0, 0), reply=False)  # ClearArea

    def origin(self):
        return struct.unpack_from("<hh", self.x11.request(
            40, struct.pack("<IIhh", self.window, self.x11.root, 0, 0)), 12)

    def take(self):
        time.sleep(0.15)
        keys, buttons = list(self.keys), list(self.buttons)
        self.keys.clear(), self.buttons.clear(), self.motion.clear()
        return keys, buttons

    def close(self):
        self._stop.set()
        self._thread.join(2)
        self.x11.close()


def capture(session_window=None):
    """Time desktop and window frames; ``session_window`` is a title that must repaint."""
    from screph_capture import create_window_capture_session, enumerate_monitors
    from screph_capture.x11_desktop_backend import X11DesktopCaptureBackend

    monitor = next((item for item in enumerate_monitors() if item.primary), enumerate_monitors()[0])
    backend = X11DesktopCaptureBackend()
    frame = backend.capture_rect(monitor.rect)
    check("desktop frame", frame.pixels[3::4].count(255) == frame.width * frame.height,
          f"{frame.width}x{frame.height}, {milliseconds(lambda: backend.capture_rect(monitor.rect))}")
    backend.close()

    session = create_window_capture_session()

    def ask(ticket):
        result = ticket.wait(10)
        if result is None or not result.ok:
            raise RuntimeError(f"{ticket.operation}: {result.error_code if result else 'no answer'}")
        return result.value

    try:
        ask(session.open(timeout=10))
        rows = [row for row in ask(session.enumerate_windows(timeout=5)) if row.mapped and not row.minimized]
        for row in rows:
            print(f"     window 0x{row.reference.native_id:x} pid {row.process_id} {row.class_name!r} {row.title!r} "
                  f"{row.rect.width}x{row.rect.height}+{row.rect.left}+{row.rect.top}")
        check("every listed window has its process", all(row.process_id > 0 for row in rows))
        wanted = [row for row in rows if row.title == session_window] if session_window else rows
        for row in wanted:
            try:
                ask(session.select(row.reference))
                frame = ask(session.capture(timeout=5, frame_wait=.5))
                detail = milliseconds(lambda: ask(session.capture(timeout=5, frame_wait=.5)))
            except RuntimeError as error:
                check(f"window frame {row.title!r}", False, error)
                return None
            check(f"window frame {row.title!r}", (frame.packet.width, frame.packet.height) == (row.rect.width, row.rect.height),
                  detail)
        if session_window:
            stamps = []
            for _ in range(20):
                boundary = time.monotonic_ns()
                stamps.append((ask(session.capture(timeout=5, after_ns=boundary, frame_wait=.5)).packet.captured_at_ns
                               - boundary) / 1e6)
            check("frames drawn after a boundary", min(stamps) > 0, f"drawn {statistics.median(stamps):.1f} ms after it")
            return frame
    finally:
        session.request_close()
        session.retry_cleanup(timeout=5)


def read():
    from screph_input.input_devices import desktop, linux_keyboard_layout, linux_uinput, linux_x11_devices
    from screph_input.input_devices.emergency_x11 import X11EscapeObserver
    from screph_input.input_devices.errors import InputEmulationError
    from screph_input.input_devices.linux_desktop import desktop_connection

    probe = linux_uinput.probe_uinput()
    check("write access to /dev/uinput", probe.ready, probe.detail)
    check("pointer position", desktop.cursor_position() is not None,
          f"{desktop.cursor_position()}, {milliseconds(desktop.cursor_position, 200)}")
    print("     monitors", [(item["id"], item["rect"], item["is_primary"]) for item in desktop.list_monitors()])
    active = desktop.foreground_identity()
    check("active window", active is None or desktop.window_identity(active[0]) == active, active)
    print("     idle", round(desktop.idle_seconds(), 1), "s, held", desktop.input_activity()[1])
    with desktop_connection() as x11:
        devices = linux_x11_devices.attached_devices(x11)
    check("the X server opened physical devices", any("XTEST" not in name for name in devices.values()), devices)
    for layout in ("en_US", "ru_RU"):
        try:
            linux_keyboard_layout.capture_text_layout(layout)
            print("     text layout", layout, "is active")
        except InputEmulationError as error:
            print("     text layout", layout, "-", error)
    observer = X11EscapeObserver(print, print)
    observer.start()
    check("emergency keys are observed", observer.running)
    observer.close()
    capture()


def xtest(x11, kind, detail=0, x=0, y=0):
    """An event of the operator's side: 2/3 key, 4/5 button, 6 motion (absolute)."""
    x11.request(x11.extension("XTEST"), struct.pack("<BBHII8xhh8x", kind, detail, 0, 0, x11.root, x, y), data=2, reply=False)


def wait_for(condition, seconds=3.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return bool(condition())


def check_killed_process():
    """A process killed while it holds a key: the kernel removes its device and releases the key."""
    from screph_input.input_devices.linux_desktop import desktop_connection
    child = subprocess.Popen([sys.executable, __file__, "hold"])
    with desktop_connection() as x11:
        def shift_held():
            return bool(x11.request(44)[8 + 50 // 8] >> 50 % 8 & 1)  # QueryKeymap, left Shift
        seen = wait_for(shift_held, 15)  # its own devices and warning come first
        child.send_signal(signal.SIGKILL)
        child.wait(5)
        check("a killed process leaves no key held", seen and wait_for(lambda: not shift_held()), f"seen held: {seen}")


def hold():
    """The child of that check: one Shift press that would last half a minute."""
    import screph_input
    screph_input.create_gui_actuator(CONFIG).press_key("SHIFT", 30_000)


def live():
    import screph_input
    from screph_input.input_devices import desktop, linux_desktop, linux_keyboard_layout, linux_x11_devices
    from screph_input.input_devices.emergency import input_safety_coordinator
    from screph_input.settings import default_input_emulation_settings, save_input_emulation_settings

    os.environ["SCREPH_CONFIG_DIR"] = tempfile.mkdtemp(prefix="screph-check-")
    save_input_emulation_settings({**default_input_emulation_settings(), "connection_mode": "uinput"})
    ready = screph_input.preflight_gui_actuation(CONFIG)
    if not check("preflight", ready.ready, ready.detail):
        return
    window = CheckWindow()
    actuator = None
    try:
        check("the window is shown", wait_for(lambda: desktop.window_identity(window.window) is not None))
        identity = desktop.window_identity(window.window)
        check("activation through the window manager", linux_desktop.activate_window(identity), identity)
        left, top = window.origin()
        width, height = window.size
        inside = (left + 60, top + 60, width - 120, height - 120)
        actuator = screph_input.create_gui_actuator(CONFIG)
        safety = input_safety_coordinator()

        started = time.monotonic()
        point = actuator.move_to_area(inside)
        check("first movement after the warning", desktop.cursor_position() == tuple(point) or all(
            abs(a - b) <= 1 for a, b in zip(desktop.cursor_position(), point)),
            f"{time.monotonic() - started:.1f} s with device creation and the 4 s warning; path points {len(window.motion)}")
        with linux_desktop.desktop_connection() as x11:
            check("virtual devices in X", len(linux_x11_devices.own_devices(x11)) == 2, linux_x11_devices.own_devices(x11))
        check("warning is visible", safety._platform.assert_dispatch_ready() is None)

        window.take()
        for button, number in (("left", 1), ("middle", 2), ("right", 3), ("x1", 8), ("x2", 9)):
            actuator.click_area(inside, button=button, pause_before=.02, pause_after=.02)
            check(f"{button} click", window.take()[1] == [(number, True), (number, False)])
        for direction, number in (("up", 4), ("down", 5), ("left", 6), ("right", 7)):
            actuator.scroll(3, direction=direction)
            check(f"wheel {direction}", window.take()[1] == [(number, True), (number, False)] * 3)
        actuator.click_area(inside, modifiers=("CTRL",))
        keys, buttons = window.take()
        check("Ctrl+click", keys == [(37, True), (37, False)] and len(buttons) == 2)
        actuator.drag_from_to((left + 80, top + 80, 1, 1), (left + 400, top + 250, 1, 1), duration=.4)
        check("drag", window.take()[1] == [(1, True), (1, False)] and all(
            abs(a - b) <= 1 for a, b in zip(desktop.cursor_position(), (left + 400, top + 250))), desktop.cursor_position())

        actuator.type_text(TEXT)
        keys, _ = window.take()
        with linux_desktop.desktop_connection() as x11:
            keymap = linux_keyboard_layout._read_keymap(x11, 0x100)
        typed, shift = "", False
        for keycode, down in keys:
            if keycode == 50:
                shift = down
            elif down:
                typed += linux_keyboard_layout.keysym_text(keymap.symbol(keycode, 0, int(shift)))
        check("typed text", typed == TEXT, repr(typed))
        actuator.press_key("F5", 50)
        check("function key", window.take()[0] == [(71, True), (71, False)])
        actuator.press_hotkey(["CTRL", "SHIFT"], "A")
        check("hotkey", [key for key, down in window.take()[0] if down] == [37, 50, 38])

        frame = capture(window.title)
        if frame is not None:
            # The warning edges and caption lie above the desktop but not in the window's own surface.
            colors = {frame.packet.pixels[index + 1:index + 3] for index in range(0, len(frame.packet.pixels), 4004)}
            check("window frame holds the window only", len(colors) == 1, f"{len(colors)} colours")

        times = []
        for index in range(20):
            started = time.perf_counter()
            actuator.move_to_area((left + (100 if index % 2 else 500), top + 200, 1, 1))
            times.append(time.perf_counter() - started)
        check("recorded movement over 400 pixels", max(times) < 5, f"median {statistics.median(times):.2f} s")

        # The operator takes the pointer: input waits for five quiet seconds, then goes on.
        actuator.enable_cursor_takeover(pause_on_focus_loss=True)
        actuator.move_to_area(inside)
        time.sleep(.5)
        xtest(window.x11, 6, 0, left + 20, top + 20)
        check("operator movement pauses input", wait_for(lambda: safety.pause.requested.is_set()), safety.status().phase)
        started = time.monotonic()
        actuator.move_to_area(inside)
        check("input resumes after quiet", 4 < time.monotonic() - started < 12, f"{time.monotonic() - started:.1f} s")

        for _ in range(3):
            xtest(window.x11, 2, 9)
            xtest(window.x11, 3, 9)
        check("Escape x3 stops input", wait_for(lambda: safety.status().state == "latched"), safety.status().reason)
        check("input is released", wait_for(lambda: safety.status().release_status == "confirmed"), safety.status().release_status)
        try:
            actuator.press_key("F6", 50)
            check("no input after the stop", False)
        except Exception as error:
            check("no input after the stop", not window.take()[0], type(error).__name__)
        dialog = safety._platform.dialog_hwnd
        check("stop dialog is shown", wait_for(lambda: safety.describe_dialog()["visible"]))
        time.sleep(1)  # the window manager places it
        x, y = struct.unpack_from("<hh", window.x11.request(40, struct.pack("<IIhh", dialog, window.x11.root, 130, 87)), 12)
        xtest(window.x11, 6, 0, x, y)
        xtest(window.x11, 4, 1)
        xtest(window.x11, 5, 1)
        check("Continue is accepted", wait_for(lambda: safety.status().state == "ready"), safety.status().state)
    finally:
        if actuator is not None:
            actuator.close()
        window.close()
    with linux_desktop.desktop_connection() as x11:
        check("devices are gone after close", wait_for(lambda: not linux_x11_devices.own_devices(x11)))
    check_killed_process()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("mode", choices=("read", "live", "hold"))
    {"read": read, "live": live, "hold": hold}[parser.parse_args().mode]()
    print("failed checks:", failed)
    raise SystemExit(failed)
