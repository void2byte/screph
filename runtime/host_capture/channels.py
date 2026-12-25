"""Direct recording and one private Zenoh query lane per managed process."""

import json
from ipaddress import IPv4Address
from time import monotonic, sleep
from uuid import uuid4

from screph_process.pipe_transport import BoundedProcessTransport

from runtime.transport import zenoh_link as link
from .protocol import CaptureError, MAX_BODY, MAX_HEADER, require


class RecordingChannel:
    """Exercise the exact wire codec in a trusted process with a supplied recording."""

    def __init__(self, publisher):
        self._publisher = publisher

    def exchange(self, request, timeout, stop):
        return self._publisher.exchange(request)

    def close(self):
        require(self._publisher.close(), "cleanup_incomplete")


class ZenohChannel:
    """The child stream carries only a one-use invitation, readiness and lifetime."""

    def __init__(self, command, *, cwd=None, response_limit=MAX_BODY, endpoint=None):
        require(type(response_limit) is int and 4 <= response_limit <= MAX_BODY, "message_size")
        self._limit = response_limit
        self._done = self._broken = False
        self._peer = None
        ticket = uuid4().hex
        if endpoint is None:
            host, port = link.LOOPBACK, link.free_port(link.LOOPBACK)
        else:
            host, port = endpoint
            require(IPv4Address(host).is_private and not IPv4Address(host).is_loopback, "invalid_endpoint")
        owner, caller = link.identity(host), link.identity(link.LOOPBACK)
        invitation = dict(version=link.VERSION, host=host, port=port, ticket=ticket,
                          identity=owner, trust=caller["certificate_base64"])
        self._pipe = BoundedProcessTransport(command, cwd=cwd, max_command_bytes=MAX_HEADER, max_stdout_bytes=128)
        self._pipe.start()
        try:
            self._pipe.send(json.dumps(invitation).encode("ascii") + b"\n")
            deadline = monotonic() + 20
            ready = bytearray()
            while b"\n" not in ready:
                self._pipe.wait_output(.05)
                ready.extend(self._pipe.drain()[0])
                require(self._pipe.snapshot()["thread_alive"] and monotonic() < deadline, "zenoh_start")
            require(bytes(ready).strip() == link.VERSION.encode(), "zenoh_start")
            self._peer = link.Requester(host, port, ticket, caller, owner["certificate_base64"])
        except BaseException as error:
            self._pipe.kill()
            if isinstance(error, link.LinkError):
                raise CaptureError("capture." + str(error)) from None
            raise

    def exchange(self, request, timeout, stop):
        require(not self._broken and not self._done, "disconnected")
        require(4 <= len(request) <= MAX_HEADER + 4, "message_size")
        try:
            response = self._peer.exchange(request, timeout, stop, limit=self._limit)
            require(len(response) >= 4, "message_size")
            return response
        except link.LinkError as error:
            self._broken = True
            self._pipe.kill()
            raise CaptureError("capture." + str(error)) from None

    def close(self):
        if self._done:
            return
        try:
            self._peer.close()
            if not self._broken and self._pipe.snapshot()["thread_alive"]:
                self._pipe.send(b"\n")
        except Exception:
            self._broken = True
            self._pipe.kill()
        deadline = monotonic() + 8
        while self._pipe.snapshot()["thread_alive"] and monotonic() < deadline:
            if monotonic() > deadline - 3:
                self._pipe.kill()
            sleep(.02)
        state = self._pipe.snapshot()
        require(not state["thread_alive"] and (state.get("cleanup") or {}).get("complete"),
                "transport_cleanup_incomplete")
        self._done = True
        require(not self._broken and state["exit_code"] == 0, "disconnected")
