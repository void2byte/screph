"""Recordings in background processes of this machine and their control from any other process.

Each running recording has one entry file with the address of its control pipe. The entry lives in
the profile of the user and disappears with the recording.
"""

from __future__ import annotations

import json
import logging
from multiprocessing.connection import Client, Listener
import os
from pathlib import Path
import secrets
import subprocess
import sys
import threading
import time

from screph_storage.paths import data_dir

from . import wire
from .folder import MANIFEST_FILE
from .machines import LocalMachine, machine_from, program
from .options import RecordingOptions
from .session import START_TIMEOUT_S, RecordingFailed, RecordingSession
from .window_source import WindowChoice
from .wire import Picture

logger = logging.getLogger(__name__)

_MAX_REQUEST = 64 * 1024


def _entries() -> Path:
    return data_dir() / "action_recordings"


def default_output() -> Path:
    """Where recordings go when nobody names a folder. Nothing there is deleted automatically."""
    return _entries()


class BackgroundRecording:
    """Control handle of a recording that runs in its own process."""

    def __init__(self, entry: dict, path: Path):
        self.id = entry["id"]
        self.folder = Path(entry["folder"])
        self.last: dict = {}  # The latest answer.
        self._entry, self._path = entry, path

    def status(self, *, timeout: float = 20.0) -> dict:
        return self._request("status", timeout)

    def pause(self) -> dict:
        return self._request("pause")

    def resume(self) -> dict:
        return self._request("resume")

    def snapshot(self, picture=None, *, age_ms: int = 0, **details) -> dict:
        """Add a frame of the window, or the given picture, at its place between the actions."""
        head, payload = wire.pack_picture(picture) if picture is not None else (None, b"")
        return self._request("snapshot", payload=payload, picture=head, age_ms=age_ms, details=details)

    def describe(self, text: str) -> dict:
        return self._request("describe", text=text)

    def stop(self) -> dict:
        return self._request("stop", timeout=180.0)

    def _request(self, operation: str, timeout: float = 30.0, *, payload: bytes = b"", **arguments) -> dict:
        try:
            with Client(self._entry["address"], authkey=bytes.fromhex(self._entry["key"])) as peer:
                peer.send_bytes(json.dumps({"op": operation, "payload": bool(payload), **arguments}).encode())
                if payload:
                    peer.send_bytes(payload)
                if not peer.poll(timeout):
                    raise RecordingFailed("command_timeout", f"The recording did not answer: {operation}")
                answer = json.loads(peer.recv_bytes())
        except (FileNotFoundError, ConnectionError, EOFError):
            self._path.unlink(missing_ok=True)
            raise RecordingFailed("recording_ended", "The recording has already ended") from None
        if "error_text" in answer:
            raise RecordingFailed(answer["code"], answer["error_text"])
        self.last = {"id": self.id, **answer}
        return self.last


def has_recordings() -> bool:
    """Whether a recording may be running. It costs one look into a folder."""
    return any(_entries().glob("*.json"))


def active_recordings() -> list[BackgroundRecording]:
    """Recordings that run now, the newest last."""
    found = []
    for path in sorted(_entries().glob("*.json"), key=lambda item: item.stat().st_mtime if item.exists() else 0):
        try:
            recording = BackgroundRecording(json.loads(path.read_text(encoding="utf-8")), path)
            recording.status()
        except (OSError, ValueError, KeyError, RecordingFailed):
            continue
        found.append(recording)
    return found


def find_recording(which: str | Path | None = None) -> BackgroundRecording:
    """The recording with this id or folder, or the only one that runs."""
    recordings = active_recordings()
    if which is None:
        if len(recordings) == 1:
            return recordings[0]
        raise RecordingFailed(
            "recording_required" if recordings else "no_recording",
            "Several recordings are running: name one by its id" if recordings else "No recording is running")
    for recording in recordings:
        if recording.id == str(which) or _same_folder(recording.folder, which):
            return recording
    raise RecordingFailed("no_recording", f"This recording is not running: {which}")


def _same_folder(folder: Path, other) -> bool:
    try:
        return folder.resolve() == Path(other).resolve()
    except OSError:
        return False


def read_manifest(folder: str | Path) -> dict:
    return json.loads((Path(folder) / MANIFEST_FILE).read_text(encoding="utf-8"))


def start_background_recording(machine=None, *, window: WindowChoice, output: str | Path | None = None,
                               timeout: float = START_TIMEOUT_S * 3, **settings) -> BackgroundRecording:
    """Start a recording that outlives the calling process. The settings are those of a session."""
    job = {"machine": _description(machine), "window": window.to_dict(),
           "output": str(Path(output or default_output()).resolve()), **settings}
    if isinstance(job.get("options"), RecordingOptions):
        job["options"] = job["options"].to_dict()
    root = LocalMachine()
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    breakaway = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0)
    for extra in ((breakaway, 0) if breakaway else (0,)):
        try:
            child = subprocess.Popen(
                program("control", windowless=True),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                env=root.environment(), creationflags=flags | extra, start_new_session=os.name != "nt")
            break
        except PermissionError:
            if not extra:
                raise
    child.stdin.write(json.dumps(job).encode())
    child.stdin.close()
    line: list[bytes] = []
    reader = threading.Thread(target=lambda: line.append(child.stdout.readline()), daemon=True)
    reader.start()
    reader.join(timeout)
    if not line or not line[0]:
        child.kill()
        raise RecordingFailed("start_timeout", "The background recorder did not report its start")
    answer = json.loads(line[0])
    child.stdout.close()
    if "error_text" in answer:
        raise RecordingFailed(answer["code"], answer["error_text"])
    path = _entries() / f"{answer['id']}.json"
    return BackgroundRecording(json.loads(path.read_text(encoding="utf-8")), path)


def _description(machine) -> dict:
    if machine is None or isinstance(machine, dict):
        return machine or {"kind": "local"}
    description = machine.describe()
    if description["kind"] == "ssh":
        description.update(python=machine.python, config=str(machine.config) if machine.config else None)
    elif description["kind"] == "command":
        description["command"] = machine.command()
    return description


# The background process


class _ControlServer:
    """Answers requests for one recording until it ends."""

    def __init__(self, session: RecordingSession):
        self.id = time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3)
        self._session = session
        self._key = secrets.token_bytes(32)
        address = rf"\\.\pipe\ScrephRecording-{self.id}" if os.name == "nt" else None
        self._listener = Listener(address, "AF_PIPE" if os.name == "nt" else "AF_UNIX", authkey=self._key)
        self._path = _entries() / f"{self.id}.json"
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._busy = threading.Semaphore(0)
        self._path.write_text(json.dumps({
            "id": self.id, "pid": os.getpid(), "address": self._listener.address, "key": self._key.hex(),
            "folder": str(session.path), "machine": session.machine.describe(),
        }), encoding="utf-8")
        threading.Thread(target=self._accept, name="recording-control", daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                peer = self._listener.accept()
            except OSError:
                return
            except Exception:
                logger.warning("A control request was refused", exc_info=True)
                continue
            threading.Thread(target=self._answer, args=(peer,), name="recording-request", daemon=True).start()

    def _answer(self, peer) -> None:
        with peer:
            try:
                request = json.loads(peer.recv_bytes(_MAX_REQUEST))
                payload = peer.recv_bytes(wire.MAX_PAYLOAD) if request.pop("payload", False) else b""
                answer = self._carry_out(request.pop("op"), request, payload)
            except Exception as exc:
                answer = {"code": getattr(exc, "code", type(exc).__name__), "error_text": str(exc)}
            try:
                peer.send_bytes(json.dumps(answer, ensure_ascii=False).encode("utf-8"))
            except OSError:
                logger.debug("The requesting process is gone")

    def _carry_out(self, operation: str, arguments: dict, payload: bytes) -> dict:
        session = self._session
        if operation == "snapshot":
            picture = Picture(arguments["picture"], payload) if arguments.get("picture") else None
            return session.snapshot(picture, age_ms=int(arguments.get("age_ms") or 0),
                                    **(arguments.get("details") or {}))
        if operation == "describe":
            session.describe(str(arguments.get("text") or ""))
            return session.status()
        if operation in {"status", "pause", "resume", "stop"}:
            return getattr(session, operation)()
        raise RecordingFailed("unknown_request", f"Unknown request: {operation}")

    def close(self) -> None:
        self._path.unlink(missing_ok=True)
        # The answer to "stop" may still be on its way.
        time.sleep(0.5)
        self._listener.close()


def main() -> None:
    job = json.loads(sys.stdin.buffer.read())
    output = sys.stdout.buffer

    def report(row: dict) -> None:
        output.write(json.dumps(row, ensure_ascii=False).encode("utf-8") + b"\n")
        output.flush()
        output.close()

    try:
        session = RecordingSession(
            machine_from(job.pop("machine")), WindowChoice.from_dict(job.pop("window")), job.pop("output"),
            options=RecordingOptions.from_dict(job.pop("options", None) or {}), **job)
        logging.basicConfig(level=logging.INFO, filename=session.path / "recording.log",
                            format="%(asctime)s %(levelname)s %(name)s: %(message)s")
        session.start()
    except Exception as exc:
        report({"code": getattr(exc, "code", type(exc).__name__), "error_text": str(exc) or type(exc).__name__})
        return
    server = _ControlServer(session)
    try:
        report({"id": server.id})
        session.wait()
    finally:
        server.close()


if __name__ == "__main__":
    main()
