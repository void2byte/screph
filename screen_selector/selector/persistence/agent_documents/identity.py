"""Agent documents: identity."""

from __future__ import annotations

import hashlib

from .io import _json_bytes


def _projection_identity(canonical_digest, profile_digest, sources, unavailable) -> str:
    inputs = {
        "generator": "agent-documents/3-typed-sources",
        "canonical": canonical_digest,
        "profile": profile_digest,
        "sources": sorted(
            (item.public_payload() for item in sources),
            key=lambda item: (item["sha256_bytes"], item["original_refs"]),
        ),
        "unavailable": sorted(unavailable),
    }
    return (
        "projection_"
        + hashlib.sha256(_json_bytes(inputs, pretty=False)).hexdigest()[:24]
    )
