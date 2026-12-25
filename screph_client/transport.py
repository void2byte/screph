"""Signed HTTP channel to one recognition server.

One kept connection per channel, reopened after a short idle time; a server
named by host is resolved again for every new connection. Every
request carries the client time and an HMAC of the route, time, shape header
and body digest. A request the server refused for the clock difference was
not processed; the channel corrects its offset once and asks again.
"""
from __future__ import annotations

import http.client
import ipaddress
import json
import socket
import threading
import time

from .contracts import MAX_REPLY, RecognitionError, RecognitionUnavailable, port as valid_port, server_host, sign
from .framing import FRAMED, Parts, unpack

CONNECT_TIMEOUT_S = 2.0
# A kept connection idle this long is reopened before use (nothing was sent on it).
IDLE_REOPEN_S = 5.0
TRANSPORT_MARGIN_S = 5.0


def server_address(host, port) -> str:
    """The IPv4 address to connect to: the address itself, or the private one a name gives now."""
    try:
        return str(ipaddress.IPv4Address(host))
    except ValueError:
        pass
    for *_, address in socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM):
        if ipaddress.IPv4Address(address[0]).is_private:
            return address[0]
    raise OSError(f"{host} resolves to no private IPv4 address")


class _Connection(http.client.HTTPConnection):
    """Short connect budget, then the request budget on the same socket."""

    def connect(self):
        address = server_address(self.host, self.port)
        sock = socket.create_connection((address, self.port), timeout=CONNECT_TIMEOUT_S)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.settimeout(self.timeout)
        self.sock = sock


class SignedChannel:
    def __init__(self, host, port, key, *, clock=time.monotonic):
        self.host, self.port = server_host(host), valid_port(port)
        self.key, self.clock = bytes(key), clock
        self.endpoint = f"{self.host}:{self.port}"
        self._lock = threading.Lock()
        self._connection = None
        self._used = 0.0
        self._clock_offset = 0.0

    @property
    def clock_offset(self):
        return self._clock_offset

    def close(self):
        with self._lock:
            self._close()

    def _close(self):
        if self._connection is not None:
            self._connection.close()
            self._connection = None

    def _post(self, path, body, shape, extra, timeout):
        if self._connection is not None and self.clock() - self._used > IDLE_REOPEN_S:
            self._close()
        if self._connection is None:
            self._connection = _Connection(self.host, self.port, timeout=timeout)
        else:
            self._connection.timeout = timeout
            if self._connection.sock is not None:
                self._connection.sock.settimeout(timeout)
        stamp = repr(time.time() + self._clock_offset)
        headers = {"X-OCR-Time": stamp, "X-OCR-Shape": shape,
                   "Content-Type": "application/octet-stream", **extra}
        if isinstance(body, Parts):
            # http.client sends the iterable in order. A fixed length keeps the
            # same wire bytes as pack(head, pixels), including on a clock retry.
            headers["Content-Length"] = str(len(body))
            body = (body.attachment, body.payload)
        headers["X-OCR-Auth"] = sign(self.key, path, stamp, shape, body)
        try:
            self._connection.request("POST", path, body=body, headers=headers)
            response = self._connection.getresponse()
            raw = response.read(MAX_REPLY + 1)
            framed = response.getheader("Content-Type", "") == FRAMED
        except BaseException:
            self._close()
            raise
        finally:
            self._used = self.clock()
        if len(raw) > MAX_REPLY:
            self._close()
            raise RecognitionError("Recognition server reply exceeds its bound")
        payload = b""
        try:
            if framed and response.status == 200:
                value, payload = unpack(raw)
            else:
                value = json.loads(raw)
        except (ValueError, RecognitionError):
            self._close()
            raise RecognitionError("Recognition server reply is not readable") from None
        if response.status != 200 or type(value) is not dict:
            self._close()
            detail = value.get("error") if type(value) is dict else "invalid reply"
            raise RecognitionError(f"Recognition server refused the request ({response.status}): {detail}",
                                   status=response.status, payload=value if type(value) is dict else None)
        return value, payload

    def request(self, path, body=b"", *, shape="", headers=None, timeout=30.0):
        """One answered request: the JSON object and the payload of a framed reply.

        A refusal raises ``RecognitionError`` with the server's status and
        object; a transport failure raises ``RecognitionUnavailable``.
        """
        with self._lock:
            try:
                try:
                    return self._post(path, body, shape, headers or {}, timeout)
                except RecognitionError as error:
                    server_time = error.payload.get("server_time")
                    if (error.status != 403 or type(server_time) not in (int, float)
                            or abs(server_time - time.time() - self._clock_offset) < 1):
                        raise
                    self._clock_offset = server_time - time.time()
                    return self._post(path, body, shape, headers or {}, timeout)
            except (OSError, http.client.HTTPException) as error:
                raise RecognitionUnavailable(
                    f"Recognition server {self.endpoint} did not answer: {type(error).__name__}: {error}"[:300]
                ) from None
