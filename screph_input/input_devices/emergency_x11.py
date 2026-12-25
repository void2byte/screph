"""Passive X11 observer of the emergency and pause keys; nothing is grabbed, hidden or synthesized.

XInput 2 raw events reach this client whatever window has the focus, also while an
application grabs the keyboard, and need no right to read /dev/input. They carry the
device that produced them, so Screph's own virtual keyboard is told apart from
the operator's. Only the reserved keys are looked at, by their physical position.
"""
from __future__ import annotations

import select
import struct
import threading

from screph_process.linux_x11 import X11Connection, X11Error

from .emergency import EscapePressDetector
from .linux_desktop import require_x11_session
from .linux_x11_devices import OWN_NAMES, attached_devices
from .pause import PauseChordDetector

_HIERARCHY_CHANGED, _RAW_KEY_PRESS, _RAW_KEY_RELEASE = 11, 13, 14
_ALL_DEVICES, _ALL_MASTERS = 0, 1
# X keycodes on Linux are evdev key codes plus eight.
_RESERVED = {1 + 8: "escape", 29 + 8: "control_left", 97 + 8: "control_right", 56 + 8: "alt_left",
             100 + 8: "alt_right", 119 + 8: "pause", 31 + 8: "s", 20 + 8: "t"}
# Another thread's request on this connection may queue events without waking select.
_WAIT_SECONDS = 0.05


class X11EscapeObserver:
    def __init__(self, panic, pause_toggle):
        self._detector = EscapePressDetector(panic)
        self._pause_detector = PauseChordDetector(pause_toggle)
        self._ready = threading.Event()
        self._stop = threading.Event()
        self._thread = None
        self._error = None
        self._devices: dict[int, str] = {}

    def start(self):
        self._thread = threading.Thread(target=self._run, name="input-emergency-x11-keyboard", daemon=True)
        self._thread.start()
        if not self._ready.wait(3):
            raise RuntimeError("Emergency X11 keyboard observer startup timed out")
        if self._error is not None:
            raise RuntimeError(f"Emergency X11 keyboard observer unavailable: {self._error}") from self._error

    def _select_events(self, x11):
        xinput = x11.extension("XInputExtension")
        version = struct.unpack_from("<HH", x11.request(xinput, struct.pack("<HH", 2, 2), data=47), 8)
        if version < (2, 1):  # 2.0 withholds raw events while another client grabs the keyboard.
            raise X11Error("XInput 2.1 is required to observe the emergency keys")
        keys = 1 << _RAW_KEY_PRESS | 1 << _RAW_KEY_RELEASE
        x11.request(xinput, struct.pack("<IHHHHIHHI", x11.root, 2, 0, _ALL_DEVICES, 1, 1 << _HIERARCHY_CHANGED,
                                        _ALL_MASTERS, 1, keys), data=46, reply=False)  # XISelectEvents
        reply = x11.request(xinput, struct.pack("<I", x11.root), data=60)  # XIGetSelectedEvents
        count, = struct.unpack_from("<H", reply, 8)
        offset, selected = 32, {}
        for _ in range(count):
            device, words = struct.unpack_from("<HH", reply, offset)
            selected[device] = int.from_bytes(reply[offset + 4:offset + 4 + 4 * words], "little")
            offset += 4 + 4 * words
        if selected.get(_ALL_MASTERS, 0) & keys != keys:
            raise X11Error("The X server did not confirm the emergency key observation")
        return xinput

    def feed(self, event: bytes, x11, xinput: int):
        kind, = struct.unpack_from("<H", event, 8)
        if event[0] & 0x7F != 35 or event[1] != xinput:
            return
        if kind == _HIERARCHY_CHANGED:
            previous, self._devices = self._devices, attached_devices(x11)
            for device in previous.keys() - self._devices.keys():
                self._pause_detector.remove_device(device)
        elif kind in (_RAW_KEY_PRESS, _RAW_KEY_RELEASE):
            detail, source = struct.unpack_from("<IH", event, 16)
            key = _RESERVED.get(detail)
            if key is None or self._devices.get(source) in OWN_NAMES:
                return
            down = kind == _RAW_KEY_PRESS
            self._detector.feed(key, down)
            self._pause_detector.feed(key, down, device=source)

    def _run(self):
        x11 = None
        try:
            require_x11_session()
            x11 = X11Connection()
            xinput = self._select_events(x11)
            self._devices = attached_devices(x11)
            self._ready.set()
            while not self._stop.is_set():
                event = x11.poll_event()
                if event is None:
                    select.select([x11], [], [], _WAIT_SECONDS)
                else:
                    self.feed(event, x11, xinput)
        except BaseException as exc:
            self._error = exc
            self._ready.set()
        finally:
            if x11 is not None:
                x11.close()

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive() and self._error is None

    def assert_registration_owned(self):
        # Unlike Windows Raw Input, no other client can take this selection over.
        if not self.running:
            raise RuntimeError(f"Emergency X11 keyboard observation is unavailable: {self._error}")

    def close(self):
        self._stop.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(2)
            if self._thread.is_alive():
                raise RuntimeError("Emergency X11 keyboard observer is still stopping")
