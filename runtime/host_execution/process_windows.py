"""A local Windows application assignment. Nothing here is selected by a command from a peer."""

from __future__ import annotations

from contextlib import contextmanager, ExitStack
from dataclasses import asdict, dataclass
from hashlib import file_digest
import os
from pathlib import Path
from time import monotonic, sleep
from uuid import uuid4

from runtime.host_capture._interactive import require_console
from runtime.host_capture.protocol import number
from runtime.process_host import ControlledProcessHost, ProcessLaunchSpec, ProcessSubjectRef
from screph_process.windows_process_identity import process_context
from screph_process.windows_window_lifetime import WindowsWindowLifetime

from .process_owner import Instance
from .protocol import Refused, digest, hex_string, require


def _local(path, suffix):
    file = Path(path)
    require(file.is_absolute() and len(file.drive) == 2 and file.suffix.lower() == suffix
            and file.is_file() and file.resolve(strict=True) == file, "process.invalid_file")
    return file


def _sha(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


@contextmanager
def _pin(path, checksum):
    """Keep write/delete sharing disabled between preflight and creation."""
    import win32con as c
    import win32file

    handle = win32file.CreateFile(str(path), c.GENERIC_READ, c.FILE_SHARE_READ, None, c.OPEN_EXISTING, 0, None)
    try:
        require(_sha(path) == checksum, "process.program_changed")
        yield
    finally:
        handle.Close()


@dataclass(frozen=True, slots=True)
class InitialWindow:
    hwnd: int
    pid: int
    created_at: int

    @classmethod
    def inspect(cls, hwnd, executable):
        import win32gui
        import win32process

        require(number(hwnd, 1, 2**64 - 1) and hwnd != 65535 and win32gui.IsWindow(hwnd)
                and win32gui.IsWindowVisible(hwnd) and win32gui.GetAncestor(hwnd, 2) == hwnd,
                "process.invalid_window")
        pid = win32process.GetWindowThreadProcessId(hwnd)[1]
        require(pid != os.getpid(), "process.wrong_instance")
        instance = _identify(pid, executable)
        return cls(hwnd, pid, instance.created_at)


def _identify(pid, executable):
    local = process_context()
    record = process_context(pid, include_image=True)
    require(record and record["running"] and record["session_id"] == local["session_id"]
            and record["user_sid"] == local["user_sid"] and Path(record["image"]) == Path(executable),
            "process.wrong_instance")
    return Instance(pid, record["created_at"])


def _gone(instance):
    record = process_context(instance.pid)
    return not record or record["created_at"] != instance.created_at or not record["running"]


@dataclass(frozen=True, slots=True)
class LocalApplication:
    executable: str
    executable_sha256: str
    script: str | None
    script_sha256: str | None
    initial: InitialWindow | None
    user: str
    session: int

    @classmethod
    def prepare(cls, executable, *, script=None, hwnd=None):
        require_console(os.getpid())
        local = process_context()
        exe = _local(executable, ".exe")
        source = _local(script, ".py") if script is not None else None
        require(not source or (hwnd is None and exe.name.lower() == "python.exe"), "process.invalid_script")
        initial = None if hwnd is None else InitialWindow.inspect(hwnd, exe)
        return cls(str(exe), _sha(exe), str(source) if source else None, _sha(source) if source else None,
                   initial, local["user_sid"], local["session_id"])

    @classmethod
    def read(cls, row):
        fields = dict(row)
        if fields["initial"] is not None:
            fields["initial"] = InitialWindow(**fields["initial"])
        return cls(**fields)

    def verify_owner(self):
        require_console(os.getpid())
        local = process_context()
        require((local["user_sid"], local["session_id"]) == (self.user, self.session), "process.wrong_owner")

    @contextmanager
    def launch(self):
        self.verify_owner()
        exe = _local(self.executable, ".exe")
        source = _local(self.script, ".py") if self.script is not None else None
        require(hex_string(self.executable_sha256) and (not source or (
            self.initial is None and exe.name.lower() == "python.exe" and hex_string(self.script_sha256))),
            "process.invalid_file")
        with ExitStack() as pins:
            pins.enter_context(_pin(exe, self.executable_sha256))
            if source:
                pins.enter_context(_pin(source, self.script_sha256))
            subject = ProcessSubjectRef("client.application", digest(asdict(self)), str(source or exe),
                                        "sha256:" + (self.script_sha256 if source else self.executable_sha256),
                                        media_type="text/x-python" if source else "application/octet-stream")
            inherit = ("SystemRoot", "TEMP", "TMP", "USERPROFILE", "APPDATA", "LOCALAPPDATA")
            yield ProcessLaunchSpec(uuid4().hex, str(exe), ("-I", "-B", "-u", str(source)) if source else (),
                                    str((source or exe).parent), subject, inherited_environment=inherit,
                                    stdout_limit_bytes=4096, stderr_limit_bytes=4096)


class WindowsProcess:
    """Hold the original Job for a managed launch. A locally identified existing window only gets WM_CLOSE."""

    def __init__(self, application):
        self.app, self.child, self.external = application, None, None
        application.verify_owner()
        initial = application.initial
        if initial:
            require(InitialWindow.inspect(initial.hwnd, application.executable) == initial, "process.wrong_instance")
            self.external = WindowsWindowLifetime(initial)

    def _drain(self, *, timeout):
        receipt = self.child.wait(timeout=timeout)
        if receipt.process_tree_cleanup_error:
            receipt = self.child.retry_cleanup(timeout=1)
        require(receipt.launch_id == self.child.spec.launch_id
                and receipt.subject_digest == self.child.spec.subject.digest
                and receipt.containment == "windows_job" and not receipt.process_tree_cleanup_error
                and receipt.process_tree_cleanup == "job_terminated_and_closed", "process.cleanup_unconfirmed")
        self.child = None

    def current(self):
        self.app.verify_owner()
        if self.external is not None:
            initial = self.app.initial
            if _gone(initial):
                self.external.close()
                self.external = None
                return None
            self._window()
            return Instance(initial.pid, initial.created_at)
        if self.child is not None:
            if self.child.is_running:
                return _identify(self.child.pid, self.app.executable)
            self._drain(timeout=3)
        return None

    def _window(self):
        initial = self.app.initial
        require(InitialWindow.inspect(initial.hwnd, self.app.executable) == initial and self.external.alive(),
                "process.window_changed")
        return initial.hwnd

    def start(self, checkpoint):
        require(self.current() is None, "process.already_running")
        with self.app.launch() as spec:
            self.child = ControlledProcessHost().start(spec, before_spawn=checkpoint)
        first = self.current()
        require(first is not None, "process.early_exit")
        try:
            self.child.wait(timeout=.25)
        except TimeoutError:
            require(self.current() == first, "process.early_exit")
            return first
        self._drain(timeout=0)
        raise Refused("process.early_exit")

    def stop(self, expected, checkpoint):
        require(expected is not None and self.current() == expected, "process.wrong_instance")
        if self.external is not None:
            import win32con
            import win32gui

            checkpoint()
            win32gui.PostMessage(self._window(), win32con.WM_CLOSE, 0, 0)
            end = monotonic() + 10
            while not _gone(expected):
                require(monotonic() < end, "process.exit_unconfirmed")
                sleep(.05)
            self.external.close()
            self.external = None
        else:
            checkpoint()
            require(self.child.request_stop("process.stop"), "process.exit_unconfirmed")
            self._drain(timeout=15)
        require(_gone(expected), "process.exit_unconfirmed")

    def retire(self):
        """Expiry or loss of the listener revokes operations. Keep containment until natural exit."""
        if self.external is not None:
            self.external.close()
            self.external = None
        while self.child is not None:
            try:
                self._drain(timeout=1)
            except TimeoutError:
                continue
            except Refused:
                sleep(.2)
