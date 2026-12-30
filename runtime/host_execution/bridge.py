"""Three bounded pipes for one interactive Windows worker. Entry modules supply local policies."""

from __future__ import annotations

import argparse
from contextlib import ExitStack
import ctypes
import os
import re
from threading import Thread
from time import monotonic
from uuid import uuid4

from runtime.host_capture import console as capture
from runtime.host_capture._interactive import relay_connection, require_console, worker_connection
from runtime.host_capture.protocol import CaptureError, number, parse, token
from runtime.host_capture.zenoh_owner import serve_exchange
from runtime.transport.zenoh_link import FRAME_POOLS

from .ledger import journal_directory
from .owner import ExecutionNode
from .protocol import LIMIT, Refused, hex_string, read, reply_limit, require, respond

LANES = ("commands", "control")

# Private pipe only. A network envelope always carries at least its four-byte header.
_CHECK_LEASE = b"\x00"
_LEASE_ACTIVE = b"\x01"


class WorkerContact:
    """Ask the bound worker, never the network peer, whether a quiet lane is still in use."""

    def __init__(self):
        self._pipe = None

    def bind(self, pipe):
        require(self._pipe is None, "execution.route")
        self._pipe = pipe

    def active(self):
        # Called by the serial relay between exchanges. No source or executor call.
        if self._pipe is None:
            return False
        try:
            self._pipe.send_bytes(_CHECK_LEASE)
            return self._pipe.poll(3) and self._pipe.recv_bytes(1) == _LEASE_ACTIVE
        except (EOFError, OSError, ValueError):
            return False


def _read_bound(pipe, node, limit):
    """A quiet lane can outlive its idle interval only with the original control heartbeat."""
    while True:
        if not pipe.poll(120):
            node.watch.check(allow_pause=True)
            continue
        body = pipe.recv_bytes(limit)
        if body != _CHECK_LEASE:
            return body
        require_console(os.getpid())
        require(node.watch.contacted, "execution.still_opening")
        node.watch.check(allow_pause=True)  # No serial here. This probe cannot extend the grant.
        pipe.send_bytes(_LEASE_ACTIVE)


def _ticket(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{32}", value)


def identifiers(a):
    return token(a["run"]) and token(a["node"])


def validate_routes(a):
    for lane in LANES:
        route = a[lane]
        require(isinstance(route, dict) and set(route) == {"pid", "ticket"}
                and number(route["pid"], 1, 2**32 - 1) and _ticket(route["ticket"]), "execution.route")
    require(a["commands"]["pid"] != a["control"]["pid"]
            and a["commands"]["ticket"] != a["control"]["ticket"], "execution.route")
    return a


def relay(stack, lane, endpoint, validate, review=None, *, contact, resident=False, window_query=None, presentation=None):
    """One private session per lane. Do not start a worker before prepare and open."""
    channel = None

    def prepare(op, fields):
        nonlocal channel
        if lane == "control" and op in ("window.receipt", "window.input_state", "window.find") and window_query is not None:
            return window_query(op, fields)
        if lane == "frames" and review is not None and op in ("attempt.inspect", "attempt.resolve"):
            return review(fields, resolve=op == "attempt.resolve")
        require(op == "prepare")
        if lane == "frames":
            channel = capture.relay(stack, validate(fields), endpoint=endpoint, on_connect=contact.bind,
                                    resident=resident, presentation=presentation)
            return "ready"
        require(not fields)
        ticket = uuid4().hex
        pipe = None

        def forward(request):
            nonlocal pipe
            require(len(request) <= LIMIT)
            if pipe is None:
                # The frame worker checks the relay process ID before accepting this ticket.
                pipe = stack.enter_context(relay_connection(ticket))
                if lane == "commands":
                    contact.bind(pipe)
            pipe.send_bytes(request)
            require(pipe.poll(50), "execution.timeout")
            return pipe.recv_bytes(reply_limit("open") if lane == "commands" else LIMIT)

        channel = forward
        return dict(ticket=ticket, pid=os.getpid())

    def exchange(request):
        require(len(request) >= 4, "execution.invalid_message")
        if channel is None:
            return respond(request, prepare)
        return channel(request)

    return exchange


def _service(node, lane, route):
    try:
        with worker_connection(route["ticket"], route["pid"]) as pipe:
            while True:
                request = _read_bound(pipe, node, LIMIT)
                answer = node.exchange(lane, request)
                pipe.send_bytes(answer)
                if read(request)["op"] == "end" and "result" in read(answer):
                    return
    except (OSError, EOFError, CaptureError, Refused):
        pass
    finally:
        node.watch.stop("execution.disconnected")


def serve(stack, assignment, prepare, *, resource, slot, release, encoding="zstd", instance_id=None,
          admission=None, opening_deadline=None):
    def open_pair(owner):
        # The local worker chooses the resource. No window or device before ledger admission.
        with ExitStack() as opening:
            source, create_device = prepare(owner)
            opening.callback(source.close, "execution open refused")
            publisher = source.publish(node=assignment["node"], slot=slot, encoding=encoding)
            device = create_device(source.native_window)
            opening.pop_all()
            return publisher, device

    def clock_ns():
        from runtime.host_capture.window import qpc_ns
        return qpc_ns()

    node = ExecutionNode(journal_directory(), resource=resource, open_pair=open_pair, run=assignment["run"],
                         instance_id=instance_id, admission=admission, opening_deadline=opening_deadline,
                         release=release, clock_ns=clock_ns, heartbeat_ns=15_000_000_000)
    stack.callback(node.close)
    for lane in LANES:
        thread = Thread(target=_service, args=(node, lane, assignment[lane]), daemon=True,
                        name="execution-" + lane)
        thread.start()
    return node


def worker(pipe, validate, start):
    assignment, data = parse(capture._read(pipe))
    request = capture._read(pipe)
    try:
        require_console(os.getpid())
        require(not ctypes.windll.user32.GetSystemMetrics(0x1000), "execution.console_required")
        require(not data)
        # A caller cannot add this private field to a validated network assignment.
        until = assignment.pop("open_until_ms", None)
        pairing = assignment.pop("owner_pairing", None)
        if until is not None:
            require(number(until, 1) and 0 < until / 1000 - monotonic() <= 110, "execution.open_deadline")
        validate(assignment)
        if pairing is not None:
            require(until is not None and hex_string(pairing), "window.wrong_peer")
            assignment["owner_pairing"] = pairing
        os.environ["SCREPH_WGC_D3D_DRIVER"] = assignment["driver"]
        os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
        with ExitStack() as stack:
            node = start(stack, assignment, opening_deadline=None if until is None else until / 1000)
            while True:
                require_console(os.getpid())
                result = node.capture(request)
                if node.publisher.closed:
                    break
                capture.send_result(pipe, result)
                del result
                request = _read_bound(pipe, node, capture.MAX_HEADER + 4)
        # A close acknowledgement includes releasing the device, lease, WGC and any owned window.
        capture.send_result(pipe, result)
    except Exception as error:
        if isinstance(error, Refused):
            error = CaptureError("capture." + error.code)
        pipe.send_bytes(capture._error(request, error))


def main(endpoint, validate, start, *, review=None, window_query=None):
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    job = modes.add_parser("worker")
    job.add_argument("--ticket", required=True)
    job.add_argument("--relay-pid", type=int, required=True)
    relay_parser = modes.add_parser("relay")
    relay_parser.add_argument("lane", choices=(*LANES, "frames"))
    relay_parser.add_argument("--image-pool-bytes", type=int, choices=FRAME_POOLS)
    args = parser.parse_args()
    if args.mode == "worker":
        from screph_process.platform_support import raise_process_priority

        raise_process_priority()
        require(_ticket(args.ticket))
        with worker_connection(args.ticket, args.relay_pid) as pipe:
            worker(pipe, validate, start)
    else:
        require(args.image_pool_bytes is None or (endpoint == "window" and args.lane == "frames"),
                "window.invalid_image_pool")
        with ExitStack() as stack:
            contact = WorkerContact()
            serve_exchange(relay(stack, args.lane, endpoint, validate, review, contact=contact, window_query=window_query),
                           image_pool_bytes=args.image_pool_bytes, active_lease=contact.active)
