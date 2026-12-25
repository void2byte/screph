"""Linux tty serial transport with exclusive ownership and bounded writes."""

from __future__ import annotations

import glob
import os
import select
import stat
import time

from .errors import InputEmulationError


def available_ports() -> list[dict[str, str]]:
    paths = set()
    for pattern in ("/dev/ttyACM*", "/dev/ttyUSB*", "/dev/serial/by-id/*"):
        paths.update(glob.glob(pattern))
    return [{"port": path} for path in sorted(paths) if os.path.exists(path)]


class LinuxSerialConnection:
    """115200/8N1 selected endpoint; never replay an uncertain partial packet."""

    def __init__(self, port: str):
        if not port.startswith("/dev/") or "\x00" in port or ".." in port.split("/"):
            raise InputEmulationError(f"Invalid Linux serial device path: {port!r}")
        self.port = port
        self._fd: int | None = None

    @property
    def is_open(self) -> bool:
        return self._fd is not None

    def open(self) -> None:
        import fcntl
        import termios

        if self.is_open:
            return
        fd = os.open(self.port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK | os.O_CLOEXEC)
        try:
            if not stat.S_ISCHR(os.fstat(fd).st_mode):
                raise InputEmulationError("Selected serial endpoint is not a character device")
            # Kernel tty exclusion plus process flock. No explicit modem-control
            # reset is sent; opening the tty can still affect hardware lines.
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.ioctl(fd, termios.TIOCEXCL)
            settings = termios.tcgetattr(fd)
            settings[0] = settings[1] = settings[3] = 0
            settings[2] = termios.CLOCAL | termios.CREAD | termios.CS8
            settings[4] = settings[5] = termios.B115200
            settings[6][termios.VMIN] = settings[6][termios.VTIME] = 0
            termios.tcsetattr(fd, termios.TCSANOW, settings)
        except BaseException:
            os.close(fd)
            raise
        self._fd = fd

    def write(self, packet: bytes) -> None:
        if self._fd is None:
            raise InputEmulationError("Serial connection is closed")
        deadline = time.monotonic() + 0.25
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([], [self._fd], [], remaining)[1]:
                raise InputEmulationError("Serial write timed out before packet delivery")
            try:
                if len(packet) < 2 or packet[1] not in (5, 7):
                    from .emergency import check_input_dispatch
                    check_input_dispatch()
                written = os.write(self._fd, packet)
            except BlockingIOError:
                continue  # No bytes were accepted; bounded readiness retry only.
            if written != len(packet):
                raise InputEmulationError(f"Serial write outcome is uncertain: bytes={written}/{len(packet)}")
            return

    def close(self) -> None:
        fd, self._fd = self._fd, None
        if fd is not None:
            os.close(fd)
