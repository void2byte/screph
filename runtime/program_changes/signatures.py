"""Signature of a program change: an SSH signature made by the developer's key.

The format is OpenSSH's own (PROTOCOL.sshsig, PROTOCOL.u2f), so the developer signs with the
stock ``ssh-keygen -Y sign``, which itself asks for the passphrase or for a touch of a hardware
key, and anybody can repeat the check with ``ssh-keygen -Y verify``. The trusted keys are part
of the program's source: nothing received from the server can add one.
"""

from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass
import hashlib
from pathlib import Path
import re
import struct

from .documents import (MAX_SIGNED_BYTES, SIGNED_SCHEMA, ChangeRefused, ProgramChange, canonical, digest, need,
                        read_change, read_json)

NAMESPACE = "program-change@screph.com"
TRUST_SCHEMA = "screph.change-trust.v1"
TRUST_FILE = Path(__file__).with_name("trust.json")
_KEY_ID = re.compile(r"[a-z0-9][a-z0-9.-]{0,63}", re.ASCII)
_BEGIN, _END = "-----BEGIN SSH SIGNATURE-----", "-----END SSH SIGNATURE-----"
_USER_PRESENT, _USER_VERIFIED = 1, 4
ED25519, SK_ED25519 = b"ssh-ed25519", b"sk-ssh-ed25519@openssh.com"
SK_ECDSA = b"sk-ecdsa-sha2-nistp256@openssh.com"


@dataclass(frozen=True, slots=True)
class Trust:
    """Public keys whose signature makes a change acceptable."""

    keys: dict[str, bytes]

    @property
    def configured(self) -> bool:
        return bool(self.keys)


class _Fields:
    """Length-prefixed fields of the SSH wire format."""

    def __init__(self, data: bytes) -> None:
        self._data, self._at = data, 0

    def take(self, count: int) -> bytes:
        need(0 <= count <= len(self._data) - self._at, "signature_malformed")
        self._at += count
        return self._data[self._at - count:self._at]

    def number(self) -> int:
        return struct.unpack(">I", self.take(4))[0]

    def string(self) -> bytes:
        return self.take(self.number())

    def end(self) -> None:
        need(self._at == len(self._data), "signature_malformed")


def _string(data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + data


def _decode(text: str, code: str) -> bytes:
    try:
        return base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        raise ChangeRefused(code) from None


def public_key_blob(line: str) -> bytes:
    """Read one ``.pub`` line and return its key bytes. Only strong key types are accepted."""
    parts = str(line).split()
    need(len(parts) >= 2, "trust_invalid")
    blob = _decode(parts[1], "trust_invalid")
    kind = _Fields(blob).string()
    need(kind.decode("ascii", "replace") == parts[0] and kind in (ED25519, SK_ED25519, SK_ECDSA), "trust_invalid")
    return blob


def read_trust(data: bytes) -> Trust:
    item = read_json(data, 64 * 1024)
    need(isinstance(item, dict) and set(item) == {"schema", "keys"} and item["schema"] == TRUST_SCHEMA
         and isinstance(item["keys"], list) and len(item["keys"]) <= 8, "trust_invalid")
    keys: dict[str, bytes] = {}
    for entry in item["keys"]:
        need(isinstance(entry, dict) and set(entry) == {"id", "public"} and isinstance(entry["id"], str)
             and _KEY_ID.fullmatch(entry["id"]) and entry["id"] not in keys, "trust_invalid")
        blob = public_key_blob(entry["public"])
        need(blob not in keys.values(), "trust_invalid")
        keys[entry["id"]] = blob
    return Trust(keys)


def program_trust() -> Trust:
    return read_trust(TRUST_FILE.read_bytes())


def _verify_key(blob: bytes, signature: bytes, signed: bytes) -> None:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

    key, value = _Fields(blob), _Fields(signature)
    kind = key.string()
    need(value.string() == kind, "signature_malformed")
    try:
        if kind == ED25519:
            Ed25519PublicKey.from_public_bytes(key.string()).verify(value.string(), signed)
        else:
            if kind == SK_ECDSA:
                need(key.string() == b"nistp256", "signature_malformed")
            public, application, body = key.string(), key.string(), value.string()
            flags = value.take(5)  # one byte of flags and the counter of the hardware key
            need(flags[0] & _USER_PRESENT and flags[0] & _USER_VERIFIED, "signature_without_person")
            message = hashlib.sha256(application).digest() + flags + hashlib.sha256(signed).digest()
            if kind == SK_ED25519:
                Ed25519PublicKey.from_public_bytes(public).verify(body, message)
            else:
                numbers = _Fields(body)
                first, second = (int.from_bytes(numbers.string(), "big") for _ in range(2))
                numbers.end()
                ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), public).verify(
                    encode_dss_signature(first, second), message, ec.ECDSA(hashes.SHA256()))
    except InvalidSignature:
        raise ChangeRefused("signature_invalid") from None
    except ChangeRefused:
        raise
    except ValueError:
        raise ChangeRefused("signature_malformed") from None
    key.end()
    value.end()


def verify_signature(armored: str, message: bytes, trusted: bytes, namespace: str = NAMESPACE) -> None:
    """Raise unless ``armored`` is a signature of ``message`` by the ``trusted`` key."""
    lines = str(armored).strip().splitlines()
    need(len(lines) >= 3 and lines[0] == _BEGIN and lines[-1] == _END, "signature_malformed")
    fields = _Fields(_decode("".join(lines[1:-1]), "signature_malformed"))
    need(fields.take(6) == b"SSHSIG" and fields.number() == 1, "signature_malformed")
    key, space, reserved, algorithm, signature = (fields.string() for _ in range(5))
    fields.end()
    need(key == trusted, "signature_unknown_key")
    need(space == namespace.encode() and algorithm in (b"sha256", b"sha512"), "signature_scope")
    signed = (b"SSHSIG" + _string(space) + _string(reserved) + _string(algorithm)
              + _string(hashlib.new(algorithm.decode(), message).digest()))
    _verify_key(trusted, signature, signed)


def signed_file(payload: bytes, signatures: list[tuple[str, str]]) -> bytes:
    data = canonical({
        "schema": SIGNED_SCHEMA, "payload": base64.b64encode(payload).decode("ascii"),
        "signatures": [{"key": key, "signature": text} for key, text in signatures]})
    need(len(data) <= MAX_SIGNED_BYTES, "document_too_large")
    return data


def open_change(data: bytes, trust: Trust) -> ProgramChange:
    """Verify first, then read exactly the verified bytes."""
    need(trust.configured, "trust_not_configured")
    item = read_json(data, MAX_SIGNED_BYTES)
    need(isinstance(item, dict) and set(item) == {"schema", "payload", "signatures"}
         and item["schema"] == SIGNED_SCHEMA and isinstance(item["payload"], str)
         and isinstance(item["signatures"], list) and 0 < len(item["signatures"]) <= 8, "signed_file_invalid")
    payload = _decode(item["payload"], "signed_file_invalid")
    refusal = ChangeRefused("signature_unknown_key")
    for entry in item["signatures"]:
        need(isinstance(entry, dict) and set(entry) == {"key", "signature"}
             and all(isinstance(value, str) for value in entry.values()), "signed_file_invalid")
        blob = trust.keys.get(entry["key"])
        if blob is None:
            continue
        try:
            verify_signature(entry["signature"], payload, blob)
        except ChangeRefused as error:
            refusal = error
        else:
            return read_change(payload)
    raise refusal
