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


logger = logging.getLogger(__name__)


DEFAULT_PRODUCT = "Screph"
DEFAULT_PUBLISHER = "Screph"
DEFAULT_VERSION = "0.0.0"
DEFAULT_CHANNEL = "stable"
DEFAULT_UPDATE_REPOSITORY_URL = ""
INSTALLER_FILENAME_RE = re.compile(
    r"^ScrephInstaller_(?P<version>[0-9]+(?:\.[0-9]+)*)\.exe$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class AppVersionInfo:
    product: str
    publisher: str
    version: str
    channel: str
    update_repository_url: str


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


def _load_version_payload() -> dict:
    version_file = resolve_version_file_path()
    if version_file is None:
        logger.warning(
            "Version metadata file not found; falling back to environment/default values."
        )
        return {}

    try:
        with version_file.open("r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning(
            "Failed to load version metadata from %s: %s",
            version_file,
            exc,
        )
        return {}


def parse_version_parts(version: object) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", str(version or "")))


def normalize_update_version(version: object, significant_parts: int = 2) -> str:
    parts = parse_version_parts(version)
    if not parts:
        return DEFAULT_VERSION

    normalized_parts = list(parts[: max(1, significant_parts)])
    while len(normalized_parts) < significant_parts:
        normalized_parts.append(0)
    return ".".join(str(part) for part in normalized_parts)


def resolve_next_installer_build_version(
    version: object,
    installer_dir: Path,
    *,
    initial_build_number: int = 0,
) -> str:
    requested_parts = parse_version_parts(version)
    if not requested_parts:
        requested_parts = parse_version_parts(DEFAULT_VERSION)

    major = requested_parts[0]
    minor = requested_parts[1] if len(requested_parts) > 1 else 0
    requested_build = requested_parts[2] if len(requested_parts) > 2 else initial_build_number
    highest_build: Optional[int] = None

    if installer_dir.exists():
        for candidate in installer_dir.iterdir():
            if not candidate.is_file():
                continue
            match = INSTALLER_FILENAME_RE.match(candidate.name)
            if not match:
                continue
            candidate_parts = parse_version_parts(match.group("version"))
            if not candidate_parts:
                continue

            candidate_major = candidate_parts[0]
            candidate_minor = candidate_parts[1] if len(candidate_parts) > 1 else 0
            if candidate_major != major or candidate_minor != minor:
                continue

            candidate_build = (
                candidate_parts[2] if len(candidate_parts) > 2 else initial_build_number
            )
            if highest_build is None or candidate_build > highest_build:
                highest_build = candidate_build

    build_number = requested_build if highest_build is None else max(requested_build, highest_build + 1)
    return f"{major}.{minor}.{build_number}"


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
    )


def get_app_version() -> str:
    return load_version_info().version


def get_update_channel() -> str:
    return load_version_info().channel
