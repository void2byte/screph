"""Release endpoint defaults shared by app, installer, and smoke tooling."""

from __future__ import annotations

from dataclasses import dataclass
import re

from screph_process import platform_support
from runtime.pack_catalog import managed_pack_target
from runtime.pack_metadata import target_path_segment
from runtime.pack_target import NativePackTarget

from utils.server_client import join_url_path


DEFAULT_RELEASE_BASE_URL = "https://screph.com"
DEFAULT_UPDATE_CHANNEL = "stable"
DEFAULT_RUNTIME_DEPENDENCY_COMPONENT_ID = "ml.runtime"
DEFAULT_RUNTIME_DEPENDENCY_CHANNEL_POINTER = "latest"
DEFAULT_ML_RUNTIME_PACK_FILENAME = "Screph-ML-Runtime-Pack-ml.runtime.zip"


@dataclass(frozen=True)
class ReleaseEndpointDefaults:
    base_url: str
    update_channel: str
    update_repository_url: str
    ml_runtime_pack_publication_url: str


def normalize_release_channel(channel: str | None) -> str:
    normalized = str(channel or "").strip().strip("/")
    return normalized or DEFAULT_UPDATE_CHANNEL


def update_repository_url(
    *,
    channel: str | None = DEFAULT_UPDATE_CHANNEL,
    base_url: str = DEFAULT_RELEASE_BASE_URL,
) -> str:
    return join_url_path(
        base_url,
        "updates",
        "windows",
        normalize_release_channel(channel),
    )


def runtime_dependency_publication_manifest_url(
    *,
    target: NativePackTarget,
    component_id: str = DEFAULT_RUNTIME_DEPENDENCY_COMPONENT_ID,
    channel_pointer: str = DEFAULT_RUNTIME_DEPENDENCY_CHANNEL_POINTER,
    base_url: str = DEFAULT_RELEASE_BASE_URL,
) -> str:
    _publication_segment(component_id)
    _publication_segment(channel_pointer)
    return join_url_path(
        base_url,
        "runtime-dependencies",
        component_id,
        target_path_segment(target),
        channel_pointer,
        "publication.json",
    )


def runtime_dependency_archive_url(
    *,
    target: NativePackTarget,
    component_id: str = DEFAULT_RUNTIME_DEPENDENCY_COMPONENT_ID,
    version: str,
    filename: str = DEFAULT_ML_RUNTIME_PACK_FILENAME,
    base_url: str = DEFAULT_RELEASE_BASE_URL,
) -> str:
    for value in (component_id, version, filename):
        _publication_segment(value)
    return join_url_path(
        base_url,
        "runtime-dependencies",
        component_id,
        target_path_segment(target),
        version,
        filename,
    )


def _publication_segment(value: str) -> None:
    if (type(value) is not str or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]*", value)
            or value.endswith(".")):
        raise ValueError("Runtime dependency publication path segment is invalid.")


def default_ml_runtime_pack_publication_url(*, platform_name: str | None = None) -> str:
    target = managed_pack_target(
        DEFAULT_RUNTIME_DEPENDENCY_COMPONENT_ID,
        platform_name=platform_name or platform_support.current_platform(),
    )
    if target is None:
        return ""
    return runtime_dependency_publication_manifest_url(target=target)


def default_release_endpoints(
    *,
    channel: str | None = DEFAULT_UPDATE_CHANNEL,
    base_url: str = DEFAULT_RELEASE_BASE_URL,
    platform_name: str | None = None,
) -> ReleaseEndpointDefaults:
    resolved_channel = normalize_release_channel(channel)
    target = managed_pack_target(
        DEFAULT_RUNTIME_DEPENDENCY_COMPONENT_ID,
        platform_name=platform_name or platform_support.current_platform(),
    )
    return ReleaseEndpointDefaults(
        base_url=str(base_url or "").strip() or DEFAULT_RELEASE_BASE_URL,
        update_channel=resolved_channel,
        update_repository_url=update_repository_url(
            channel=resolved_channel,
            base_url=base_url,
        ),
        ml_runtime_pack_publication_url=(
            runtime_dependency_publication_manifest_url(target=target, base_url=base_url)
            if target is not None else ""
        ),
    )


DEFAULT_ML_RUNTIME_PACK_PUBLICATION_URL = (
    default_ml_runtime_pack_publication_url()
)
