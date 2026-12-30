"""A private point-to-point Zenoh session. Bootstrap and application policy belong to the owner."""

from base64 import b64encode
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from functools import cache
from ipaddress import IPv4Address
import json
import logging
from queue import Empty, Full, Queue
import re
import socket
from threading import Event, Lock, Thread
from time import monotonic, perf_counter, sleep
from uuid import uuid4

from runtime.sources.contracts import pixel_owner_valid
from screph_client.framing import Parts, native_payload_valid

LOOPBACK = "127.0.0.1"
VERSION = "screph.zenoh.2"
MAX_BYTES = 65 * 1024 * 1024
MAX_IMAGE_POOL_BYTES = 256 * 1024**2
FRAME_POOLS = (64 * 1024**2, 128 * 1024**2, MAX_IMAGE_POOL_BYTES)


def frame_pool_bytes(width, height):
    """Bound a local sender's pool for dense BGR8 images at a known geometry."""
    if any(type(n) is not int or not 1 <= n < 2**63 for n in (width, height)):
        raise ValueError("invalid_geometry")
    # Eight frames held by recognition, one retained by the program and one in flight.
    needed = width * height * 3 * 10
    return next((size for size in FRAME_POOLS if size >= needed), MAX_IMAGE_POOL_BYTES)


class LinkError(RuntimeError):
    """Stable transport reason. Never return configuration, certificates or library diagnostics."""


def check(ok, reason="disconnected"):
    if not ok:
        raise LinkError(reason)


def _valid_bytes(owner):
    # Pinning the Python export does not prevent the SHM watchdog from revoking its lease.
    try:
        block = owner.as_shm()
        return block is None or block.is_valid()
    except Exception:
        return False


@cache
def _lib():
    try:
        import zenoh
        pixel_owner_valid.register(zenoh.ZBytes, _valid_bytes)
        native_payload_valid.register(zenoh.ZBytes, _valid_bytes)
        return zenoh
    except ImportError:
        raise LinkError("zenoh_missing") from None


def _names(certificate, host):
    """The pinned key authenticates the peer. An address is checked only when its certificate names it."""
    from base64 import b64decode
    from cryptography import x509
    cert = x509.load_pem_x509_certificate(b64decode(certificate))
    try:
        names = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except x509.ExtensionNotFound:
        return False
    return host in names.get_values_for_type(x509.IPAddress)


def identity(host=None, *, validity_days=1):
    """Use short-lived leaves by default. A resident pairing has its own explicit rotation period."""
    check(type(validity_days) is int and 1 <= validity_days <= 365, "invalid_lifetime")
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    private = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, uuid4().hex)])
    now = datetime.now(timezone.utc)
    names = [x509.IPAddress(IPv4Address(host))] if host is not None else [x509.DNSName("screph-runtime")]
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(private.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=10)).not_valid_after(now + timedelta(days=validity_days))
            .add_extension(x509.SubjectAlternativeName(names), critical=False)
            .sign(private, hashes.SHA256()))
    pem = serialization.Encoding.PEM
    key = private.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    return dict(certificate_base64=b64encode(cert.public_bytes(pem)).decode("ascii"),
                private_key_base64=b64encode(key).decode("ascii"))


def free_port(host):
    with socket.socket() as probe:
        probe.bind((host, 0))
        return probe.getsockname()[1]


@contextmanager
def _ending():
    """An unreachable peer makes Zenoh's own close time out. The link is over either way: the caller sees why
    it ended, not how the close went, and a resident owner stays up for its next peer."""
    try:
        yield
    except _lib().ZError as exc:
        logging.getLogger(__name__).warning("Zenoh close: %s", exc)


def _open(host, port, local, trust, *, listen, image_pool_bytes):
    z = _lib()
    # An owner without a fixed address listens on all of them. Mutual TLS still admits its one pinned peer.
    address = IPv4Address("0.0.0.0" if host is None and listen else host)
    check(address.is_private and (listen or not address.is_unspecified) and not address.is_multicast and type(port) is int
          and 1024 <= port <= 65535, "invalid_endpoint")
    check(set(local) == {"certificate_base64", "private_key_base64"} and trust, "invalid_endpoint")
    endpoint = f"tls/{address}:{port}"
    prefix = "listen_" if listen else "connect_"
    tls = {"root_ca_certificate_base64": trust, "enable_mtls": True, "verify_name_on_connect": listen or _names(trust, address),
           **{prefix + k: v for k, v in local.items()}}
    config = {
        "mode": "peer",
        "scouting": {"multicast": {"enabled": False}, "gossip": {"enabled": False}, "delay": 0},
        "listen": {"endpoints": [endpoint] if listen else [], "timeout_ms": 3000, "exit_on_failure": True},
        "connect": {"endpoints": [] if listen else [endpoint], "timeout_ms": 4000, "exit_on_failure": True},
        "transport": {"link": {"tls": tls, "rx": {"max_message_size": MAX_BYTES}},
                      "unicast": {"max_sessions": 1}},
    }
    if image_pool_bytes is not None:
        check(address.is_loopback and type(image_pool_bytes) is int
              and 0 < image_pool_bytes <= MAX_IMAGE_POOL_BYTES, "invalid_image_pool")
        # Zenoh still negotiates SHM and handles an exhausted pool on this same link.
        config["transport"]["shared_memory"] = {
            "mode": "init", "transport_optimization": {"pool_size": image_pool_bytes},
        }
    try:
        return z.open(z.Config.from_json5(json.dumps(config)))
    except Exception:
        raise LinkError("zenoh_open") from None


class _Peer:
    """Bind the initial TLS link exactly once. Every subsequent event invalidates the session."""

    def __init__(self, session, host):
        self.info = session.info
        self.host = host
        self.lock = Lock()
        self.closed = Event()
        self.zid = None
        # History includes the initial PUT if the connection preceded subscription.
        self.events = self.info.declare_link_events_listener(history=True)

    def _bind(self):
        until = monotonic() + 1
        event = self.events.try_recv()
        while event is None and monotonic() < until:
            sleep(.002)
            event = self.events.try_recv()
        check(event is not None and event.kind == _lib().SampleKind.PUT)
        # On Windows links() enumerates interfaces. Use it at admission, never for a frame.
        links = self.info.links()
        check(len(links) == 1 and (
            self.host is None or str(links[0].dst).startswith(f"tls/{self.host}:")))
        first, actual = event.link, links[0]
        check(all(str(getattr(first, key)) == str(getattr(actual, key)) for key in ("src", "dst", "zid")))
        self.zid = str(actual.zid)

    def verify(self, *, idle=False):
        with self.lock:
            check(not self.closed.is_set())
            try:
                if self.zid is None:
                    if idle and not self.info.peers_zid():
                        return
                    self._bind()
                check(self.events.try_recv() is None)
                check([str(zid) for zid in self.info.peers_zid()] == [self.zid])
                check(self.events.try_recv() is None)
            except Exception:
                self.closed.set()
                raise LinkError("disconnected") from None

    def close(self):
        with self.lock:
            self.closed.set()
            # A closed session stays in memory with the frame pools of its peer while any object made
            # from it lives. The owner of a closed link may keep that link for long.
            events, self.events, self.info = self.events, None, None
            if events is not None:
                events.undeclare()


def _key(ticket):
    check(isinstance(ticket, str) and re.fullmatch("[0-9a-f]{32}", ticket), "invalid_endpoint")
    return "screph/runtime/v1/" + ticket


def _fields(message):
    if isinstance(message, Parts):
        payload = message.payload
        if isinstance(payload, memoryview):
            # Only forward a complete immutable allocation. Never expose a crop's surroundings.
            check(payload.readonly and payload.c_contiguous and payload.format == "B"
                  and payload.ndim == 1 and isinstance(payload.obj, (bytes, _lib().ZBytes))
                  and len(payload) == len(payload.obj), "invalid_buffer")
            payload = payload.obj
            check(pixel_owner_valid(payload), "invalid_buffer")
        return dict(payload=payload, attachment=message.attachment)
    return dict(payload=bytes(message))


def _received(packet, limit):
    body, head = packet.payload, packet.attachment
    check(body is not None and len(body) + (len(head) if head is not None else 0) <= limit, "message_size")
    if head is None:
        return body.to_bytes()
    check(len(head) <= 8_000_004, "message_size")
    check(_valid_bytes(body), "invalid_buffer")
    # The exporter pins the ZBytes (or one coalesced network buffer) beyond reply.drop().
    return Parts(head.to_bytes(), memoryview(body))


# Each owner lane admits one session (max_sessions=1). While this process still holds a
# live channel to a lane, a second open can only time out as zenoh_open. Name the cause.
_LANES = {}
_LANES_LOCK = Lock()


def _claim_lane(lane, requester):
    until = monotonic() + 1
    while True:
        with _LANES_LOCK:
            holder = _LANES.get(lane)
            if holder is None or holder.closed:
                _LANES[lane] = requester
                return
        # A link the owner just dropped closes itself within one monitor period.
        check(monotonic() < until, "lane_in_use")
        sleep(.02)


class Requester:
    """One unambiguous answer or a terminal failure. No reconnect, replay or consolidation."""

    def __init__(self, host, port, ticket, local, trust, *, image_pool_bytes=None):
        self.key = _key(ticket)
        self._closing = Lock()
        self.closed = False
        self.peer = None
        self._lane = (host, port)
        _claim_lane(self._lane, self)
        try:
            self.session = _open(host, port, local, trust, listen=False, image_pool_bytes=image_pool_bytes)
        except BaseException:
            self._release_lane()
            raise
        try:
            self.peer = _Peer(self.session, host)
            self.peer.verify()
            with self.session.declare_querier(self.key) as probe:
                until = monotonic() + 4
                while not probe.matching_status.matching:
                    check(monotonic() < until, "unassigned")
                    self.peer.verify()
                    sleep(.005)
            Thread(target=self._monitor, daemon=True, name="runtime-link").start()
        except BaseException:
            self.close()
            raise

    def _monitor(self):
        while not self.peer.closed.wait(.1):
            try:
                self.peer.verify()
            except LinkError:
                self.close()
                return

    def exchange(self, request, timeout, stop, *, limit):
        check(not self.closed and len(request) <= MAX_BYTES and 0 < limit <= MAX_BYTES)
        z = _lib()
        done = Event()
        replies = []

        # Run only these two bounded operations on Zenoh's callback thread.
        # The default indirect handler starts a new Python thread per get().
        def accept(reply):
            if len(replies) < 2:
                replies.append(reply)

        try:
            self.peer.verify()
            check(stop is None or not stop.is_set(), "cancelled")
            # Match the host read budget. On Windows with Python 3.12, monotonic() can lag by a timer tick.
            until = perf_counter() + timeout
            self.session.get(self.key, **_fields(request), timeout=timeout, express=True,
                             target=z.QueryTarget.ALL, consolidation=z.ConsolidationMode.NONE,
                             congestion_control=z.CongestionControl.BLOCK, allowed_destination=z.Locality.REMOTE,
                             handler=z.handlers.Callback(accept, done.set, indirect=False))
            while not done.wait(.025):
                check(stop is None or not stop.is_set(), "cancelled")
                check(perf_counter() < until, "deadline")
                self.peer.verify()
            check(stop is None or not stop.is_set(), "cancelled")
            self.peer.verify()
            check(perf_counter() <= until, "deadline")
            check(len(replies) == 1 and replies[0].ok is not None)
            sample = replies[0].ok
            check(str(sample.key_expr) == self.key, "invalid_response")
            return _received(sample, limit)
        except LinkError:
            self.close()
            raise
        except Exception:
            self.close()
            raise LinkError("disconnected") from None

    def _release_lane(self):
        self.closed = True
        with _LANES_LOCK:
            if _LANES.get(self._lane) is self:
                del _LANES[self._lane]

    def close(self):
        with self._closing:
            if not self.closed:
                self._release_lane()
                session, self.session = self.session, None
                with _ending():
                    try:
                        if self.peer is not None:
                            self.peer.close()
                    finally:
                        session.close()


class Responder:
    """Exactly one authenticated peer, one operation in flight, one bounded queue."""

    def __init__(self, host, port, ticket, local, trust, *, client, limit, image_pool_bytes=None):
        self.key = _key(ticket)
        self.client, self.limit = client, limit
        self.incoming = Queue(maxsize=1)
        self.session = _open(host, port, local, trust, listen=True, image_pool_bytes=image_pool_bytes)
        try:
            self.peer = _Peer(self.session, self.client)
            self.reader = self.session.declare_queryable(self.key, self._enqueue)
        except BaseException:
            self.session.close()
            raise

    def _enqueue(self, query):
        try:
            self.incoming.put_nowait(query)
        except Full:
            query.reply_err(b"busy")
            query.drop()

    def serve(self, exchange, stopped, *, idle=120, resident=False, active_lease=None):
        # A resident owner waits for its first peer without recycling the listening port.
        # A first request always has a deadline. Only a bound owner can attest
        # to an active session when a data lane has seen no requests.
        deadline = None if resident else monotonic() + 60
        bound = False
        while not stopped.is_set():
            if deadline is not None and monotonic() >= deadline:
                if not bound or active_lease is None:
                    return
                try:
                    self.peer.verify()
                    if not active_lease():
                        return
                except LinkError:
                    return
                deadline = monotonic() + idle
                continue
            try:
                query = self.incoming.get(timeout=.1)
            except Empty:
                try:
                    self.peer.verify(idle=True)
                    if deadline is None and self.peer.zid is not None:
                        deadline = monotonic() + 60
                except LinkError:
                    return
                continue
            try:
                self.peer.verify()
                check(str(query.key_expr) == self.key and query.payload is not None
                      and len(query.payload) <= self.limit, "invalid_request")
                body = exchange(_received(query, self.limit))
                check(len(body) <= MAX_BYTES, "invalid_response")
                self.peer.verify()
                query.reply(self.key, **_fields(body), express=True)
                del body
                bound = True
                deadline = monotonic() + idle
            except Exception:
                with _ending():
                    query.reply_err(b"refused")
                return
            finally:
                query.drop()

    def close(self):
        session, self.session = self.session, None
        if session is None:
            return
        reader, self.reader = self.reader, None
        with _ending():
            try:
                reader.undeclare()
                self.peer.close()
            finally:
                session.close()
