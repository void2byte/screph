"""Executable contract for project-local actor identities."""

from __future__ import annotations

from typing import Any, Mapping

from schemas.contract_validation import contract_schema_errors

from .serialization import CanonicalJsonError, canonical_json_bytes

PROJECT_ACTOR_SCHEMA_RESOURCE = "screph-project-actor-1.0.0.schema.json"
PROJECT_ACTOR_SCHEMA_URI = (
    "https://screph.local/schemas/screph-project-actor-1.0.0.schema.json"
)


def project_actor_contract_errors(payload: Mapping[str, Any]) -> tuple[str, ...]:
    """Return deterministic actor errors without identity-provider fallback."""

    if not isinstance(payload, Mapping):
        return ("$: payload must be an object",)
    try:
        canonical_json_bytes(dict(payload))
    except (CanonicalJsonError, TypeError, ValueError) as exc:
        return (f"$: not Screph Canonical JSON V1: {exc}",)
    return contract_schema_errors(PROJECT_ACTOR_SCHEMA_RESOURCE, payload)


__all__ = [
    "PROJECT_ACTOR_SCHEMA_RESOURCE",
    "PROJECT_ACTOR_SCHEMA_URI",
    "project_actor_contract_errors",
]
