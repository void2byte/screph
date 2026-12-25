"""Screph-side state of the LAN recognition server: fallback policy and the shared key.

The protocol itself (bounds, addresses, request signature) is the standalone
``screph_client.contracts``, shared with programs that run without Screph.
Nothing here performs I/O except the shared-key store accessor.
"""
from __future__ import annotations

from pathlib import Path

from screph_client.contracts import key_bytes, project_name

SECRET_NAMESPACE = "ocr_lan"
SECRET_NAME = "shared_key"
# What the text client of this computer does when its server does not answer (ADR-042).
FALLBACKS = ("local", "error")
MAX_PUBLISHED_PROJECTS = 8


def parse_projects(value) -> dict[str, Path]:
    """Markup projects this computer serves: ``name=path`` entries separated by ``;``.

    A client names a project; the path stays on this computer. Raises
    ``ValueError`` for a malformed entry, a relative path or a repeated name.
    """
    projects = {}
    for part in str(value or "").replace("\n", ";").split(";"):
        part = part.strip()
        if not part:
            continue
        name, separator, path = part.partition("=")
        name, path = name.strip(), path.strip().strip('"')
        if not separator or not path:
            raise ValueError("Each published project is written as name=path")
        name = project_name(name)
        location = Path(path)
        if not location.is_absolute():
            raise ValueError("A published project needs an absolute path")
        if name in projects:
            raise ValueError(f"Project name {name!r} is listed twice")
        projects[name] = location
    if len(projects) > MAX_PUBLISHED_PROJECTS:
        raise ValueError(f"At most {MAX_PUBLISHED_PROJECTS} published projects")
    return projects


def secrets_store():
    from utils.secure_storage import SecureStorage
    return SecureStorage(namespace=SECRET_NAMESPACE, persistence="persistent_only")


def read_shared_key() -> bytes:
    """The key of this computer's secure storage; never the plain settings file."""
    return key_bytes(secrets_store().get_secret(SECRET_NAME))
