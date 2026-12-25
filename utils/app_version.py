"""
Helpers for application version metadata used by the app and release scripts.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from utils.app_paths import get_project_root
from utils.release_endpoints import DEFAULT_ML_RUNTIME_PACK_PUBLICATION_URL


logger = logging.getLogger(__name__)


DEFAULT_PRODUCT = "Screph"
DEFAULT_PUBLISHER = "Screph"
DEFAULT_VERSION = "0.0.0"
DEFAULT_CHANNEL = "stable"
DEFAULT_UPDATE_REPOSITORY_URL = ""
DEFAULT_ML_RUNTIME_PACK_EXPECTED_SIGNER_THUMBPRINT = ""
DEFAULT_ML_RUNTIME_PACK_REQUIRE_TRUSTED_CHAIN = True
INSTALLER_FILENAME_RE = re.compile(
    r"^ScrephInstaller_(?P<version>[0-9]+(?:\.[0-9]+)*)\.exe$",
    re.IGNORECASE,
)
RELEASE_VERSION_RE = re.compile(r"^[0-9]+(?:\.[0-9]+){2,3}$")


@dataclass(frozen=True)
class AppVersionInfo:
    product: str
    publisher: str
    version: str
    channel: str
    update_repository_url: str
    runtime_dependency_publication_url: str
    ml_runtime_pack_expected_signer_thumbprint: str
    ml_runtime_pack_require_trusted_chain: bool


def _unique_paths(paths: list[Path]) -> list[Path]:
    unique: list[Path] = []
    seen: set[str] = set()
    for path in paths:
        try:
            normalized = str(path.resolve())
        except Exception:
            normalized = str(path)
        if normalized in seen:
            continue
        seen.add(normalized)
        unique.append(path)
    return unique


def _version_file_candidates() -> list[Path]:
    candidates: list[Path] = []

    override = os.environ.get("SCREPH_VERSION_FILE", "").strip()
    if override:
        candidates.append(Path(override).expanduser())

    executable = getattr(sys, "executable", "")
    if executable:
        candidates.append(Path(executable).resolve().parent / "version.json")

    if sys.argv:
        candidates.append(Path(sys.argv[0]).resolve().parent / "version.json")

    candidates.append(get_project_root() / "version.json")
    return _unique_paths(candidates)


def resolve_version_file_path() -> Optional[Path]:
    for candidate in _version_file_candidates():
        if candidate.is_file():
            return candidate
    return None


def get_version_file_path() -> Path:
    resolved = resolve_version_file_path()
    if resolved is not None:
        return resolved

    candidates = _version_file_candidates()
    if candidates:
        return candidates[0]
    return get_project_root() / "version.json"


def _coalesce_str(*values: object, default: str) -> str:
    for value in values:
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return default


def _coalesce_bool(*values: object, default: bool) -> bool:
    for value in values:
        if value is None:
            continue
        if isinstance(value, bool):
            return value
        text = str(value).strip()
        if not text:
            continue
        lowered = text.lower()
        if lowered in {"1", "true", "yes", "on"}:
            return True
        if lowered in {"0", "false", "no", "off"}:
            return False
    return bool(default)


def _load_version_payload() -> dict:
    version_file = resolve_version_file_path()
    if version_file is None:
        logger.warning(
            "Version metadata file not found; falling back to environment/default values."
        )
        return {}

    try:
        with version_file.open("rb") as fh:
            raw = fh.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise ValueError("Version metadata exceeds 1 MiB")
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError("Version metadata must be a JSON object")
        return payload
    except (OSError, ValueError, UnicodeError) as exc:
        logger.warning(
            "Failed to load version metadata from %s: %s",
            version_file,
            exc,
        )
        return {}


def parse_version_parts(version: object) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", str(version or "")))


def validate_release_version(version: object) -> str:
    """Return a QtIFW-safe numeric release version or fail without sanitizing it."""
    candidate = str(version or "").strip()
    if not RELEASE_VERSION_RE.fullmatch(candidate):
        raise ValueError(
            "Invalid release version "
            f"{candidate!r}; expected three or four numeric segments (for example 0.3.15)."
        )
    return candidate


def normalize_update_version(version: object, significant_parts: int = 2) -> str:
    parts = parse_version_parts(version)
    if not parts:
        return DEFAULT_VERSION

    normalized_parts = list(parts[: max(1, significant_parts)])
    while len(normalized_parts) < significant_parts:
        normalized_parts.append(0)
    return ".".join(str(part) for part in normalized_parts)


def resolve_next_build_version(
    version: object,
    installer_dir: Path,
) -> str:
    """Increment the last version segment, avoiding existing installer versions."""
    requested_version = validate_release_version(version)
    requested_parts = parse_version_parts(requested_version)
    version_prefix = requested_parts[:-1]
    highest_last_part = requested_parts[-1]

    if installer_dir.exists():
        for candidate in installer_dir.glob(
            "ScrephInstaller_*/ScrephInstaller_*.exe"
        ):
            match = INSTALLER_FILENAME_RE.match(candidate.name)
            if not match:
                continue
            if candidate.parent.name != candidate.stem:
                continue
            candidate_parts = parse_version_parts(match.group("version"))
            if (
                len(candidate_parts) != len(requested_parts)
                or candidate_parts[:-1] != version_prefix
            ):
                continue
            highest_last_part = max(highest_last_part, candidate_parts[-1])

    return ".".join(
        str(part) for part in (*version_prefix, highest_last_part + 1)
    )


def latest_local_build_version(project_root: Path) -> str | None:
    """Find the highest version of a local installer or compiled main bundle."""
    versions: list[str] = []
    installer_dir = project_root / ".build" / "installer"
    if installer_dir.is_dir():
        for candidate in installer_dir.glob("ScrephInstaller_*/ScrephInstaller_*.exe"):
            match = INSTALLER_FILENAME_RE.fullmatch(candidate.name)
            if match is None or candidate.parent.name != candidate.stem:
                continue
            version = match.group("version")
            if RELEASE_VERSION_RE.fullmatch(version):
                versions.append(version)

    bundle_dir = project_root / "main.dist"
    if (bundle_dir / "screph.exe").is_file():
        try:
            payload = json.loads((bundle_dir / "version.json").read_text(encoding="utf-8"))
            version = validate_release_version(payload["version"])
        except (OSError, UnicodeError, ValueError, KeyError, TypeError):
            pass
        else:
            versions.append(version)

    return max(versions, key=parse_version_parts) if versions else None


def load_version_info() -> AppVersionInfo:
    payload = _load_version_payload()
    return AppVersionInfo(
        product=_coalesce_str(
            payload.get("product"),
            os.environ.get("SCREPH_PRODUCT"),
            default=DEFAULT_PRODUCT,
        ),
        publisher=_coalesce_str(
            payload.get("publisher"),
            os.environ.get("SCREPH_PUBLISHER"),
            default=DEFAULT_PUBLISHER,
        ),
        version=_coalesce_str(
            payload.get("version"),
            os.environ.get("SCREPH_VERSION"),
            default=DEFAULT_VERSION,
        ),
        channel=_coalesce_str(
            payload.get("channel"),
            os.environ.get("SCREPH_UPDATE_CHANNEL"),
            default=DEFAULT_CHANNEL,
        ),
        update_repository_url=_coalesce_str(
            payload.get("update_repository_url"),
            os.environ.get("SCREPH_UPDATE_REPOSITORY_URL"),
            default=DEFAULT_UPDATE_REPOSITORY_URL,
        ),
        runtime_dependency_publication_url=_coalesce_str(
            payload.get("runtime_dependency_publication_url"),
            os.environ.get("SCREPH_ML_RUNTIME_PACK_URL"),
            default=DEFAULT_ML_RUNTIME_PACK_PUBLICATION_URL,
        ),
        ml_runtime_pack_expected_signer_thumbprint=_coalesce_str(
            payload.get("ml_runtime_pack_expected_signer_thumbprint"),
            os.environ.get("SCREPH_ML_RUNTIME_PACK_EXPECTED_SIGNER_THUMBPRINT"),
            default=DEFAULT_ML_RUNTIME_PACK_EXPECTED_SIGNER_THUMBPRINT,
        ),
        ml_runtime_pack_require_trusted_chain=_coalesce_bool(
            payload.get("ml_runtime_pack_require_trusted_chain"),
            os.environ.get("SCREPH_ML_RUNTIME_PACK_REQUIRE_TRUSTED_CHAIN"),
            default=DEFAULT_ML_RUNTIME_PACK_REQUIRE_TRUSTED_CHAIN,
        ),
    )


def get_app_version() -> str:
    return load_version_info().version


def get_update_channel() -> str:
    return load_version_info().channel
