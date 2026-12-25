"""Explicit Linux kernel uinput backend; no XTest or userspace input fallback.

ABI: https://docs.kernel.org/input/uinput.html and Linux UAPI uinput.h/input.h.
The device names say what they are; vendor and product stay zero. This module
waits until the kernel's event nodes exist; ``linux_x11_devices`` observes that
the X server has opened them, and the target's reaction remains the calling
program's separate postcondition. The kernel destroys a device whose owner ended
for any reason and releases whatever it still held.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import platform
import re
import select
import stat
import struct
import sys
import threading
import time

from .errors import InputCancelled, InputEmulationError
from .linux_x11_devices import KEYBOARD_NAME, MOUSE_NAME

BUS_VIRTUAL = 6
EV_SYN, EV_KEY, EV_REL = 0, 1, 2
REL_X, REL_Y, REL_HWHEEL, REL_WHEEL = 0, 1, 6, 8
UI_DEV_CREATE, UI_DEV_DESTROY = 0x5501, 0x5502
UI_SET_EVBIT, UI_SET_KEYBIT, UI_SET_RELBIT = 0x40045564, 0x40045565, 0x40045566
_SETUP = struct.Struct("<HHHH80sI")
UI_DEV_SETUP = 0x40000000 | (_SETUP.size << 16) | 0x5503
_SYSNAME_SIZE = 64
UI_GET_SYSNAME = 0x80000000 | (_SYSNAME_SIZE << 16) | 0x552C
# Linux x86_64/aarch64 use two 64-bit kernel time fields. Native Windows long
# is 32 bits even on a 64-bit host, so encode the Linux widths explicitly.
INPUT_EVENT = struct.Struct("<qqHHi")
_SUPPORTED_MACHINES = {"x86_64", "amd64", "aarch64", "arm64"}
_SYSFS_INPUT_ROOT = Path("/sys/devices/virtual/input")
_EVENT_DEVICE_ROOT = Path("/dev/input")
_DISCOVERY_TIMEOUT = 3.0
ACCESS_SCRIPT = Path(__file__).resolve().parents[1] / "linux_access" / "install_uinput_access.sh"

_ASCII = {}
for _letters, _codes in (("qwertyuiop", range(16, 26)), ("asdfghjkl", range(30, 39)),
                         ("zxcvbnm", range(44, 51)), ("1234567890", range(2, 12))):
    _ASCII.update(zip(_letters, _codes))
_ASCII.update({"-": 12, "=": 13, "[": 26, "]": 27, ";": 39, "'": 40,
               "`": 41, "\\": 43, ",": 51, ".": 52, "/": 53, " ": 57})
_SHIFTED = dict(zip('!@#$%^&*()_+{}:"~|<>?', "1234567890-=[];'`\\,./", strict=True))
_SPECIAL = {128: 29, 129: 42, 130: 56, 131: 125,
            132: 97, 133: 54, 134: 100, 135: 126, 176: 28, 177: 1, 178: 14,
            179: 15, 193: 58, 209: 110, 210: 102, 211: 104, 212: 111,
            213: 107, 214: 109, 215: 106, 216: 105, 217: 108, 218: 103}
_SPECIAL.update({194 + index: code for index, code in enumerate((*range(59, 69), 87, 88))})
_MODIFIERS = {_SPECIAL[key] for key in range(128, 136)}
_BUTTONS = {1: 272, 2: 273, 4: 274, 8: 275, 16: 276}


def physical_keys(key: int) -> tuple[int, ...]:
    """Map current shared API key codes to evdev keys before sending anything."""
    if key in _SPECIAL:
        return (_SPECIAL[key],)
    char = chr(key) if 0 <= key <= 255 else ""
    if "A" <= char <= "Z":
        return (42, _ASCII[char.lower()])
    if char in _SHIFTED:
        return (42, _ASCII[_SHIFTED[char]])
    if char in _ASCII:
        return (_ASCII[char],)
    raise InputEmulationError(f"uinput does not support shared key code {key!r}")


@dataclass(frozen=True)
class UinputProbe:
    ready: bool
    detail: str


def probe_uinput(path: str = "/dev/uinput") -> UinputProbe:
    """Passive probe: never open or create a virtual input device."""
    if not sys.platform.startswith("linux"):
        return UinputProbe(False, "uinput requires Linux")
    if (platform.machine().lower() not in _SUPPORTED_MACHINES
            or struct.calcsize("P") != 8 or sys.byteorder != "little"):
        return UinputProbe(False, "uinput supports the Linux x86_64/aarch64 little-endian ABI only")
    try:
        info = os.stat(path)
    except OSError as exc:
        return UinputProbe(False, f"Linux uinput device is unavailable: {exc}; load the kernel module and set "
                                  f"access once with: sudo sh {ACCESS_SCRIPT}")
    if not stat.S_ISCHR(info.st_mode):
        return UinputProbe(False, "Linux uinput endpoint is not a character device")
    if not os.access(path, os.W_OK):
        return UinputProbe(False, "Write access to /dev/uinput is denied. Do not run the program as root; give this "
                                  f"user access once with: sudo sh {ACCESS_SCRIPT}")
    return UinputProbe(True, "uinput endpoint is visible and writable; device discovery and X server acceptance remain execution gates")


def _wait(seconds: float, cancel_event: threading.Event | None) -> None:
    if cancel_event is None:
        time.sleep(seconds)
    elif cancel_event.wait(seconds):
        raise InputCancelled("uinput device discovery was cancelled")


class LinuxUinputTransport:
    """One keyboard and one pointer; bounded writes and explicit held-state release."""

    def __init__(self):
        self._keyboard_fd = self._mouse_fd = None
        self._sysnames: dict[int, str] = {}
        self._ready = False
        self._keys: dict[int, tuple[int, ...]] = {}
        self._buttons: set[int] = set()

    @property
    def is_open(self) -> bool:
        return self._ready and self._keyboard_fd is not None and self._mouse_fd is not None

    @staticmethod
    def _destroy_fd(fd: int, *, created: bool = True) -> list[str]:
        failures = []
        if created:
            try:
                import fcntl
                fcntl.ioctl(fd, UI_DEV_DESTROY)
            except Exception as exc:
                failures.append(f"destroy fd {fd}: {exc}")
        try:
            os.close(fd)
        except Exception as exc:
            failures.append(f"close fd {fd}: {exc}")
        return failures

    def _create(self, name: bytes, *, mouse: bool) -> tuple[int, str]:
        import fcntl

        fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK | os.O_CLOEXEC)
        created = False
        try:
            fcntl.ioctl(fd, UI_SET_EVBIT, EV_KEY)
            for code in sorted(_BUTTONS.values() if mouse else {*_ASCII.values(), *_SPECIAL.values()}):
                fcntl.ioctl(fd, UI_SET_KEYBIT, code)
            if mouse:
                fcntl.ioctl(fd, UI_SET_EVBIT, EV_REL)
                for code in (REL_X, REL_Y, REL_WHEEL, REL_HWHEEL):
                    fcntl.ioctl(fd, UI_SET_RELBIT, code)
            fcntl.ioctl(fd, UI_DEV_SETUP, _SETUP.pack(BUS_VIRTUAL, 0, 0, 1, name, 0))
            fcntl.ioctl(fd, UI_DEV_CREATE)
            created = True
            sysname_buffer = bytearray(_SYSNAME_SIZE)
            fcntl.ioctl(fd, UI_GET_SYSNAME, sysname_buffer, True)
            sysname = bytes(sysname_buffer).split(b"\0", 1)[0].decode("ascii")
            if re.fullmatch(r"input[0-9]+", sysname) is None:
                raise InputEmulationError(f"uinput returned an invalid owned device name: {sysname!r}")
            return fd, sysname
        except BaseException as exc:
            failures = self._destroy_fd(fd, created=created)
            if failures:
                raise InputEmulationError("uinput creation failed with unconfirmed cleanup: " + "; ".join(failures)) from exc
            raise

    def event_nodes(self) -> dict[str, str]:
        """Event node of each owned device ("keyboard", "mouse") whose udev node already exists."""
        nodes = {}
        for role, fd in (("keyboard", self._keyboard_fd), ("mouse", self._mouse_fd)):
            for event in (_SYSFS_INPUT_ROOT / self._sysnames[fd]).glob("event*") if fd in self._sysnames else ():
                if re.fullmatch(r"event[0-9]+", event.name) is None:
                    continue
                try:
                    major, minor = map(int, (event / "dev").read_text(encoding="ascii").strip().split(":"))
                    info = os.stat(_EVENT_DEVICE_ROOT / event.name)
                except (OSError, ValueError):
                    continue
                if (stat.S_ISCHR(info.st_mode) and os.major(info.st_rdev) == major
                        and os.minor(info.st_rdev) == minor):
                    nodes[role] = f"/dev/input/{event.name}"
                    break
        return nodes

    def _wait_for_discovery(self, cancel_event: threading.Event | None) -> None:
        deadline = time.monotonic() + _DISCOVERY_TIMEOUT
        while len(self.event_nodes()) != 2:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise InputEmulationError("Owned uinput event devices were not discovered before the timeout")
            _wait(min(0.05, remaining), cancel_event)

    def open(self, *, cancel_event: threading.Event | None = None) -> None:
        if self.is_open:
            return
        probe = probe_uinput()
        if not probe.ready:
            raise InputEmulationError(probe.detail)
        try:
            _wait(0, cancel_event)
            fd, sysname = self._create(KEYBOARD_NAME.encode("ascii"), mouse=False)
            self._keyboard_fd, self._sysnames[fd] = fd, sysname
            _wait(0, cancel_event)
            fd, sysname = self._create(MOUSE_NAME.encode("ascii"), mouse=True)
            self._mouse_fd, self._sysnames[fd] = fd, sysname
            self._wait_for_discovery(cancel_event)
            self._ready = True
        except BaseException as exc:
            try:
                self.close(send_release=False)
            except Exception as cleanup_error:
                raise InputEmulationError(f"uinput open failed; cleanup is unconfirmed: {cleanup_error}") from exc
            raise

    def _require_open(self) -> None:
        if not self.is_open:
            raise InputEmulationError("uinput connection is closed or device discovery is incomplete")

    def _emit(self, fd: int | None, events: list[tuple[int, int, int]]) -> None:
        self._require_open()
        if not events:
            return
        packet = b"".join(INPUT_EVENT.pack(0, 0, *event) for event in [*events, (EV_SYN, 0, 0)])
        deadline = time.monotonic() + 0.25
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([], [fd], [], remaining)[1]:
                raise InputEmulationError("uinput write timed out; input outcome is uncertain")
            try:
                if not all(kind == EV_KEY and value == 0 for kind, code, value in events):
                    from .emergency import check_input_dispatch
                    check_input_dispatch()
                written = os.write(fd, packet)
            except BlockingIOError:
                continue  # No accepted bytes; never replay a partial packet.
            except OSError as exc:
                raise InputEmulationError(f"uinput write failed; input outcome is uncertain: {exc}") from exc
            if written != len(packet):
                raise InputEmulationError(f"uinput partial write; input outcome is uncertain: {written}/{len(packet)} bytes")
            return

    def key_down(self, key: int) -> None:
        codes = physical_keys(key)
        self._require_open()
        if key in self._keys:
            return
        held = {code for codes in self._keys.values() for code in codes}
        self._keys[key] = codes  # Keep attempted presses for release after uncertain write.
        self._emit(self._keyboard_fd, [(EV_KEY, code, 1) for code in codes if code not in held])

    def key_up(self, key: int) -> None:
        codes = self._keys.get(key)
        if codes is None:
            return
        remaining = {code for other, codes in self._keys.items() if other != key for code in codes}
        self._emit(self._keyboard_fd, [(EV_KEY, code, 0) for code in reversed(codes) if code not in remaining])
        del self._keys[key]

    def mouse_button(self, button: int, down: bool) -> None:
        if button not in _BUTTONS:
            raise InputEmulationError(f"Unsupported uinput mouse button: {button!r}")
        self._require_open()
        if down and button in self._buttons:
            return
        if down:
            self._buttons.add(button)
        self._emit(self._mouse_fd, [(EV_KEY, _BUTTONS[button], int(down))])
        if not down:
            self._buttons.discard(button)

    def move_relative(self, dx: int, dy: int) -> None:
        self._emit(self._mouse_fd, [(EV_REL, REL_X, dx), (EV_REL, REL_Y, dy)])

    def scroll(self, vertical: int, horizontal: int) -> None:
        self._emit(self._mouse_fd, [(EV_REL, REL_WHEEL, vertical), (EV_REL, REL_HWHEEL, horizontal)])

    def release_all(self) -> None:
        failures = []
        held = {code for codes in self._keys.values() for code in codes}
        key_events = [(EV_KEY, code, 0) for code in sorted(held, key=lambda code: (code in _MODIFIERS, code))]
        for fd, events in ((self._keyboard_fd, key_events),
                           (self._mouse_fd, [(EV_KEY, _BUTTONS[b], 0) for b in sorted(self._buttons)])):
            if events:
                try:
                    self._emit(fd, events)
                except Exception as exc:
                    failures.append(str(exc))
        if failures:
            raise InputEmulationError("uinput held-state release is unconfirmed: " + "; ".join(failures))
        self._keys.clear()
        self._buttons.clear()

    def close(self, *, send_release: bool = True) -> None:
        failures = []
        try:
            if send_release:
                self.release_all()
        except Exception as exc:
            failures.append(str(exc))
        self._ready = False
        for field in ("_keyboard_fd", "_mouse_fd"):
            fd = getattr(self, field)
            setattr(self, field, None)
            if fd is not None:
                failures.extend(self._destroy_fd(fd))
        self._sysnames.clear()
        self._keys.clear()
        self._buttons.clear()
        if failures:
            raise InputEmulationError("uinput closed with unconfirmed cleanup: " + "; ".join(failures))
