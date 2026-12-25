"""Stdlib Linux PTY backend used only by the single-threaded owned worker.

The worker already leads the host-owned session. Its shell gets a separate
foreground process group in that same session, so shell job control cannot
escape the parent's session cleanup merely by creating another group.
"""
from __future__ import annotations

import codecs
import errno
import os
import signal
import struct
import subprocess
import threading

MAX_PENDING_INPUT_BYTES = 256 * 1024


class LinuxPty:
    def __init__(self, cols: int, rows: int):
        # Importing terminal/session/worker on Windows never imports POSIX-only
        # modules. The Linux backend is created after platform readiness.
        import fcntl
        import termios

        self._fcntl, self._termios = fcntl, termios
        self._cols, self._rows = cols, rows
        self._master = None
        self._process = None
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._read_eof = False
        self._input = bytearray()

    @property
    def pid(self) -> int:
        return int(self._process.pid)

    def spawn(self, executable: str, *, args: tuple[str, ...], cwd: str) -> bool:
        if os.getsid(0) != os.getpid() or os.getpgrp() != os.getpid():
            raise RuntimeError("Linux PTY requires the host-owned session leader")
        if threading.active_count() != 1:
            raise RuntimeError("Linux PTY must start before the worker control thread")
        master, slave = os.openpty()
        self._master = master
        try:
            os.set_blocking(master, False)
            self.set_size(self._cols, self._rows)
            # A master close may notify the session leader. This dedicated
            # worker must still publish its terminal frame; the shell resets
            # SIGHUP below, so interactive shell behavior stays normal.
            signal.signal(signal.SIGHUP, signal.SIG_IGN)
            signal.signal(signal.SIGTTOU, signal.SIG_IGN)
            self._fcntl.ioctl(slave, self._termios.TIOCSCTTY, 0)

            def foreground_child() -> None:
                # Popen has set process_group=0 before this callback. Only this
                # worker forks, before any control/output reader thread exists.
                signal.signal(signal.SIGTTOU, signal.SIG_IGN)
                os.tcsetpgrp(slave, os.getpgrp())
                signal.signal(signal.SIGTTOU, signal.SIG_DFL)
                signal.signal(signal.SIGHUP, signal.SIG_DFL)

            self._process = subprocess.Popen(
                [executable, *args], cwd=cwd, stdin=slave, stdout=slave, stderr=slave,
                close_fds=True, process_group=0, preexec_fn=foreground_child,
            )
            return True
        except Exception:
            self.close()
            raise
        finally:
            os.close(slave)

    def isalive(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def get_exitstatus(self) -> int | None:
        return self._process.poll() if self._process is not None else None

    def set_size(self, cols: int, rows: int) -> None:
        self._cols, self._rows = cols, rows
        if self._master is not None:
            self._fcntl.ioctl(self._master, self._termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def write(self, text: str) -> None:
        data = text.encode("utf-8")
        if len(self._input) + len(data) > MAX_PENDING_INPUT_BYTES:
            raise BufferError("Linux terminal input queue is full")
        self._input.extend(data)
        self.flush_input()

    def flush_input(self) -> None:
        while self._input and self._master is not None:
            try:
                count = os.write(self._master, self._input)
            except BlockingIOError:
                return
            except InterruptedError:
                continue
            if count <= 0:
                raise OSError("Linux PTY input closed")
            del self._input[:count]

    def read(self, *, blocking: bool = False) -> str:
        if blocking:
            raise ValueError("the owned Linux PTY uses nonblocking reads")
        if self._master is None or self._read_eof:
            return ""
        try:
            data = os.read(self._master, 8192)
        except (BlockingIOError, InterruptedError):
            return ""
        except OSError as exc:
            # Linux returns EIO after the last slave closes. Other failures
            # remain failures, including while the shell is still alive.
            if exc.errno != errno.EIO:
                raise
            data = b""
        if not data:
            self._read_eof = True
        return self._decoder.decode(data, final=self._read_eof)

    def close(self) -> None:
        if self._master is not None:
            descriptor, self._master = self._master, None
            os.close(descriptor)
        self._input.clear()
