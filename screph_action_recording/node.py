"""The part of a recording that runs on the recorded machine and talks through its standard streams.

``python -m screph_action_recording.node`` reads one request and answers it. A process started by an
SSH server has no desktop, so it passes the messages on to a worker started on the desktop of the
signed-in user. Nothing is written to the disk of this machine.
"""

from __future__ import annotations

import argparse
import logging
import os
from pathlib import Path
import platform
from queue import Queue
import sys
import threading
import time

from . import wire
from .wire import ConnectionWire, StreamWire, WireError

logger = logging.getLogger(__name__)

# The host confirms that it is still there. A lost connection must not leave a recorder behind.
HOST_SILENCE_S = 45.0
# Compressed frames waiting for a slow connection. Beyond it a frame is dropped and its row says so.
SEND_QUEUE_BYTES = 256 * 1024 * 1024


class WireSink:
    """Sends the results of a recorder without making the recorder wait for the network."""

    def __init__(self, connection, *, limit: int = SEND_QUEUE_BYTES):
        self._wire = connection
        self._queue: Queue = Queue()
        self._waiting, self._limit = 0, limit
        self._lock = threading.Lock()
        self._status_sent = 0.0
        self._last_state = None
        self.broken = threading.Event()
        self._thread = threading.Thread(target=self._send, name="recording-sender", daemon=True)
        self._thread.start()

    def frame(self, index: int, picture) -> dict:
        size = len(picture.pixels)
        with self._lock:
            if self._waiting + size > self._limit:
                self._queue.put(({"type": "frame_lost", "index": index, "error": "the connection is too slow"}, None))
                return {}
            self._waiting += size
        self._queue.put(({"type": "frame", "index": index}, picture))
        return {}

    def event(self, row: dict) -> None:
        self._queue.put(({"type": "event", "row": row}, None))

    def record(self, row: dict) -> None:
        self._queue.put(({"type": "record", "row": row}, None))

    def status(self, status: dict) -> None:
        # Status is for people: a change of state at once, the counters once a second.
        now, state = time.monotonic(), (status["state"], status["window_unavailable"], status["error"])
        if state == self._last_state and now - self._status_sent < 1.0:
            return
        self._last_state, self._status_sent = state, now
        self._queue.put(({"type": "status", "status": status}, None))

    def message(self, row: dict) -> None:
        self._queue.put((row, None))

    def _send(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                return
            row, picture = item
            try:
                if self.broken.is_set():
                    continue
                if picture is None:
                    self._wire.send(row)
                else:
                    head, payload = wire.pack_picture(picture)
                    self._wire.send({**row, "picture": head}, payload)
            except Exception:
                logger.exception("Sending recording data failed")
                self.broken.set()
            finally:
                if picture is not None:
                    with self._lock:
                        self._waiting -= len(picture.pixels)

    def close(self, timeout: float = 60.0) -> None:
        self._queue.put(None)
        self._thread.join(timeout)


def serve(connection) -> None:
    """Answer the one request of a connection in this process. It must run on the desktop."""
    request = connection.receive()
    if request is None:
        return
    head, _data = request
    try:
        if head.get("version") != wire.VERSION:
            raise WireError(f"the machine speaks protocol {wire.VERSION}, not {head.get('version')}")
        from .recorder import use_physical_pixels
        use_physical_pixels()
        operation = {"record": _record, "windows": _windows}.get(head.get("op"))
        if operation is None:
            raise WireError("unknown request")
        operation(connection, head)
    except Exception as exc:
        logger.exception("The request failed")
        connection.send({"type": "failed", "code": getattr(exc, "code", type(exc).__name__),
                         "error": str(exc) or type(exc).__name__})


def _windows(connection, head: dict) -> None:
    from .clock import RecordingClock
    from .window_source import WindowChoice, WindowFrames, describe_window

    frames = WindowFrames(WindowChoice(foreground=True), RecordingClock())
    try:
        frames.open()
        rows = [describe_window(window) for window in frames.windows()]
    finally:
        frames.close()
    connection.send({"type": "windows", "machine": _machine(), "windows": rows})


def _machine() -> dict:
    return {"name": platform.node(), "system": platform.platform()}


def _record(connection, head: dict) -> None:
    from .options import RecordingOptions
    from .overlay import RecordingOverlay
    from .recorder import ActionRecorder, screph_is_running
    from .window_source import WindowChoice

    sink, overlay = WireSink(connection), head.get("overlay")
    recorder = ActionRecorder(
        WindowChoice.from_dict(head["window"]), sink,
        options=RecordingOptions.from_dict(head.get("options") or {}),
        include_automation=bool(head.get("include_automation")),
        automation_devices=[tuple(pair) for pair in head.get("automation_devices") or ()],
        hotkeys=bool(head.get("hotkeys", True)),
        snapshot_owner=screph_is_running if head.get("screph_takes_snapshots") else None,
        overlay=RecordingOverlay(overlay["texts"], notice_seconds=float(overlay["notice_seconds"]))
        if overlay else None)
    listener = threading.Thread(target=_listen, args=(connection, recorder, sink),
                                name="recording-commands", daemon=True)
    listener.start()
    try:
        recorder.run()
        sink.message({"type": "finished", "summary": recorder.summary()})
    except Exception as exc:
        logger.exception("The recording failed")
        sink.message({"type": "failed", "code": getattr(exc, "code", type(exc).__name__),
                      "error": str(exc) or type(exc).__name__, "summary": recorder.summary()})
    finally:
        sink.close()


def _listen(connection, recorder, sink) -> None:
    """Commands of the host. Its silence, or the end of the connection, ends the recording."""
    heard = [time.monotonic()]

    def watch():
        while recorder.state != "stopped":
            if time.monotonic() - heard[0] > HOST_SILENCE_S or sink.broken.is_set():
                logger.warning("The host is gone, the recording stops")
                recorder.stop()
                return
            time.sleep(1.0)

    threading.Thread(target=watch, name="recording-host-watch", daemon=True).start()
    commands = {"pause": recorder.pause, "resume": recorder.resume, "stop": recorder.stop}
    while True:
        try:
            message = connection.receive()
        except Exception:
            message = None
        if message is None:
            recorder.stop()
            return
        heard[0] = time.monotonic()
        command = message[0].get("op")
        if command == "snapshot":
            picture = message[0].get("picture")
            recorder.snapshot(picture=wire.Picture(picture, message[1]) if picture else None,
                              age_ms=int(message[0].get("age_ms") or 0),
                              details=message[0].get("details") or {})
        elif command in commands:
            commands[command]()


# Passing the messages on to the desktop


def relay(connection) -> None:
    """Between the standard streams of an SSH session and a worker on the desktop."""
    from screph_process.windows_interactive import interactive_worker

    root = Path(__file__).resolve().parents[1]
    with interactive_worker(["-B", "-m", "screph_action_recording.node", "worker"],
                            name="Screph-Recording-", directory=root, time_limit="P1D") as peer:
        worker = ConnectionWire(peer)
        threading.Thread(target=_pass, args=(connection, worker, peer.close),
                         name="recording-to-desktop", daemon=True).start()
        _pass(worker, connection, None)


def _pass(source, target, finished) -> None:
    try:
        while (message := source.receive()) is not None:
            target.send(*message)
    except (OSError, WireError, EOFError):
        logger.debug("A side of the relay closed", exc_info=True)
    finally:
        if finished is not None:
            finished()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    roles = parser.add_subparsers(dest="role")
    worker = roles.add_parser("worker")
    worker.add_argument("--ticket", required=True)
    worker.add_argument("--relay-pid", type=int, required=True)
    arguments = parser.parse_args()
    if sys.stderr is not None:  # The worker on the desktop has no console and no streams.
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if arguments.role == "worker":
        from screph_process.windows_interactive import require_console, worker_connection
        with worker_connection(arguments.ticket, arguments.relay_pid) as peer:
            require_console(os.getpid())
            serve(ConnectionWire(peer))
        return
    connection = StreamWire(open(sys.stdin.fileno(), "rb", buffering=0, closefd=False),
                            open(sys.stdout.fileno(), "wb", buffering=0, closefd=False))
    # Nothing but messages may reach the stream of messages.
    sys.stdout = sys.stderr
    if os.name == "nt":
        from screph_process.windows_interactive import is_console
        if not is_console(os.getpid()):
            relay(connection)
            return
    serve(connection)


if __name__ == "__main__":
    main()
