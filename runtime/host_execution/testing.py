"""Local deterministic qualification using the same grants, ledger, envelopes and frames."""

from contextlib import ExitStack
from threading import Event, Thread
from uuid import uuid4

from runtime.transport import zenoh_link as z

from runtime.host_capture.session import HostCaptureSession
from runtime.host_capture.protocol import VERSION, parse, require

from .drag import DRAG, areas
from .protocol import read
from .session import ExecutionSession


class RecordingDrag:
    operations = (DRAG,)

    def __init__(self, resource="fixture.pointer"):
        self.resource = resource
        self.calls = []
        self.cancelled = Event()

    def validate(self, operation, arguments, binding):
        areas(operation, arguments, binding)

    def perform(self, operation, arguments, binding, checkpoint):
        rectangles = areas(operation, arguments, binding)
        checkpoint("moving")
        checkpoint("applying")
        self.calls.append(rectangles)
        return "confirmed"

    def cancel(self):
        self.cancelled.set()

    def close(self):
        self.cancel()


class DropReceipt:
    """Discard exactly one submit reply after delivery. Never wrap production retries."""

    def __init__(self, channel):
        self.channel = channel
        self.lost = False

    def exchange(self, request, timeout, stop):
        answer = self.channel.exchange(request, timeout, stop)
        if not self.lost and read(request)["op"] == "submit":
            self.lost = True
            raise TimeoutError("fixture.lost_receipt")
        return answer

    def close(self):
        self.channel.close()


class LocalLane:
    def __init__(self, node, lane):
        self.node, self.lane = node, lane

    def exchange(self, body, timeout, stop):
        if self.lane == "frames":
            return self.node.capture(body)
        return self.node.exchange(self.lane, body)

    def close(self):
        if self.lane == "frames":
            self.node.close()


def connect(node, *, lose_receipt=False):
    binding = node.binding
    frames = HostCaptureSession(LocalLane(node, "frames"), node=binding.node, slot=binding.slot,
                                kind=binding.kind, encoding=binding.encoding)
    commands = LocalLane(node, "commands")
    if lose_receipt:
        commands = DropReceipt(commands)
    return ExecutionSession(frames, commands, LocalLane(node, "control"),
                            run_id=node.grant.run, release=node.grant.release)


def offer(stack, exchange, *, idle=120, active_lease=None):
    server, caller = z.identity(z.LOOPBACK), z.identity(z.LOOPBACK)
    ticket, port = uuid4().hex, z.free_port(z.LOOPBACK)
    peer = z.Responder(z.LOOPBACK, port, ticket, server, caller["certificate_base64"],
                       client=z.LOOPBACK, limit=8196)
    stack.callback(peer.close)
    stop = Event()
    worker = Thread(target=peer.serve, args=(exchange, stop), kwargs=dict(idle=idle, active_lease=active_lease),
                    daemon=True)
    worker.start()
    stack.callback(worker.join, 3)
    stack.callback(stop.set)
    return port, ticket, caller, server["certificate_base64"]


class PeerLane:
    def __init__(self, address):
        self.peer = z.Requester(z.LOOPBACK, *address)

    def exchange(self, request, timeout, stop):
        return self.peer.exchange(request, timeout, stop, limit=z.MAX_BYTES)

    def close(self):
        self.peer.close()


def serve_fixture(create_node, pipe):
    """Like the window worker, issue the grant at capture open, after all three handshakes."""
    node = None

    def capture(body):
        nonlocal node
        if node is None:
            header, data = parse(body)
            require(not data and header.get("version") == VERSION and header.get("op") == "open", "not_open")
            node = create_node()
        return node.capture(body)

    def exchange(lane, body):
        require(node is not None, "not_open")
        return node.exchange(lane, body)

    try:
        with ExitStack() as stack:
            pipe.send([offer(stack, capture), offer(stack, lambda body: exchange("commands", body)),
                       offer(stack, lambda body: exchange("control", body))])
            pipe.recv()
    finally:
        if node is not None:
            node.close()


def open_fixture(pipe, *, node, slot, kind, encoding, run_id, release):
    if not pipe.poll(40):
        raise TimeoutError("fixture.not_ready")
    with ExitStack() as stack:
        def lane(offer):
            channel = PeerLane(offer)
            stack.callback(channel.close)
            return channel

        pictures, commands, control = map(lane, pipe.recv())
        frames = HostCaptureSession(pictures, node=node, slot=slot, kind=kind, encoding=encoding)
        session = ExecutionSession(frames, commands, control, run_id=run_id, release=release)
        stack.pop_all()
        return session
