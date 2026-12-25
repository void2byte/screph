"""Only the private Zenoh owner can contact the interactive capture worker."""

from __future__ import annotations

import argparse
from contextlib import ExitStack
import ctypes
import os
import re
from time import monotonic

from screph_client.framing import unpack

from .zenoh_owner import serve_exchange

from ._interactive import interactive_capture, require_console, resident_window, worker_connection
from .protocol import (CaptureError, MAX_BODY, MAX_HEADER, VERSION, Parts, message, parse,
                       require, token)


def _error(request, error):
    header, _ = parse(request)
    reason = str(error) if isinstance(error, CaptureError) else "capture.console_failure"
    return message(dict(version=VERSION, request_id=header["request_id"], binding=header["binding"],
                        result="error", reason=reason))


def relay(stack, assignment, *, endpoint="capture", on_connect=None, resident=False, presentation=None):
    """Keep the Windows console handoff private and check the first operation before starting WGC."""
    pipe = None
    require(not resident or endpoint == "window", "invalid_endpoint")

    def exchange(request):
        nonlocal pipe
        deadline = None
        try:
            if pipe is None:
                header, payload = parse(request)
                require(not payload and header.get("op") == "open" and header.get("version") == VERSION, "not_open")
                if resident:
                    budget = header.get("timeout_ms")
                    require(type(budget) is int and 0 < budget <= 120_000, "invalid_timeout")
                    # The serial and control owners are already paired. Return a
                    # correlated refusal within the caller's single opening budget.
                    deadline = monotonic() + min(110., budget / 1000) - min(1., budget / 4000)
                    environment = stack.enter_context(presentation.worker(assignment)) if presentation else None
                    if environment is None:
                        pipe = stack.enter_context(resident_window(deadline=deadline))
                    else:
                        pipe = stack.enter_context(resident_window(deadline=deadline, environment=environment))
                    require(monotonic() < deadline, "console_deadline")
                else:
                    pipe = stack.enter_context(interactive_capture(endpoint=endpoint))
                # Only this local relay may set the outer deadline. The child
                # shares the same system monotonic clock, even across a VM link.
                private = assignment if deadline is None else dict(assignment, open_until_ms=int(deadline * 1000))
                pipe.send_bytes(message(private))
                if on_connect is not None:
                    on_connect(pipe)
            pipe.send_bytes(request)
            wait = 125 if deadline is None else deadline - monotonic()
            require(wait > 0 and pipe.poll(wait), "console_deadline")
            head = pipe.recv_bytes(MAX_HEADER + 4)
            require(deadline is None or monotonic() < deadline, "console_deadline")
            # The OS handoff is serial and PID-bound. Keep the two buffers separate up to Zenoh.
            row, extra = unpack(head)
            require(not extra, "invalid_message")
            if row.get("result") != "frame":
                return head
            require(pipe.poll(10), "console_deadline")
            return Parts(head, pipe.recv_bytes(MAX_BODY - len(head)))
        except (OSError, EOFError, CaptureError) as error:
            return _error(request, error)

    return exchange


def send_result(pipe, result):
    if isinstance(result, Parts):
        pipe.send_bytes(result.attachment)
        pipe.send_bytes(result.payload)
    else:
        pipe.send_bytes(result)


def _read(pipe):
    require(pipe.poll(120), "console_idle")
    return pipe.recv_bytes(MAX_HEADER + 4)


def worker(pipe):
    assignment, data = parse(_read(pipe))
    request = _read(pipe)
    source = None
    try:
        require_console(os.getpid())
        require(not ctypes.windll.user32.GetSystemMetrics(0x1000), "console_required")
        require(not data and assignment["driver"] in ("hardware", "warp")
                and token(assignment["node"]) and token(assignment["slot"]), "invalid_target")
        os.environ["SCREPH_WGC_D3D_DRIVER"] = assignment["driver"]
        os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
        from .window import WindowSource
        source = WindowSource(assignment["pid"], hwnd=assignment["hwnd"])
        publisher = source.publish(node=assignment["node"], slot=assignment["slot"],
                                   encoding=assignment["encoding"])
    except Exception as error:
        if source is not None:
            source.close("open refused")
        pipe.send_bytes(_error(request, error))
        return
    try:
        while True:
            require_console(os.getpid())
            send_result(pipe, publisher.exchange(request))
            if publisher.closed:
                return
            request = _read(pipe)
    finally:
        publisher.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    job = modes.add_parser("worker")
    job.add_argument("--ticket", required=True)
    job.add_argument("--relay-pid", type=int, required=True)
    endpoint = modes.add_parser("relay")
    endpoint.add_argument("--node", required=True)
    endpoint.add_argument("--slot", required=True)
    endpoint.add_argument("--pid", required=True, type=int)
    endpoint.add_argument("--hwnd", type=int)
    endpoint.add_argument("--driver", choices=("hardware", "warp"), required=True)
    endpoint.add_argument("--encoding", choices=("raw", "zstd"), required=True)
    args = vars(parser.parse_args())
    if args.pop("mode") == "worker":
        require(re.fullmatch("[0-9a-f]{32}", args["ticket"]), "invalid_ticket")
        with worker_connection(args["ticket"], args["relay_pid"]) as pipe:
            worker(pipe)
    else:
        with ExitStack() as stack:
            serve_exchange(relay(stack, args), image_sender=True)


if __name__ == "__main__":
    main()
