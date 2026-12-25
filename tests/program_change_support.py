"""A throwaway developer key and signed changes for the tests of program changes."""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import struct

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from runtime.program_changes.documents import RequestDocument, change_payload, source_digest
from runtime.program_changes.signatures import NAMESPACE, Trust, signed_file
from runtime.program_changes.store import ChangeStore

PROGRAM = {"version": "0.3.51", "execution": "source", "revision": "a" * 40}


def _string(data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + data


def armored(key_blob: bytes, signature: bytes, namespace: str) -> str:
    body = (b"SSHSIG" + struct.pack(">I", 1) + _string(key_blob) + _string(namespace.encode()) + _string(b"")
            + _string(b"sha512") + _string(signature))
    text = base64.b64encode(body).decode()
    lines = [text[at:at + 70] for at in range(0, len(text), 70)]
    return "\n".join(["-----BEGIN SSH SIGNATURE-----", *lines, "-----END SSH SIGNATURE-----", ""])


def signed_part(message: bytes, namespace: str) -> bytes:
    return (b"SSHSIG" + _string(namespace.encode()) + _string(b"") + _string(b"sha512")
            + _string(hashlib.sha512(message).digest()))


@dataclass
class DeveloperKey:
    id: str = "test"
    private: Ed25519PrivateKey = field(default_factory=Ed25519PrivateKey.generate)

    @property
    def blob(self) -> bytes:
        raw = self.private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
        return _string(b"ssh-ed25519") + _string(raw)

    @property
    def public_line(self) -> str:
        return "ssh-ed25519 " + base64.b64encode(self.blob).decode() + " test"

    @property
    def trust(self) -> Trust:
        return Trust({self.id: self.blob})

    def trust_json(self) -> str:
        return json.dumps({"schema": "screph.change-trust.v1",
                           "keys": [{"id": self.id, "public": self.public_line}]})

    def signature(self, payload: bytes, namespace: str = NAMESPACE) -> str:
        value = self.private.sign(signed_part(payload, namespace))
        return armored(self.blob, _string(b"ssh-ed25519") + _string(value), namespace)

    def sign(self, payload: bytes) -> bytes:
        return signed_file(payload, [(self.id, self.signature(payload))])


def program_copy(folder: Path, files: dict[str, str]) -> Path:
    """A tiny program with the given files."""
    for name, text in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
    return folder


def requested(store: ChangeStore, *, number: int = 214, kind: str = "change", text: str = "Hide the button",
              origin: str = "https://127.0.0.1:8000") -> RequestDocument:
    document = store.create_request(kind=kind, text=text, program=PROGRAM, origin=origin)
    store.request_accepted(document.sha256, number)
    return document


def replacing(store: ChangeStore, files: dict[str, str]) -> list[tuple[str, str | None, bytes]]:
    """Module entries that replace the current files of the copy or add new ones."""
    result = []
    for name, text in files.items():
        path = store.root / name
        before = source_digest(path.read_bytes()) if path.exists() else None
        result.append((name, before, text.encode("utf-8")))
    return result


def payload(document: RequestDocument, *, change_id: str = "1" * 32, revision: int = 1, number: int = 214,
            title: str = "The button is hidden", summary: str = "Only the button changes.", **parts) -> bytes:
    return change_payload(change_id=change_id, revision=revision, request=document, request_number=number,
                          title=title, summary=summary, base=PROGRAM, **parts)
