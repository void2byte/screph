"""Contracts of the LAN recognition server: bounds, addresses, request signature.

One Screph PC serves recognition to listed PCs of the same local network:
text (ADR-042) and saved markup bindings, explicit CV methods and template
matching (ADR-044). Nothing here performs I/O.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import re

# Text recognition of prepared pixels: routes ``/status`` and ``/recognize``.
OCR_SCHEMA = "screph.ocr-lan.v1"
# Markup, explicit CV and text recipes: ``/project``, ``/evaluate``, ``/explicit``,
# ``/match`` and ``/text``.
RECOGNITION_SCHEMA = "screph.recognition-lan.v3"
FRAME_MODES = ("fast", "verified")
DEFAULT_FRAME_MODE = "fast"
DEFAULT_PORT = 47631
MIN_PORT, MAX_PORT = 1024, 65535
# One request body: pixels of every array it carries plus its JSON head.
MAX_PIXELS = 64_000_000
# Spatial pixels in one saved-binding frame, independent of channel count.
MAX_FRAME_PIXELS = 16_777_216
MAX_REPLY = 16_000_000
# The two PCs keep their own clocks; the stamp only bounds replay of a capture.
MAX_CLOCK_SKEW_S = 300.0
MIN_KEY_CHARS = 32
MAX_ALLOWED_CLIENTS = 16
# 172.16.0.0/12 is the widest: the private range Hyper-V's Default Switch picks its subnets from.
MIN_CLIENT_NETWORK_PREFIX = 12
MAX_JOBS = 64
MIN_TIMEOUT_S, MAX_TIMEOUT_S = 1.0, 300.0
# Preparing a project validates its whole document once; it has its own bound.
MAX_PREPARE_TIMEOUT_S = 900.0
MAX_PREPARED_SUBJECTS = 256


def valid_sha256(value) -> bool:
    return type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def valid_frame_id(value) -> bool:
    """An opaque service generation and a positive, service-assigned ordinal."""
    return type(value) is str and re.fullmatch(r"[0-9a-f]{32}\.[1-9][0-9]{0,19}", value) is not None


def observation_frame_id(frame_id: str, crop) -> str:
    """A cropped observation names both the server allocation and the exact view."""
    return frame_id if crop is None else frame_id + "/" + ",".join(map(str, crop))


def valid_frame_shape(shape) -> bool:
    """Gray or BGR geometry shared by local CV, pixel uploads and frame references."""
    return (type(shape) in (list, tuple) and len(shape) in (2, 3)
            and all(type(n) is int and n > 0 for n in shape)
            and (len(shape) == 2 or shape[2] == 3)
            and shape[0] * shape[1] <= MAX_FRAME_PIXELS)


class RecognitionError(RuntimeError):
    """The recognition server could not produce a usable answer.

    ``status`` is the HTTP status of a refusal (None for transport failures)
    and ``payload`` the JSON object the server sent with it.
    """

    def __init__(self, message, *, status=None, payload=None):
        super().__init__(message)
        self.status = status
        self.payload = payload if type(payload) is dict else {}

    @property
    def code(self) -> str:
        return str(self.payload.get("error") or "")


class RecognitionUnavailable(RecognitionError):
    """The server did not answer; the request may be repeated after a pause."""


class ProjectChanged(RecognitionError):
    """The server does not hold the project revision the request names."""


class RecognitionConfigurationError(ValueError):
    """Stored addresses, port or shared key cannot form a connection."""


def sign(key: bytes, path: str, stamp: str, shape: str,
         body: bytes | memoryview | tuple[bytes, bytes | memoryview]) -> str:
    """HMAC-SHA256 over the route, client time, pixel shape and body digest.

    The shared key never travels. Pixels and reports are not encrypted: the
    transport is meant for one trusted local network only.
    """
    if isinstance(body, tuple):
        header, payload = body
        digest = hashlib.sha256(header)
        digest.update(payload)
    else:
        digest = hashlib.sha256(body)
    return sign_digest(key, path, stamp, shape, digest.hexdigest())


def sign_digest(key: bytes, path: str, stamp: str, shape: str, local_digest: str) -> str:
    """Sign the locally computed body digest, never an assertion from the peer."""
    message = "\n".join((path, stamp, shape, local_digest)).encode()
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def lan_address(value) -> str:
    """One exact IPv4 address; wildcard and non-host addresses are refused."""
    try:
        address = ipaddress.IPv4Address(str(value).strip())
    except ValueError:
        raise RecognitionConfigurationError("An exact IPv4 address is required") from None
    if address.is_unspecified or address.is_multicast or address.is_reserved:
        raise RecognitionConfigurationError("An exact IPv4 host address is required")
    return str(address)


_HOST_LABEL = re.compile(r"(?!-)[a-z0-9-]{1,63}(?<!-)")


def server_host(value) -> str:
    """Where a client finds the server: an exact IPv4 address or a host name.

    A name is resolved when a connection opens and must give a private IPv4
    address: a virtual machine finds this computer by the name its virtual
    switch publishes (``<computer>.mshome.net``), whose address changes with
    the switch's subnet.
    """
    text = str(value).strip().lower().rstrip(".")
    try:
        ipaddress.IPv4Address(text)
    except ValueError:
        labels = text.split(".")
        if (len(text) <= 253 and all(_HOST_LABEL.fullmatch(label) for label in labels)
                and not labels[-1].isdigit()):
            return text
        raise RecognitionConfigurationError("The server is an exact IPv4 address or a host name") from None
    return lan_address(text)


def _client_entry(text: str) -> str:
    if "/" not in text:
        return lan_address(text)
    # A private network admits clients whose address the host does not fix: virtual machines
    # behind the host's virtual switch get a new address when the switch picks a new subnet.
    try:
        network = ipaddress.IPv4Network(text, strict=True)
    except ValueError:
        raise RecognitionConfigurationError("A client network is written as an exact IPv4 network, "
                                            "for example 172.16.0.0/12") from None
    if not network.is_private or network.prefixlen < MIN_CLIENT_NETWORK_PREFIX:
        raise RecognitionConfigurationError(f"A client network must be private and no wider than "
                                            f"/{MIN_CLIENT_NETWORK_PREFIX}")
    return str(network)


def allowed_clients(value) -> tuple[str, ...]:
    """Comma-separated client addresses or private networks (``a.b.c.d/nn``); an empty list admits nobody."""
    parts = [part.strip() for part in str(value or "").split(",") if part.strip()]
    if len(parts) > MAX_ALLOWED_CLIENTS:
        raise RecognitionConfigurationError(f"At most {MAX_ALLOWED_CLIENTS} client addresses")
    return tuple(dict.fromkeys(_client_entry(part) for part in parts))


def client_admitted(address, clients) -> bool:
    """Whether ``address`` is one of ``clients`` (entries of ``allowed_clients``) or inside one of its networks."""
    try:
        host = ipaddress.IPv4Address(str(address))
    except ValueError:
        return False
    return any(host in ipaddress.IPv4Network(entry) for entry in clients)


def port(value) -> int:
    if type(value) is not int or not MIN_PORT <= value <= MAX_PORT:
        raise RecognitionConfigurationError(f"Port must be an integer within {MIN_PORT}..{MAX_PORT}")
    return value


_KEY_TEXT = re.compile(r"[A-Za-z0-9_-]+")


def key_bytes(value) -> bytes:
    text = (value or "").strip() if isinstance(value, str) else ""
    if not text:
        raise RecognitionConfigurationError("The shared key is not set on this computer")
    # The settings tab generates the key as URL-safe text: anything else (a command line that was
    # still in the clipboard, a quoted or split key) would sign every request wrongly.
    if len(text) < MIN_KEY_CHARS or not _KEY_TEXT.fullmatch(text):
        raise RecognitionConfigurationError(
            f"This text is not the shared key: a key is at least {MIN_KEY_CHARS} letters, digits, '-' and '_'")
    return text.encode("ascii")


def key_fingerprint(key: bytes) -> str:
    """First 8 hex digits of the key's SHA-256: two computers compare keys without showing one."""
    return hashlib.sha256(bytes(key)).hexdigest()[:8]


def project_name(value) -> str:
    """Name under which a server publishes one markup project to its clients."""
    text = value if isinstance(value, str) else ""
    if not 1 <= len(text) <= 64 or not all(ch.isascii() and (ch.isalnum() or ch in "._-") for ch in text):
        raise RecognitionConfigurationError("A project name is 1..64 characters of A-Z, a-z, 0-9, '.', '_' and '-'")
    return text
