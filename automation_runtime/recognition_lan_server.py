"""Process entry of the LAN recognition server for this computer's settings.

``python -m automation_runtime.recognition_lan_server [--parent-pid N | --runtime-port PORT ...] [--runtime-loopback] [--diagnostics] [--cv-max-lanes N] [--priority NAME]``

Composition only: it resolves the stored bind address, port, allowed clients,
published markup projects, the shared key, the selected OCR environment and
its execution and the device of template search (``recognition_hardware``), then serves text (ADR-042) and markup recognition (ADR-044) at
the bind address and at this computer's addresses inside allowed client
networks (a virtual switch; ``also`` in the ready event). With ``--parent-pid`` the server stops when that program is
gone; without it the process runs until it is stopped.

The server and its text model worker run above normal priority by default: other
programs of the computer (tests, builds, a virtual machine) must not delay the
answers its clients wait for. ``--priority normal`` returns to the ordinary class.

Progress is one JSON object per stdout line for the settings page, stamped
with UTC time (``at``); refusals and optional request diagnostics name the client and the
route so a client's failure can be matched. No pixels, text, paths of
published projects or key ever appear there.
"""
from __future__ import annotations

if __name__ == "__main__":  # before every other project import: a loaded module cannot be replaced
    from runtime.program_changes.startup import activate_worker

    activate_worker()

import argparse
from datetime import datetime, timezone
import itertools
import json
import os
import sys
import threading

from utils import process_priority, system_memory

LOW_MEMORY_BYTES = 2 * 1024 ** 3


def emit(event, **fields):
    at = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    # Send the line and its terminator together, including simultaneous diagnostic events.
    sys.stdout.write(json.dumps(dict(event=event, at=at, **fields), ensure_ascii=True) + "\n")
    sys.stdout.flush()


def _watch_memory(stopping, *, interval=30.0):
    """Name a computer that runs out of memory. Without this only single recognition failures show it."""
    low = False
    while not stopping.wait(interval):
        available = system_memory.available_bytes()
        if available is None:
            return
        if available < LOW_MEMORY_BYTES and not low:
            emit("memory_low", available_mb=available >> 20)
        # One event per shortage, not one per small change around the limit.
        low = available < LOW_MEMORY_BYTES * (2 if low else 1)


def _listeners(settings, loopback):
    """A local Runtime shares the same project revisions, frame caches, engine and queues as LAN clients."""
    from vision.ocr_lan_server import listen_addresses

    addresses = listen_addresses(settings.bind_address, settings.allowed_clients)
    local = "127.0.0.1"
    if loopback and local not in addresses:
        addresses = (*addresses, local)
    return [(address, local if loopback and address == local else settings.allowed_clients)
            for address in addresses]


def _reuse_settings(settings, desktop_file=None):
    """Windows tasks share only the desktop's recognition optimizations.

    The private service profile still owns the listener, key, projects and model.
    Never initialize a second SettingsManager or write into the desktop profile.
    """
    from settings_core import JsonSettingsStore
    from vision.recognition_options import REUSE_DEFAULTS
    from .recognition_reuse import reuse_options

    if desktop_file is None:
        return reuse_options({name: getattr(settings, name) for name in REUSE_DEFAULTS})
    values = JsonSettingsStore(desktop_file).load()
    for group in ("cv", "ocr", "server"):
        values = values.get(group, {})
        if not isinstance(values, dict):
            raise ValueError("Invalid recognition settings group in desktop profile")
    return reuse_options({name: values[name] for name in REUSE_DEFAULTS if name in values})


def main(argv=None):
    from .recognition_pool import DEFAULT_LANES

    parser = argparse.ArgumentParser()
    parser.add_argument("--cv-max-lanes", type=int, choices=range(DEFAULT_LANES, 17),
                        help="Concurrent CV jobs across sessions. A single session retains its base width.")
    parser.add_argument("--diagnostics", action="store_true",
                        help="Log requests and CV waits, monitor memory and enable panel snapshots.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--parent-pid", type=int)
    mode.add_argument("--runtime-port", type=int, action="append", default=[],
                      help="Standalone Runtime data port on each LAN listener. Repeat for concurrent sessions.")
    parser.add_argument("--runtime-loopback", action="store_true",
                        help="Also serve this PC's signed Runtime requests at 127.0.0.1 on the configured port.")
    parser.add_argument("--reuse-settings-from", metavar="FILE",
                        help="Read only the recognition reuse settings from this desktop settings file.")
    parser.add_argument("--priority", choices=process_priority.PRIORITIES, default=process_priority.ABOVE_NORMAL,
                        help="Scheduling priority of the server and its text model worker.")
    args = parser.parse_args(argv)
    if args.parent_pid is not None and args.runtime_loopback:
        parser.error("A Desktop child cannot own a Runtime endpoint")
    # Allow two full batches plus an independent session on the 12-CPU host.
    standalone_limit = min(16, 3 * DEFAULT_LANES)
    limit = args.cv_max_lanes or (DEFAULT_LANES if args.parent_pid is not None else standalone_limit)
    # Before anything heavy: a class above normal is not inherited from the launcher.
    process_priority.set_process_priority(args.priority)
    server = None
    extras, serving = [], []
    finished = threading.Event()
    engine = None
    recognition = None
    close_monitor = None
    try:
        from screen_selector.cv.methods.text_ocr import settings_access
        from screen_selector.cv.methods.text_ocr.gui import DEFAULT_OCR_BACKEND
        from settings_modules.settings_manager import SettingsManager
        from utils.app_paths import get_runtime_file
        from vision import compute_calibration, ocr_lan_contracts, ocr_lan_server, template_compute
        from . import recognition_hardware, recognition_service
        from .recognition_zenoh import recognition_listener

        emit("starting")
        settings = settings_access.ocr_server_settings(SettingsManager.instance())
        reuse = _reuse_settings(settings, args.reuse_settings_from)
        key = ocr_lan_contracts.read_shared_key()
        projects = ocr_lan_contracts.parse_projects(settings.projects)
        # Where template search runs on this computer: the stored policy and hardware benchmark.
        compute = template_compute.configure(template_compute.resolve(
            compute_calibration.prepare(recognition_hardware.profile_path())))
        compute.count_maps = args.diagnostics
        compute.share_device(limit)
        engine = ocr_lan_server.LocalEngine(
            settings_access.neural_ocr_command_for_panel(None), settings_access.neural_ocr_execution_for_panel(None),
            on_worker=lambda pid: process_priority.set_process_priority(args.priority, pid))

        def recognize_text(image, *, backend, command=None, timeout_sec=30.0, execution=None):
            # The text model has one queue for every route of this server.
            return engine.recognize(image, backend, float(timeout_sec))[0]

        def report_wait(row):
            emit("cv_wait", **row, template_compute=compute.status())

        def report_request(row):
            emit("request", served=next(served), server_ms=round(row["server_ms"]),
                 client=row.get("client"), path=row.get("path"))

        recognition = recognition_service.ProjectRecognition(
            projects, get_runtime_file("recognition_server", "snapshots"),
            text_recognizer=recognize_text, text_backends=engine.backends,
            cv_max_lanes=limit, reuse=reuse,
            on_wait=report_wait if args.diagnostics else None,
            lifecycle="desktop" if args.parent_pid else "standalone")
        routes = recognition.routes()
        served = itertools.count(1) if args.diagnostics else None

        def status():
            return {**recognition.status(), "template_compute": compute.status()}

        def listener(address, clients):
            return ocr_lan_server.LanOCRServer(
                address, settings.port, clients, key, engine,
                on_request=report_request if args.diagnostics else None,
                on_refused=lambda row: emit("refused", **row),
                routes=routes, status_extra=status,
                runtime_open=None if args.parent_pid is not None else recognition_listener(
                    address, settings.port, args.runtime_port))

        primary, *additional = _listeners(settings, args.runtime_loopback)
        server = listener(*primary)
        for address, clients in additional:
            try:
                extras.append(listener(address, clients))
            except OSError as error:
                if args.runtime_loopback and address == "127.0.0.1":
                    raise
                emit("listener_unavailable", address=address, error=f"{type(error).__name__}: {error}"[:200])
        # The model is loaded before the port is announced as ready.
        engine.prepare(DEFAULT_OCR_BACKEND)

        def stop_all():
            for each in (server, *extras):
                threading.Thread(target=each.shutdown, daemon=True).start()

        if args.parent_pid:
            ocr_lan_server.watch_parent(args.parent_pid, stop_all)
        for extra in extras:
            threading.Thread(target=extra.serve_forever, name="recognition-listener", daemon=True).start()
            serving.append(extra)
        if args.diagnostics and not args.parent_pid:
            # Optional local diagnostics must never prevent admission of CV calls.
            try:
                from .recognition_server_control import listen_for_snapshots

                close_monitor = listen_for_snapshots(
                    lambda: emit("cv_snapshot", **recognition.worker_snapshot(), template_compute=compute.status()))
            except (ImportError, OSError, RuntimeError) as error:
                emit("monitor_unavailable", error=type(error).__name__)
        emit("ready", diagnostics=args.diagnostics, cv_workers=limit, cv_per_session=DEFAULT_LANES,
             bind=settings.bind_address, also=[extra.server_address[0] for extra in extras],
             port=settings.port, runtime_ports=args.runtime_port, runtime_loopback=args.runtime_loopback,
             clients=sorted(server.clients),
             threads=engine.execution.threads,
             device=engine.device, projects=sorted(projects),
             template_device=compute.device_key, template_note=compute.note,
             pid=os.getpid(), priority=process_priority.process_priority())
        if args.diagnostics:
            threading.Thread(target=_watch_memory, args=(finished,), name="memory-watch", daemon=True).start()
        server.serve_forever()
        emit("stopped")
    except KeyboardInterrupt:
        emit("stopped")
    except Exception as error:
        emit("error", error=f"{type(error).__name__}: {error}"[:400])
        raise SystemExit(1) from None
    finally:
        finished.set()
        if close_monitor:
            close_monitor()
        for extra in serving:  # shutdown() of a listener never served would wait forever
            extra.shutdown()
        for extra in extras:
            extra.server_close()
        if server is not None:
            server.server_close()
        if recognition is not None:
            try:
                recognition.close()
            except Exception:
                pass
        if engine is not None:
            try:
                engine.close()
            except Exception:
                pass
        try:
            from vision import template_compute
            template_compute.configure(None)  # releases the selected device
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
