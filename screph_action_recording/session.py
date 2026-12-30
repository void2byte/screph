"""Records a window of any reachable machine into a folder on this one."""

from __future__ import annotations

import logging
from pathlib import Path
import platform
import subprocess
import tempfile
import threading
import time

from . import wire
from .folder import RecordingFolder, create_recording_folder, utc_now
from .machines import NOT_DEPLOYED, LocalMachine, MachineError, no_window
from .notice import NOTICE_SECONDS, notice_texts
from .options import RecordingOptions
from .window_source import WindowChoice
from .wire import Picture, StreamWire, WireError

logger = logging.getLogger(__name__)

LOG_FILE = "recording.log"
START_TIMEOUT_S = 90.0
_ALIVE_INTERVAL_S = 10.0
_LIVE_STATES = frozenset({"recording", "paused"})


class RecordingFailed(RuntimeError):
    """The recording did not start or a command was not carried out. ``code`` is stable."""

    def __init__(self, code: str, text: str):
        super().__init__(text)
        self.code = code


class _Link:
    """One running connection command and the messages through it."""

    def __init__(self, machine, log):
        self.machine = machine
        try:
            self.process = subprocess.Popen(
                machine.command(), bufsize=0, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log,
                env=machine.environment(), creationflags=no_window())
        except OSError as exc:
            raise MachineError(f"The connection command does not start: {exc}") from None
        self.wire = StreamWire(self.process.stdout, self.process.stdin)

    def close(self, timeout: float = 10.0) -> int:
        """End the connection: the other side stops when its input ends."""
        try:
            self.process.stdin.close()
        except OSError:
            pass
        try:
            return self.process.wait(timeout)
        except subprocess.TimeoutExpired:
            self.process.kill()
            return self.process.wait()
        finally:
            self.process.stdout.close()


def _connect(machine, request: dict, log) -> tuple[_Link, tuple[dict, bytes]]:
    """Send the request and return the connection with its first answer.

    A machine that does not have this version of the recording modules is prepared once.
    """
    for prepared in (False, True):
        link = _Link(machine, log)
        answer = None
        try:
            link.wire.send({"version": wire.VERSION, **request})
            answer = link.wire.receive()
        except (OSError, WireError) as exc:
            logger.info("The connection to %s ended before an answer: %s", machine.name, exc)
        if answer is not None:
            return link, answer
        code = link.close()
        if code != NOT_DEPLOYED or prepared:
            raise MachineError(f"{machine.name} did not answer (exit code {code}). {_log_tail(log)}".rstrip())
        logger.info("Putting the recording modules on %s", machine.name)
        machine.prepare()
    raise AssertionError("unreachable")


def _log_tail(log, size: int = 500) -> str:
    try:
        log.flush()
        data = Path(log.name).read_bytes()
    except OSError:
        return ""
    return data.decode("utf-8", "replace").strip()[-size:]


def list_windows(machine=None) -> dict:
    """The windows open on the machine: ``{"machine": {...}, "windows": [...]}``, the largest first."""
    with tempfile.TemporaryDirectory(prefix="screph-windows-") as folder, open(Path(folder) / LOG_FILE, "ab") as log:
        link, answer = _connect(machine or LocalMachine(), {"op": "windows"}, log)
        link.close()
    if answer[0].get("type") != "windows":
        raise RecordingFailed(answer[0].get("code", "failed"), answer[0].get("error", "unexpected answer"))
    return {"machine": answer[0]["machine"], "windows": answer[0]["windows"]}


class RecordingSession:
    """A running recording and the folder it fills. Safe to control from any thread.

    ``overlay`` draws a frame around the recorded window on its machine and tells the person there
    what is recorded. The explanation stays for ``notice_seconds``; 0 leaves only the frame.
    ``hotkeys`` lets that person add a frame with Ctrl+Alt+S and pause and continue with Ctrl+Alt+P.
    """

    def __init__(self, machine, window: WindowChoice, output: str | Path, *,
                 options: RecordingOptions | None = None, image_format: str = "png", quality: int = 95,
                 compression: int = 1, include_automation: bool = False, automation_devices=(),
                 hotkeys: bool = True, overlay: bool = True,
                 notice_seconds: float = NOTICE_SECONDS, max_hours: float = 8.0, max_gigabytes: float = 20.0,
                 description: str = ""):
        self.machine = machine or LocalMachine()
        self.window = window
        self.options = options or RecordingOptions()
        self.path = create_recording_folder(output)
        self.description = description
        remote = self.machine.kind != "local"
        self._folder = RecordingFolder(self.path, image_format=image_format, quality=quality,
                                       compression=compression)
        self._request = {
            "op": "record", "window": window.to_dict(), "options": self.options.to_dict(),
            "include_automation": include_automation,
            "automation_devices": [list(pair) for pair in automation_devices],
            "hotkeys": hotkeys,
            # A Screph on this machine lets the user choose an area and passes the picture on.
            "screph_takes_snapshots": not remote,
            "overlay": {
                "texts": notice_texts(hotkeys=hotkeys, remote=remote,
                                      place=platform.node() if remote else str(self.path)),
                "notice_seconds": notice_seconds,
            } if overlay else None,
        }
        self._limits = (max_hours * 3600, max_gigabytes * 1024**3)
        self._log = open(self.path / LOG_FILE, "ab")
        self._link: _Link | None = None
        self._changed = threading.Condition()
        self._state = "starting"
        self._status: dict = {}
        self._summary: dict = {}
        self._error = {"code": "", "error": ""}
        self._stop_reason = ""
        self._started_at = utc_now()
        self._ended_at = ""
        self._stop_sent_at = 0.0
        self._write_manifest()

    # Life cycle

    def start(self, timeout: float = START_TIMEOUT_S) -> "RecordingSession":
        """Connect, choose the window and begin. Raises ``RecordingFailed`` or ``MachineError``."""
        try:
            self._link, answer = _connect(self.machine, self._request, self._log)
        except MachineError as exc:
            self._end("failed", code=exc.code, error=str(exc))
            raise
        threading.Thread(target=self._receive, args=(answer,), name="recording-receiver", daemon=True).start()
        threading.Thread(target=self._keep_alive, name="recording-alive", daemon=True).start()
        with self._changed:
            self._changed.wait_for(lambda: self._state != "starting", timeout)
            if self._state == "starting":
                self._error = {"code": "start_timeout", "error": "The recording did not start in time"}
            started = self._state in _LIVE_STATES
        if not started:
            self._link.close()
            self.wait(10)
            raise RecordingFailed(self._error["code"] or "failed", self._error["error"] or "The recording failed")
        return self

    def pause(self, timeout: float = 15.0) -> dict:
        return self._command("pause", {"paused"}, timeout)

    def resume(self, timeout: float = 15.0) -> dict:
        return self._command("resume", {"recording"}, timeout)

    def snapshot(self, picture=None, *, age_ms: int = 0, timeout: float = 15.0, **details) -> dict:
        """Add a frame of the window, or the given picture, at its place between the actions.

        ``picture`` has ``width``, ``height``, ``stride``, ``pixel_format`` and ``pixels``;
        ``age_ms`` tells how long ago it was taken.
        """
        with self._changed:
            before = self._folder.frame_count
        head, payload = wire.pack_picture(picture) if picture is not None else (None, b"")
        self._send({"op": "snapshot", "age_ms": age_ms, "picture": head, "details": details}, payload)
        with self._changed:
            if not self._changed.wait_for(
                    lambda: self._folder.frame_count > before or self._state not in _LIVE_STATES, timeout):
                raise RecordingFailed("snapshot_timeout", "The window gave no picture")
        return self.status()

    def stop(self, timeout: float = 120.0) -> dict:
        """End the recording and wait until the folder is complete."""
        if self._link is not None and not self.finished:
            self._stop_reason = self._stop_reason or "requested"
            self._stop_sent_at = time.monotonic()
            try:
                self._send({"op": "stop"})
            except RecordingFailed:
                pass
        if not self.wait(timeout):
            self._link.close()
            self.wait(30)
        return self.status()

    def wait(self, timeout: float | None = None) -> bool:
        """Wait for the end of the recording, whoever ends it."""
        with self._changed:
            return self._changed.wait_for(lambda: self.finished, timeout)

    @property
    def finished(self) -> bool:
        return self._state in {"finished", "interrupted", "failed"}

    @property
    def state(self) -> str:
        return self._state

    def __enter__(self) -> "RecordingSession":
        return self

    def __exit__(self, *_exc) -> None:
        self.stop()

    def status(self) -> dict:
        with self._changed:
            live = self._status
            return {
                "state": self._state,
                "folder": str(self.path),
                "machine": self.machine.describe(),
                "window": live.get("window") or self._summary.get("window"),
                "window_unavailable": live.get("window_unavailable", ""),
                "elapsed_ms": live.get("elapsed_ms", 0),
                "actions": self._folder.action_count,
                "events": self._folder.event_count,
                "frames": self._folder.frame_count,
                "failed_frames": self._folder.failed_frames,
                "written_bytes": self._folder.written_bytes,
                "skipped_events": live.get("skipped_events", {}),
                "started_at": self._started_at,
                "ended_at": self._ended_at,
                "stop_reason": self._stop_reason,
                "overlay_error": live.get("overlay_error", ""),
                "error": self._error["error"] or live.get("error", ""),
                "error_code": self._error["code"],
            }

    # Messages

    def _command(self, name: str, wanted: set[str], timeout: float) -> dict:
        self._send({"op": name})
        with self._changed:
            if not self._changed.wait_for(lambda: self._state in wanted or self.finished, timeout):
                raise RecordingFailed("command_timeout", f"The recording did not confirm: {name}")
        if self.finished:
            raise RecordingFailed("recording_ended", "The recording has already ended")
        return self.status()

    def _send(self, row: dict, payload: bytes = b"") -> None:
        if self._link is None or self.finished:
            raise RecordingFailed("recording_ended", "The recording has already ended")
        try:
            self._link.wire.send(row, payload)
        except (OSError, ValueError) as exc:
            raise RecordingFailed("connection_lost", f"The connection is lost: {exc}") from None

    def _keep_alive(self) -> None:
        while not self.wait(_ALIVE_INTERVAL_S):
            try:
                self._send({"op": "alive"})
            except RecordingFailed:
                return

    def _receive(self, message) -> None:
        ending, error = "interrupted", {"code": "connection_lost", "error": "The connection to the machine ended"}
        try:
            while message is not None:
                row, payload = message
                kind = row.get("type")
                if kind == "finished":
                    self._summary, ending, error = row.get("summary") or {}, "finished", None
                    break
                if kind == "failed":
                    self._summary, ending = row.get("summary") or {}, "failed"
                    error = {"code": str(row.get("code")), "error": str(row.get("error"))}
                    break
                self._take(kind, row, payload)
                message = self._link.wire.receive()
        except Exception as exc:
            logger.exception("Receiving the recording failed")
            error = {"code": getattr(exc, "code", "connection_lost"), "error": str(exc) or type(exc).__name__}
        finally:
            code = self._link.close()
            if ending == "interrupted" and error:
                error["error"] += f" (exit code {code}). {_log_tail(self._log)}".rstrip()
            self._end(ending, **(error or {}))

    def _take(self, kind: str, row: dict, payload: bytes) -> None:
        if kind == "frame":
            self._folder.add_frame(int(row["index"]), Picture(row["picture"], payload))
            with self._changed:
                self._changed.notify_all()
            self._check_limits()
        elif kind == "frame_lost":
            self._folder.lose_frame(int(row["index"]), str(row.get("error")))
        elif kind == "event":
            self._folder.add_event(row["row"])
        elif kind == "record":
            self._folder.add_record(row["row"])
        elif kind == "status":
            self._take_status(row["status"])

    def _take_status(self, status: dict) -> None:
        with self._changed:
            self._status = status
            state = status["state"] if status["state"] in _LIVE_STATES else self._state
            if state != self._state:
                self._state = state
                self._write_manifest()
            self._changed.notify_all()

    def _check_limits(self) -> None:
        seconds, size = self._limits
        active_s = self._status.get("elapsed_ms", 0) / 1000
        reason = ("time_limit" if seconds and active_s > seconds
                  else "size_limit" if size and self._folder.written_bytes > size else "")
        if reason and not self._stop_sent_at:
            self._stop_reason, self._stop_sent_at = reason, time.monotonic()
            self._send({"op": "stop"})

    def _end(self, state: str, *, code: str = "", error: str = "") -> None:
        self._folder.close()
        self._ended_at = utc_now()
        if code and not self._error["code"]:
            self._error = {"code": code, "error": error}
        with self._changed:
            self._state = state
            self._write_manifest()
            self._log.close()
            self._changed.notify_all()

    def describe(self, text: str) -> None:
        """What the recording shows and what has to be done with it, for the agent that will use it."""
        with self._changed:
            self.description = text
            self._write_manifest()

    def _write_manifest(self) -> None:
        live = self._status
        self._folder.write_manifest({
            "state": self._state,
            "description": self.description,
            "session_started_at": self._started_at,
            "session_ended_at": self._ended_at,
            "stop_reason": self._stop_reason,
            "error": self._error["error"],
            "source": self.machine.describe(),
            "window_choice": self.window.to_dict(),
            "capture_scope": {"mode": "selected_window"},
            "typed_text": "not recorded",
            "options": self.options.to_dict(),
            "window": live.get("window"),
            **self._summary,
        })


def start_recording(machine=None, *, window: WindowChoice, output: str | Path,
                    timeout: float = START_TIMEOUT_S, **settings) -> RecordingSession:
    """Start recording a window and return the running session.

    ``machine`` is ``LocalMachine()`` by default, or ``SshMachine("alias")``. A new folder is made
    inside ``output``. The remaining settings are those of ``RecordingSession``.
    """
    return RecordingSession(machine, window, output, **settings).start(timeout)
