"""Pair one program host with one Windows window owner using a trusted, out-of-band public exchange."""

from __future__ import annotations

from base64 import b64decode
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from ipaddress import IPv4Address
import json
import os
from pathlib import Path

from runtime.transport import zenoh_link as link
from runtime.host_capture.protocol import number, token

from .protocol import Refused, digest, require

SCHEMA = "screph.window.pair.1"
KIT = "screph.window.windows.17"
LANES = ("commands", "control", "frames")
LIFETIME_DAYS = 365


def _seal(data, *, protect):
    if os.name != "nt":
        return data  # The host can run on a POSIX machine with private files.
    import win32crypt
    if protect:
        return win32crypt.CryptProtectData(data, "Screph assigned window pairing", None, None, None, 1)
    return win32crypt.CryptUnprotectData(data, None, None, None, 1)[1]


def _write(path, document, *, secret=False):
    data = json.dumps(document, allow_nan=False, sort_keys=True).encode("ascii")
    if secret:
        data = _seal(data, protect=True)
    with open(path, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)) as out:
        out.write(data)


def _read(path, *, secret=False):
    require(path.is_absolute() and path.resolve() == path and path.is_file()
            and path.stat().st_size <= 32768, "window.invalid_access")
    if secret and os.name != "nt":
        st = path.stat()
        require(st.st_uid == os.getuid() and st.st_mode & 0o077 == 0, "window.invalid_access")
    data = path.read_bytes()
    return json.loads(_seal(data, protect=False) if secret else data)


@dataclass(frozen=True, slots=True)
class Binding:
    node: str
    driver: str
    host: str | None  # A hint from installation time. The program can pass the current address.
    caller: str | None
    commands: int
    control: int
    frames: int

    def __post_init__(self):
        require(token(self.node) and self.driver in ("hardware", "warp"), "window.invalid_route")
        addresses = (self.host, self.caller)
        require(all(value is None or isinstance(value, str) for value in addresses), "window.invalid_endpoint")
        ips = [IPv4Address(value) for value in addresses if value is not None]
        require(all(ip.is_private and not (ip.is_multicast or ip.is_unspecified or ip.is_reserved
                                          or ip.is_link_local) for ip in ips)
                and (len(ips) < 2 or self.host == self.caller == link.LOOPBACK or (
                    self.host != self.caller and not any(ip.is_loopback for ip in ips))), "window.invalid_endpoint")
        ports = tuple(getattr(self, name) for name in LANES)
        require(all(number(port, 1024, 65535) for port in ports) and len(set(ports)) == len(ports),
                "window.invalid_endpoint")


def _certificate(value, host):
    from cryptography import x509
    require(isinstance(value, str) and 0 < len(value) <= 4096, "window.invalid_peer")
    raw = b64decode(value, validate=True)
    cert, = x509.load_pem_x509_certificates(raw)
    names = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    require((host is None or names.get_values_for_type(x509.IPAddress) == [IPv4Address(host)]) and cert.subject == cert.issuer,
            "window.invalid_peer")
    now = datetime.now(timezone.utc)
    require(cert.not_valid_before_utc <= now < cert.not_valid_after_utc, "window.expired_pair")
    return cert.not_valid_after_utc


@dataclass(frozen=True, slots=True, repr=False)
class WindowAccess:
    binding: Binding
    owner: bool
    identity: dict = field(repr=False)
    trust: str = field(repr=False)

    def __post_init__(self):
        b = self.binding
        require(type(self.owner) is bool and isinstance(self.identity, dict)
                and set(self.identity) == {"certificate_base64", "private_key_base64"}
                and self.identity["certificate_base64"] != self.trust, "window.invalid_access")
        _certificate(self.identity["certificate_base64"], b.host if self.owner else b.caller)
        _certificate(self.trust, b.caller if self.owner else b.host)

    @property
    def pairing(self):
        local = self.identity["certificate_base64"]
        return digest(dict(schema=SCHEMA, kit=KIT, binding=asdict(self.binding),
                           owner=local if self.owner else self.trust, caller=self.trust if self.owner else local))

    @property
    def loopback(self):
        return self.binding.host == link.LOOPBACK

    def lane(self, name, address=None):
        """The owner listens on every address of its machine. The caller names the current one."""
        require(name in LANES, "window.invalid_lane")
        host = self.binding.host if self.loopback or not self.owner else None
        if address is not None:
            require(not self.owner, "window.invalid_endpoint")
            ip = IPv4Address(address)
            require(ip.is_private and not (ip.is_multicast or ip.is_unspecified or ip.is_link_local),
                    "window.invalid_endpoint")
            host = address
        require(self.owner or host is not None, "window.address_required")
        ticket = digest(dict(lane=name, pairing=self.pairing))[:32]
        return host, getattr(self.binding, name), ticket, self.identity, self.trust

    @classmethod
    def load(cls, path, *, owner):
        try:
            row = _read(Path(path), secret=True)
            require(isinstance(row, dict) and row.pop("schema", None) == SCHEMA
                    and row.pop("kit", None) == KIT and row.get("owner") is owner, "window.invalid_access")
            return cls(binding=Binding(**row.pop("binding")), **row)
        except Refused:
            raise
        except Exception:
            raise Refused("window.invalid_access") from None


def prepare(directory: Path, binding: Binding, *, owner: bool):
    """Run separately on each endpoint. Only public.json crosses the installation channel."""
    require(directory.is_absolute() and directory.resolve() == directory and type(owner) is bool,
            "window.invalid_access")
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    identity = link.identity(binding.host if owner else binding.caller, validity_days=LIFETIME_DAYS)
    info = dict(schema=SCHEMA, kit=KIT, owner=owner, binding=asdict(binding))
    _write(directory / "pending.bin", dict(info, identity=identity), secret=True)
    _write(directory / "public.json", dict(info, certificate=identity["certificate_base64"]))


def pair(directory: Path, peer: Path):
    """Accept the exact other role selected during installation. Never accept keys on the data plane."""
    pending = directory / "pending.bin"
    local = _read(pending, secret=True)
    public = _read(peer)
    require(isinstance(local, dict) and isinstance(public, dict), "window.invalid_access")
    identity, trust = local.pop("identity"), public.pop("certificate")
    require(public.get("owner") is not local.get("owner") and type(public.get("owner")) is bool
            and public == dict(local, owner=not local["owner"]) and local["schema"] == SCHEMA
            and local["kit"] == KIT, "window.wrong_peer")
    access = WindowAccess(Binding(**local["binding"]), local["owner"], identity, trust)
    _write(directory / "access.bin", dict(local, identity=identity, trust=trust), secret=True)
    pending.unlink()
    return access
