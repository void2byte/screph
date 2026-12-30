"""Runtime CV. Bind the recognition contract and peer certificates before opening one mTLS link."""

from hashlib import sha256
import hmac
from ipaddress import IPv4Address
import json
from threading import Lock
from time import time
from uuid import uuid4

from runtime.transport import zenoh_link as link
from screph_client.contracts import (DEFAULT_FRAME_MODE, FRAME_MODES, MAX_PIXELS, MAX_REPLY,
                                     RECOGNITION_SCHEMA, RecognitionError, RecognitionUnavailable, sign, sign_digest)
from screph_client.framing import Parts, pack, pack_parts, unpack
from screph_client.recognition import RecognitionClient
from screph_client.transport import SignedChannel

BOOTSTRAP = "/runtime/zenoh"


def proof(key, ticket, offer):
    data = json.dumps(offer, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    return sign(key, BOOTSTRAP, ticket, link.VERSION, data)


def request_auth(key, path, stamp, identity, body):
    """Cover both the image descriptor and the exact binary payload."""
    if isinstance(body, Parts):
        marker = identity + "." + sha256(body.attachment).hexdigest()
        return sign_digest(key, path, stamp, marker, body.payload_digest())
    return sign(key, path, stamp, identity, body)


class ServiceChannel:
    """One assigned service per application session. Never replay a failed request."""

    def __init__(self, host, port, key, *, frame_mode, frame_size_px=None):
        if frame_mode not in FRAME_MODES:
            raise ValueError("frame_mode must be fast or verified")
        address = IPv4Address(host)
        if not address.is_private or address.is_unspecified or address.is_multicast:
            raise RecognitionError("Runtime needs an assigned private IPv4 address")
        # A forwarded ZBytes already belongs to its sender's pool. A decoded LAN frame
        # needs space here when the next hop is a local service.
        pool = link.FRAME_POOLS[0]
        if frame_size_px is not None:
            if type(frame_size_px) not in (tuple, list) or len(frame_size_px) != 2:
                raise ValueError("invalid_geometry")
            pool = link.frame_pool_bytes(*frame_size_px)
        self.image_pool_bytes = pool if address.is_loopback else None
        boot = SignedChannel(host, port, key)
        self.endpoint, self.lock = boot.endpoint, Lock()
        self._frame_mode = frame_mode
        self._request_key = bytes(key) if frame_mode == "verified" else None
        self.ticket = uuid4().hex
        self.serial = 0
        local = link.identity(link.LOOPBACK)
        session = dict(version=link.VERSION, schema=RECOGNITION_SCHEMA, frame_mode=frame_mode, ticket=self.ticket)
        request = dict(session, certificate=local["certificate_base64"])
        try:
            offer, payload = boot.request(BOOTSTRAP, pack(request), timeout=8)
            auth = offer.pop("proof", "")
            if (payload or set(offer) != session.keys() | {"certificate", "port"}
                    or any(offer[field] != value for field, value in session.items())
                    or not hmac.compare_digest(auth, proof(bytes(key), self.ticket, offer))):
                raise RecognitionError("Unverified Runtime recognition owner")
            self.offset = boot.clock_offset
            self.peer = link.Requester(host, offer["port"], self.ticket, local, offer["certificate"],
                                       image_pool_bytes=self.image_pool_bytes)
        except (link.LinkError, TypeError, ValueError):
            raise RecognitionUnavailable("Runtime recognition owner unavailable") from None
        finally:
            boot.close()

    def request(self, path, body=b"", *, timeout=30):
        with self.lock:
            if len(body) > MAX_PIXELS:
                raise RecognitionError("Runtime recognition request too large")
            self.serial += 1
            stamp = repr(time() + self.offset)
            identity = f"{self.ticket}.{self.serial}"
            meta, data = unpack(body) if isinstance(body, Parts) else (None, body)
            # The signed bootstrap fixes the peer and mode. TLS protects the link in both modes.
            head = dict(path=path, request=identity, stamp=stamp, meta=meta)
            if self._frame_mode == "verified":
                head["auth"] = request_auth(self._request_key, path, stamp, identity, body)
            request = pack_parts(head, data)
            try:
                reply = self.peer.exchange(request, timeout, None, limit=MAX_REPLY)
                row, payload = unpack(reply)
                if (row.get("request") != identity or type(row.get("status")) is not int
                        or not isinstance(row.get("value"), dict)):
                    self.close()
                    raise RecognitionUnavailable("Uncorrelated Runtime recognition response")
                value, status = row["value"], row["status"]
                if status != 200:
                    raise RecognitionError(value.get("error", "Recognition refused"), status=status, payload=value)
                return value, payload
            except link.LinkError:
                raise RecognitionUnavailable("Runtime recognition interrupted") from None

    def close(self):
        self.peer.close()


def service_client(host, port, key, *, frame_mode=DEFAULT_FRAME_MODE, frame_size_px=None):
    """Open one CV session. Pass (width, height) to size the local pool for newly decoded frames."""
    channel = ServiceChannel(host, port, key, frame_mode=frame_mode, frame_size_px=frame_size_px)
    encoding = "raw" if IPv4Address(host).is_loopback else "zstd"
    return RecognitionClient(host, port, key, frame_encoding=encoding, frame_mode=frame_mode, channel=channel)
