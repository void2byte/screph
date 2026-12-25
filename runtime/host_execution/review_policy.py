"""A separate owner assignment for reviewing a closed lease. No execution or observation rights."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from time import time

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from runtime.host_capture.protocol import number, token

from .protocol import Refused, digest, hex_string, require

VERSION = "screph.reconciliation.1"
POLICY = "review-policy.json"


def read_private(path):
    path = Path(path)
    try:
        require(path.is_file() and path.stat().st_size <= 4096, "review.assignment_required")
        data = json.loads(path.read_bytes())
        require(isinstance(data, dict), "review.invalid_assignment")
        return data
    except (OSError, ValueError):
        raise Refused("review.assignment_required") from None


@dataclass(frozen=True)
class ReviewPolicy:
    node: str
    resource: str
    operator: str
    permission: str
    expires_at: int
    public_key: str
    schema: str = VERSION

    def __post_init__(self):
        require(self.schema == VERSION and all(token(v) for v in (self.node, self.resource, self.operator))
                and self.permission in ("inspect", "reconcile") and number(self.expires_at, 1)
                and hex_string(self.public_key), "review.invalid_assignment")

    @classmethod
    def load(cls, path):
        data = read_private(path)
        require(data.get("schema") == VERSION, "review.invalid_assignment")
        try:
            return cls(**data)
        except TypeError:
            raise Refused("review.invalid_assignment") from None

    @property
    def identity(self):
        return digest(vars(self))

    def message(self, challenge, op, request):
        # The signature covers this one management connection and its full, bounded request.
        return digest(dict(policy=self.identity, challenge=challenge, op=op, request=request)).encode("ascii")

    def check(self, op):
        require(time() < self.expires_at, "review.authorization_expired")
        require(op in ("pending", "inspect") or op == "decide" and self.permission == "reconcile",
                "review.not_authorized")

    def verify(self, challenge, op, request, signature):
        self.check(op)
        require(hex_string(signature, 128), "review.not_authorized")
        key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(self.public_key))
        try:
            key.verify(bytes.fromhex(signature), self.message(challenge, op, request))
        except (InvalidSignature, ValueError):
            raise Refused("review.not_authorized") from None
