"""Private loopback connection descriptors; stdlib only for standalone delivery."""

from __future__ import annotations

import base64
import ctypes
from dataclasses import dataclass, field
import ipaddress
import json
import os
from pathlib import Path
import stat
from urllib.parse import urlsplit

MAX_DESCRIPTOR_BYTES = 32_768


class ConnectionError(ValueError):
    """A descriptor is unavailable or fails the private loopback contract."""


@dataclass(frozen=True)
class ConnectionDescriptor:
    url: str
    bearer: str = field(repr=False)

    def __post_init__(self):
        validate_url(self.url)
        if (not isinstance(self.bearer, str) or not self.bearer
                or len(self.bearer) > 8192 or any(ord(c) < 33 or ord(c) > 126 for c in self.bearer)):
            raise ConnectionError("Invalid connection credential.")


def validate_url(url: str):
    if not isinstance(url, str) or len(url) > 4096 or any(ord(c) < 33 for c in url):
        raise ConnectionError("Invalid loopback endpoint.")
    try:
        parsed = urlsplit(url)
        if (parsed.scheme != "http" or parsed.username is not None or parsed.password is not None
                or parsed.query or parsed.fragment or not parsed.port):
            raise ValueError
        # Numeric addresses avoid DNS, DNS rebinding and ambiguous localhost resolution.
        address = ipaddress.ip_address(parsed.hostname or "")
        if not address.is_loopback or "%" in (parsed.hostname or ""):
            raise ValueError
    except ValueError:
        raise ConnectionError("Only a numeric HTTP loopback endpoint with an explicit port is supported.") from None
    return parsed


def descriptor_from_config(config) -> ConnectionDescriptor:
    try:
        if not isinstance(config, dict):
            # The server's Mapping contract includes immutable mappings.
            from collections.abc import Mapping
            if not isinstance(config, Mapping):
                raise TypeError
        headers = config["http_headers"]
        authorization = headers["Authorization"]
        if not isinstance(authorization, str) or not authorization.startswith("Bearer "):
            raise ValueError
        return ConnectionDescriptor(config["url"], authorization[7:])
    except (KeyError, TypeError, ValueError):
        raise ConnectionError("Invalid authenticated connection configuration.") from None


def _dpapi(data: bytes, *, decrypt: bool = False) -> bytes:
    """Use current-user Windows DPAPI; no machine-wide or plaintext fallback."""
    class Blob(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.POINTER(ctypes.c_ubyte))]

    buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    source = Blob(len(data), buffer)
    result = Blob()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    operation = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    operation.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                          ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(Blob)]
    operation.restype = ctypes.c_int
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    if not operation(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise ConnectionError("Windows credential protection failed.")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        kernel.LocalFree(result.data)


def _private_parent(path: Path, *, create: bool = False):
    if create:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.parent.lstat()
    if not stat.S_ISDIR(info.st_mode) or path.parent.is_symlink():
        raise ConnectionError("Connection directory must be private and regular.")
    if os.name != "nt" and (info.st_mode & 0o077 or info.st_uid != os.getuid()):
        raise ConnectionError("Connection directory must belong to this user with mode 0700.")


def write_connection(path, config) -> Path:
    """Publish once in a private directory. Existing descriptors are never replaced."""
    descriptor = config if isinstance(config, ConnectionDescriptor) else descriptor_from_config(config)
    path = Path(path).absolute()
    _private_parent(path, create=True)
    # Protect the endpoint together with its credential, so ciphertext cannot
    # be transplanted to a different loopback listener by editing cleartext URL.
    secret = json.dumps({"url": descriptor.url, "bearer": descriptor.bearer}).encode("utf-8")
    protection = "windows-dpapi" if os.name == "nt" else "posix-private-file"
    if os.name == "nt":
        secret = _dpapi(secret)
    payload = json.dumps({"version": 1, "protection": protection,
                          "payload": base64.b64encode(secret).decode("ascii")}).encode("utf-8")
    if len(payload) > MAX_DESCRIPTOR_BYTES:
        raise ConnectionError("Connection descriptor exceeds its storage limit.")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    descriptor_fd = os.open(path, flags, 0o600)
    try:
        with os.fdopen(descriptor_fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path


def read_connection(path) -> ConnectionDescriptor:
    path = Path(path).absolute()
    try:
        _private_parent(path)
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        fd = os.open(path, flags)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or path.is_symlink() or info.st_size > MAX_DESCRIPTOR_BYTES
                    or (os.name != "nt" and (info.st_mode & 0o077 or info.st_uid != os.getuid()))):
                raise ConnectionError("Connection file must be private and regular.")
            payload = json.loads(stream.read(MAX_DESCRIPTOR_BYTES + 1))
        if not isinstance(payload, dict) or type(payload.get("version")) is not int or payload["version"] != 1:
            raise ValueError
        protection = "windows-dpapi" if os.name == "nt" else "posix-private-file"
        if payload.get("protection") != protection:
            raise ValueError
        secret = base64.b64decode(payload["payload"], validate=True)
        if os.name == "nt":
            secret = _dpapi(secret, decrypt=True)
        protected = json.loads(secret)
        if not isinstance(protected, dict):
            raise ValueError
        return ConnectionDescriptor(protected["url"], protected["bearer"])
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        raise ConnectionError("Connection unavailable or invalid; reconnect from Screph.") from None


def remove_connection(path) -> None:
    """Remove only the descriptor. The service owner must also revoke the live lease."""
    Path(path).unlink(missing_ok=True)
