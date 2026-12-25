"""Runtime dependency generated state store."""

from __future__ import annotations

import json
import logging
import os
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from utils.app_paths import get_runtime_file


logger = logging.getLogger(__name__)


class RuntimeDependencyStateError(RuntimeError):
    pass


def default_state_path() -> Path:
    return get_runtime_file("runtime", "dependencies", "state.json")


@dataclass(frozen=True)
class RuntimeDependencyComponentState:
    id: str
    title: str
    group: str
    feature_gate: str
    selected_source: str
    effective_source: str
    status: str
    local_status: str
    global_status: str
    custom_status: str = "unknown"
    version: str = ""
    path: str = ""
    local_path: str = ""
    detected_global_path: str = ""
    custom_path: str = ""
    external_payload_path: str = ""
    external_payload_status: str = "not_required"
    external_payload_error: str = ""
    downloaded_external_payload_path: str = ""
    downloaded_external_payload_size_bytes: int = 0
    downloaded_external_payload_count: int = 0
    estimated_local_size_mb: int = 0
    estimated_saved_mb_if_global: int = 0
    enabled: bool = True
    last_error: str = ""
    installed_by_screph: bool = False
    package_overrides: dict[str, dict[str, Any]] = field(default_factory=dict)
    available_sources: tuple[str, ...] = ()
    platform: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "group": self.group,
            "feature_gate": self.feature_gate,
            "selected_source": self.selected_source,
            "effective_source": self.effective_source,
            "status": self.status,
            "local_status": self.local_status,
            "global_status": self.global_status,
            "custom_status": self.custom_status,
            "version": self.version,
            "path": self.path,
            "local_path": self.local_path,
            "detected_global_path": self.detected_global_path,
            "custom_path": self.custom_path,
            "external_payload_path": self.external_payload_path,
            "external_payload_status": self.external_payload_status,
            "external_payload_error": self.external_payload_error,
            "downloaded_external_payload_path": self.downloaded_external_payload_path,
            "downloaded_external_payload_size_bytes": (
                self.downloaded_external_payload_size_bytes
            ),
            "downloaded_external_payload_count": self.downloaded_external_payload_count,
            "estimated_local_size_mb": self.estimated_local_size_mb,
            "estimated_saved_mb_if_global": self.estimated_saved_mb_if_global,
            "enabled": self.enabled,
            "last_error": self.last_error,
            "installed_by_screph": self.installed_by_screph,
            "package_overrides": self.package_overrides,
            "available_sources": list(self.available_sources),
            "platform": self.platform,
        }

    @classmethod
    def from_dict(cls, component_id: str, payload: Mapping[str, Any]):
        raw_package_overrides = payload.get("package_overrides") or {}
        if not isinstance(raw_package_overrides, Mapping):
            raise RuntimeDependencyStateError(
                f"Runtime dependency state package_overrides must be an object: "
                f"{component_id}"
            )
        package_overrides: dict[str, dict[str, Any]] = {}
        for package_id, package_payload in raw_package_overrides.items():
            if not isinstance(package_payload, Mapping):
                raise RuntimeDependencyStateError(
                    "Runtime dependency state package override must be an object: "
                    f"{component_id}.{package_id}"
                )
            package_overrides[str(package_id)] = dict(package_payload)
        return cls(
            id=str(payload.get("id") or component_id),
            title=str(payload.get("title") or component_id),
            group=str(payload.get("group") or ""),
            feature_gate=str(payload.get("feature_gate") or ""),
            selected_source=str(payload.get("selected_source") or "local"),
            effective_source=str(payload.get("effective_source") or "local"),
            status=str(payload.get("status") or "unknown"),
            local_status=str(payload.get("local_status") or "unknown"),
            global_status=str(payload.get("global_status") or "unknown"),
            custom_status=str(payload.get("custom_status") or "unknown"),
            version=str(payload.get("version") or ""),
            path=str(payload.get("path") or ""),
            local_path=str(payload.get("local_path") or ""),
            detected_global_path=str(payload.get("detected_global_path") or ""),
            custom_path=str(payload.get("custom_path") or ""),
            external_payload_path=str(payload.get("external_payload_path") or ""),
            external_payload_status=str(
                payload.get("external_payload_status") or "not_required"
            ),
            external_payload_error=str(payload.get("external_payload_error") or ""),
            downloaded_external_payload_path=str(
                payload.get("downloaded_external_payload_path") or ""
            ),
            downloaded_external_payload_size_bytes=int(
                payload.get("downloaded_external_payload_size_bytes") or 0
            ),
            downloaded_external_payload_count=int(
                payload.get("downloaded_external_payload_count") or 0
            ),
            estimated_local_size_mb=int(payload.get("estimated_local_size_mb") or 0),
            estimated_saved_mb_if_global=int(
                payload.get("estimated_saved_mb_if_global") or 0
            ),
            enabled=bool(payload.get("enabled", True)),
            last_error=str(payload.get("last_error") or ""),
            installed_by_screph=bool(payload.get("installed_by_screph", False)),
            package_overrides=package_overrides,
            available_sources=tuple(str(item) for item in payload.get("available_sources", ())),
            platform=str(payload.get("platform") or ""),
        )


@dataclass(frozen=True)
class RuntimeDependencySnapshot:
    schema_version: int = 1
    last_probe_at: str = ""
    components: tuple[RuntimeDependencyComponentState, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "last_probe_at": self.last_probe_at,
            "components": {
                component.id: component.to_dict() for component in self.components
            },
        }

    @classmethod
    def empty(cls) -> "RuntimeDependencySnapshot":
        return cls(schema_version=1, last_probe_at="", components=())

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "RuntimeDependencySnapshot":
        raw_components = payload.get("components") or {}
        if not isinstance(raw_components, Mapping):
            raise RuntimeDependencyStateError("Runtime dependency state components must be an object")
        components = tuple(
            RuntimeDependencyComponentState.from_dict(str(component_id), component_payload)
            for component_id, component_payload in raw_components.items()
            if isinstance(component_payload, Mapping)
        )
        return cls(
            schema_version=int(payload.get("schema_version") or 1),
            last_probe_at=str(payload.get("last_probe_at") or ""),
            components=components,
        )


class RuntimeDependencyStateStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else default_state_path()

    def load(self) -> RuntimeDependencySnapshot:
        if not self.path.exists():
            return RuntimeDependencySnapshot.empty()
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise RuntimeDependencyStateError(
                f"Failed to load runtime dependency state {self.path}: {exc}"
            ) from exc
        if not isinstance(payload, Mapping):
            raise RuntimeDependencyStateError(
                f"Runtime dependency state root must be an object: {self.path}"
            )
        return RuntimeDependencySnapshot.from_dict(payload)

    def save(self, snapshot: RuntimeDependencySnapshot) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = None
        try:
            fd, temp_path = tempfile.mkstemp(
                prefix=f"{self.path.stem}_",
                suffix=self.path.suffix or ".json",
                dir=os.fspath(self.path.parent),
            )
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(snapshot.to_dict(), handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, self.path)
        finally:
            if temp_path and os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except Exception as exc:
                    logger.error(
                        "Failed to remove temporary runtime dependency state file %s: %s",
                        temp_path,
                        exc,
                    )


def utc_timestamp() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()
