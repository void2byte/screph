"""Facts and commands of this computer's recognition service for a control surface.

The service (``scripts/dev/recognition_server_service.ps1``) keeps its state in
files: the installed release, the server process id and the server's own JSON
event lines. Reading these files does not contact the server. A local Windows
event requests a detailed sample on demand. Actions are command lines for
the service script. No pixels, key or project path is read.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from itertools import islice
import json
import os
import threading
from pathlib import Path
from statistics import median

from utils import process_priority

TASK_NAME = "Screph Recognition Server"
SERVICE_ACTIONS = ("start", "stop", "restart", "hardware", "benchmark", "tune", "select")
LOAD_WINDOW_S = 300
_TAIL_BYTES = 768 * 1024


def service_base() -> Path:
    return Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Screph" / "RecognitionServer"


def service_script() -> Path | None:
    """The service script of this source tree; None in a build that does not carry it."""
    path = Path(__file__).resolve().parents[1] / "scripts" / "dev" / "recognition_server_service.ps1"
    return path if path.is_file() else None


@dataclass(frozen=True)
class RouteLoad:
    route: str
    requests: int
    median_ms: float
    p95_ms: float
    max_ms: float


@dataclass(frozen=True)
class ServerFacts:
    """What the service files say now. ``state``: not_installed, stopped, starting, ready, failed."""
    state: str
    release: str = ""
    revision: str = ""
    pid: int | None = None
    priority: str = ""
    ready: dict = field(default_factory=dict)
    error: str = ""
    started_at: str = ""
    served: int = 0
    window_s: int = 0
    load: tuple[RouteLoad, ...] = ()
    clients: tuple[tuple[str, int], ...] = ()
    events: tuple[dict, ...] = ()
    log_file: str = ""
    snapshot: dict = field(default_factory=dict)
    stalls: tuple[dict, ...] = ()


def _alive(pid) -> bool:
    return process_priority.process_priority(pid) not in ("unknown",) if pid else False


def _tail_events(path: Path) -> list[dict]:
    try:
        with path.open("rb") as stream:
            size = stream.seek(0, os.SEEK_END)
            stream.seek(max(0, size - _TAIL_BYTES))
            raw = stream.read()
    except OSError:
        return []
    lines = raw.split(b"\n")
    if size > _TAIL_BYTES:
        lines = lines[1:]  # the first line of a cut tail is incomplete
    events = []
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if type(event) is dict and isinstance(event.get("event"), str):
            events.append(event)
    return events


def _head_events(path: Path) -> list[dict]:
    """The start of a run: ``starting`` and ``ready`` stay there when the tail holds only requests."""
    try:
        with path.open("rb") as stream:
            raw = stream.read(64 * 1024)
    except OSError:
        return []
    events = []
    for line in raw.split(b"\n")[:200]:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if type(event) is dict and event.get("event") in ("starting", "ready", "error", "listener_unavailable"):
            events.append(event)
    return events


def _moment(text):
    try:
        return datetime.fromisoformat(str(text))
    except ValueError:
        return None


def _percentile(ordered, share):
    return float(ordered[min(len(ordered) - 1, int(round(share * (len(ordered) - 1))))])


def summarize_load(events, *, now=None, window_s: int = LOAD_WINDOW_S):
    """Per-route request times of the last ``window_s`` seconds and requests per client."""
    now = now or datetime.now(timezone.utc)
    routes, clients, oldest = {}, {}, None
    for event in events:
        if event.get("event") != "request":
            continue
        at = _moment(event.get("at"))
        if at is None or (now - at).total_seconds() > window_s or type(event.get("server_ms")) not in (int, float):
            continue
        oldest = at if oldest is None or at < oldest else oldest
        routes.setdefault(str(event.get("path") or "?"), []).append(float(event["server_ms"]))
        client = str(event.get("client") or "?")
        clients[client] = clients.get(client, 0) + 1
    load = []
    for route, times in sorted(routes.items()):
        times.sort()
        load.append(RouteLoad(route, len(times), float(median(times)), _percentile(times, 0.95), times[-1]))
    covered = 0 if oldest is None else max(1, int((now - oldest).total_seconds()))
    return tuple(load), tuple(sorted(clients.items(), key=lambda row: (-row[1], row[0]))), min(window_s, covered)


def read_facts(base=None, *, now=None, window_s: int = LOAD_WINDOW_S) -> ServerFacts:
    base = Path(base) if base is not None else service_base()
    try:
        service = json.loads((base / "service.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return ServerFacts("not_installed")
    try:
        release = Path((base / "current.txt").read_text(encoding="utf-8-sig").strip()).name
    except OSError:
        release = ""
    log = base / "logs" / "server.log"
    tail = _tail_events(log)
    marks = [event for event in tail if event["event"] not in ("request", "cv_snapshot", "cv_wait")]
    if not any(event["event"] in ("starting", "ready") for event in marks):
        marks = _head_events(log) + marks  # a long run: its start is no longer in the tail
    ready = next((event for event in reversed(marks) if event["event"] == "ready"), {})
    failed = next((event for event in reversed(marks) if event["event"] == "error"), None)
    started = next((event for event in marks if event["event"] == "starting"), {})
    try:
        launcher = int((base / "server.pid").read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        launcher = None
    # A newer server names its own process; an older one is known only by its launcher.
    pid = ready.get("pid") if type(ready.get("pid")) is int else launcher
    alive = _alive(launcher) or _alive(pid)
    served = max((event.get("served", 0) for event in tail if event["event"] == "request"
                  and type(event.get("served")) is int), default=0)
    load, clients, covered = summarize_load(tail, now=now, window_s=window_s)
    if not alive:
        state = "failed" if failed is not None and not ready else "stopped"
    else:
        state = "ready" if ready else ("failed" if failed is not None else "starting")

    def recent(kind):
        return (event for event in reversed(tail) if event["event"] == kind and event.get("server_pid") == pid)

    return ServerFacts(
        snapshot=next(recent("cv_snapshot"), {}) if alive else {},
        stalls=tuple(islice(recent("cv_wait"), 5)) if alive else (),
        state=state, release=release, revision=str(service.get("revision") or ""), pid=pid if alive else None,
        priority=process_priority.process_priority(pid) if alive and pid else "",
        ready=dict(ready) if alive else {}, error=str((failed or {}).get("error") or "") if state == "failed" else "",
        started_at=str(started.get("at") or "") if alive else "", served=served if alive else 0,
        window_s=covered, load=load if alive else (), clients=clients if alive else (),
        events=tuple(marks[-12:]), log_file=str(log))


def _event_name(pid: int) -> str:
    return rf"Local\Screph.Recognition.Snapshot.{pid}"


def request_snapshot(pid: int) -> bool:
    """Wake only the service's local diagnostics thread. The response is a normal service log event."""
    if os.name != "nt":
        return False
    import pywintypes
    import win32event

    try:
        event = win32event.OpenEvent(win32event.EVENT_MODIFY_STATE, False, _event_name(pid))
        try:
            win32event.SetEvent(event)
            return True
        finally:
            event.Close()
    except pywintypes.error:
        return False


def listen_for_snapshots(report):
    """Sleep in the kernel until the local panel asks for a sample. No timer or request hook."""
    if os.name != "nt":
        return None
    import win32event

    wake = win32event.CreateEvent(None, False, False, _event_name(os.getpid()))
    stopping = threading.Event()

    def listen():
        while win32event.WaitForSingleObject(wake, win32event.INFINITE) == win32event.WAIT_OBJECT_0:
            if stopping.is_set():
                return
            report()

    thread = threading.Thread(target=listen, name="recognition-panel", daemon=True)
    thread.start()

    def close():
        stopping.set()
        win32event.SetEvent(wake)
        thread.join()
        wake.Close()

    return close


def service_command(action: str, *, script=None, device: str = "", policy: str = "", test_set: str = "auto",
                    repeats: int = 0, no_restart: bool = False) -> list[str]:
    """The command line of one service action for a child process (Windows PowerShell)."""
    if action not in SERVICE_ACTIONS:
        raise ValueError(f"Unknown service action: {action}")
    script = Path(script) if script is not None else service_script()
    if script is None:
        raise FileNotFoundError("The service script is not part of this installation")
    command = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script),
               "-Action", action]
    if action in ("benchmark", "tune"):
        command += ["-TestSet", test_set]
        if repeats:
            command += ["-Repeats", str(int(repeats))]
        if device:
            command += ["-Device", device]
    if action == "select":
        if not policy:
            raise ValueError("select needs a policy")
        command += ["-Policy", policy]
    if no_restart and action in ("tune", "select"):
        command.append("-NoRestart")
    return command
