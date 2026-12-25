"""Explicit TLS verification policy for authentication endpoints."""

from __future__ import annotations

from dataclasses import dataclass
import ipaddress
import os
from typing import Mapping
from urllib.parse import urlparse


INSECURE_LOOPBACK_FLAG = "SCREPH_AUTH_ALLOW_INSECURE_LOOPBACK"


@dataclass(frozen=True)
class AuthTlsPolicy:
    verify_ssl: bool
    insecure_loopback: bool = False


def resolve_auth_tls_policy(
    base_url: str,
    *,
    environ: Mapping[str, str] | None = None,
) -> AuthTlsPolicy:
    """Return fail-closed TLS settings for one auth endpoint.

    Verification can be disabled only by an explicit flag, in development mode,
    and only for an HTTPS URL whose host is a loopback address.
    """
    env = os.environ if environ is None else environ
    if not _is_truthy(env.get(INSECURE_LOOPBACK_FLAG, "")):
        return AuthTlsPolicy(verify_ssl=True)

    if str(env.get("SCREPH_MODE", "")).strip().lower() != "development":
        raise ValueError(
            f"{INSECURE_LOOPBACK_FLAG} is allowed only in development mode"
        )

    parsed = urlparse(str(base_url or "").strip())
    if parsed.scheme.lower() != "https" or not _is_loopback_host(parsed.hostname):
        raise ValueError(
            f"{INSECURE_LOOPBACK_FLAG} requires an HTTPS loopback auth URL"
        )

    return AuthTlsPolicy(verify_ssl=False, insecure_loopback=True)


def _is_loopback_host(hostname: str | None) -> bool:
    host = str(hostname or "").strip().lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _is_truthy(value: object) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}
