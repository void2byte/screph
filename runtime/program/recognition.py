"""Runtime CV client. Signed service bootstrap carries only public endpoint material."""

from hashlib import sha256
import hmac
from ipaddress import IPv4Address
import json
from threading import Lock
from time import time
from uuid import uuid4

from runtime.transport import zenoh_link as link
from screph_client.contracts import MAX_PIXELS, MAX_REPLY, RecognitionError, RecognitionUnavailable, sign
from screph_client.framing import Parts, pack, pack_parts, unpack
from screph_client.recognition import RecognitionClient
from screph_client.transport import SignedChannel

BOOTSTRAP = "/runtime/zenoh"


def proof(key, ticket, offer):
    data = json.dumps(offer, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    return sign(key, BOOTSTRAP, ticket, link.VERSION, data)


def request_auth(key, path, stamp, identity, meta, payload):
    """Cover both the image descriptor and the exact binary payload."""
    marker = identity + "." + sha256(pack(meta)).hexdigest() if meta is not None else identity
    return sign(key, path, stamp, marker, payload)


class ServiceChannel:
    """One assigned service per application session. Never replay a failed request."""

    def __init__(self, host, port, key):
        address = IPv4Address(host)
        if not address.is_private or address.is_unspecified or address.is_multicast:
            raise RecognitionError("Runtime needs an assigned private IPv4 address")
        boot = SignedChannel(host, port, key)
        self.endpoint, self.key, self.lock = boot.endpoint, bytes(key), Lock()
        self.ticket = uuid4().hex
        self.serial = 0
        local = link.identity(link.LOOPBACK)
        request = dict(version=link.VERSION, ticket=self.ticket, certificate=local["certificate_base64"])
        try:
            offer, payload = boot.request(BOOTSTRAP, pack(request), timeout=8)
            auth = offer.pop("proof", "")
            if (payload or set(offer) != {"version", "ticket", "certificate", "port"}
                    or offer["version"] != link.VERSION or offer["ticket"] != self.ticket
                    or not hmac.compare_digest(auth, proof(self.key, self.ticket, offer))):
                raise RecognitionError("Unverified Runtime recognition owner")
            self.offset = boot.clock_offset
            self.peer = link.Requester(host, offer["port"], self.ticket, local, offer["certificate"],
                                       image_sender=True)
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
            head = dict(path=path, request=identity, stamp=stamp, meta=meta,
                        auth=request_auth(self.key, path, stamp, identity, meta, data))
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


def service_client(host, port, key):
    """Reuse the project, revision, immutable frame and result contracts of screph_client."""
    channel = ServiceChannel(host, port, key)
    encoding = "raw" if IPv4Address(host).is_loopback else "zstd"
    return RecognitionClient(host, port, key, frame_encoding=encoding, channel=channel)
