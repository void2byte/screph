"""Version owner and pure migrations for Selector Canvas local state."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from screen_selector.selector.domain.canvas_workspace_layout import (
    CanvasWorkspaceLayoutPolicy,
)


CANVAS_WORKSPACE_SCHEMA_VERSION = 8
CANVAS_WORKSPACE_MIN_SCHEMA_VERSION = 1


@dataclass(frozen=True, slots=True)
class CanvasWorkspaceStateIssue:
    code: str
    message: str
    source_version: int = 0
    target_version: int = CANVAS_WORKSPACE_SCHEMA_VERSION


@dataclass(frozen=True, slots=True)
class CanvasWorkspaceMigrationResult:
    payload: dict[str, Any]
    issues: tuple[CanvasWorkspaceStateIssue, ...] = ()


class CanvasWorkspaceStateSchemaError(ValueError):
    def __init__(self, code: str, message: str, *, version: int = 0) -> None:
        super().__init__(message)
        self.code = str(code or "canvas_state_invalid")
        self.version = int(version)


def migrate_canvas_workspace_payload(
    payload: Mapping[str, Any],
) -> CanvasWorkspaceMigrationResult:
    """Parse, migrate and validate a pixel-free local-state payload."""

    if not isinstance(payload, Mapping):
        raise CanvasWorkspaceStateSchemaError(
            "canvas_state_not_object",
            "Canvas workspace local state must be an object.",
        )
    migrated = deepcopy(dict(payload))
    try:
        source_version = int(
            migrated.get("schema_version", CANVAS_WORKSPACE_MIN_SCHEMA_VERSION)
        )
    except (TypeError, ValueError) as exc:
        raise CanvasWorkspaceStateSchemaError(
            "canvas_state_schema_version_invalid",
            "Canvas workspace schema version must be an integer.",
        ) from exc
    if source_version < CANVAS_WORKSPACE_MIN_SCHEMA_VERSION:
        raise CanvasWorkspaceStateSchemaError(
            "canvas_state_schema_version_too_old",
            f"Canvas workspace schema version {source_version} is unsupported.",
            version=source_version,
        )
    if source_version > CANVAS_WORKSPACE_SCHEMA_VERSION:
        raise CanvasWorkspaceStateSchemaError(
            "canvas_state_schema_version_future",
            (
                f"Canvas workspace schema version {source_version} is newer "
                f"than supported version {CANVAS_WORKSPACE_SCHEMA_VERSION}."
            ),
            version=source_version,
        )

    issues: list[CanvasWorkspaceStateIssue] = []
    version = source_version
    while version < CANVAS_WORKSPACE_SCHEMA_VERSION:
        migration = _MIGRATIONS.get(version)
        if migration is None:
            raise CanvasWorkspaceStateSchemaError(
                "canvas_state_migration_missing",
                f"Canvas workspace migration v{version}->v{version + 1} is missing.",
                version=version,
            )
        migrated = migration(migrated)
        issues.append(
            CanvasWorkspaceStateIssue(
                code=f"canvas_state_migrated_v{version}_to_v{version + 1}",
                message=(
                    f"Canvas workspace local state migrated from v{version} "
                    f"to v{version + 1}."
                ),
                source_version=version,
                target_version=version + 1,
            )
        )
        version += 1

    normalized = _normalize_current_payload(migrated)
    normalized["schema_version"] = CANVAS_WORKSPACE_SCHEMA_VERSION
    _validate_current_payload(normalized)
    return CanvasWorkspaceMigrationResult(normalized, tuple(issues))


def _copy_with(payload: Mapping[str, Any], **defaults: Any) -> dict[str, Any]:
    result = deepcopy(dict(payload))
    for key, value in defaults.items():
        result.setdefault(key, deepcopy(value))
    return result


def _migrate_v1_to_v2(payload: Mapping[str, Any]) -> dict[str, Any]:
    result = _copy_with(
        payload,
        presentation_descriptors=[],
        assignments={},
    )
    result["schema_version"] = 2
    return result


def _migrate_v2_to_v3(payload: Mapping[str, Any]) -> dict[str, Any]:
    result = _copy_with(payload, display_modes={})
    result["schema_version"] = 3
    return result


def _migrate_v3_to_v4(payload: Mapping[str, Any]) -> dict[str, Any]:
    result = _copy_with(payload, crop_source_mode="active_pane")
    result["schema_version"] = 4
    return result


def _migrate_v4_to_v5(payload: Mapping[str, Any]) -> dict[str, Any]:
    result = _copy_with(
        payload,
        evidence_tab="summary",
        navigator_enabled=True,
        navigator_width=180,
        navigator_height=120,
    )
    result["schema_version"] = 5
    return result


def _migrate_v5_to_v6(payload: Mapping[str, Any]) -> dict[str, Any]:
    result = _copy_with(
        payload,
        canonical_source_ref="",
        crop_source_modes={},
    )
    result["schema_version"] = 6
    return result


def _migrate_v6_to_v7(payload: Mapping[str, Any]) -> dict[str, Any]:
    result = _copy_with(payload, splitter_sizes_by_path={})
    result["schema_version"] = 7
    return result


def _migrate_v7_to_v8(payload: Mapping[str, Any]) -> dict[str, Any]:
    result = _copy_with(payload)
    result["pane_order"] = list(_legacy_pane_order(result))
    result["schema_version"] = 8
    return result


_MIGRATIONS: dict[int, Callable[[Mapping[str, Any]], dict[str, Any]]] = {
    1: _migrate_v1_to_v2,
    2: _migrate_v2_to_v3,
    3: _migrate_v3_to_v4,
    4: _migrate_v4_to_v5,
    5: _migrate_v5_to_v6,
    6: _migrate_v6_to_v7,
    7: _migrate_v7_to_v8,
}


def _normalize_current_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    result = _copy_with(
        payload,
        canonical_source_ref="",
        layout="single",
        splitter_sizes=[],
        splitter_sizes_by_path={},
        linked={},
        active_pane_id="primary",
        pane_order=[],
        labels={},
        presentation_descriptors=[],
        assignments={},
        display_modes={},
        crop_source_mode="active_pane",
        crop_source_modes={},
        evidence_tab="summary",
        navigator_enabled=True,
        navigator_width=180,
        navigator_height=120,
    )
    result["linked"] = dict(result.get("linked") or {})
    result["linked"]["primary"] = True
    if not result.get("pane_order"):
        result["pane_order"] = list(_legacy_pane_order(result))
    if str(result.get("active_pane_id") or "") not in result["pane_order"]:
        result["active_pane_id"] = "primary"
    return result


def _validate_current_payload(payload: Mapping[str, Any]) -> None:
    layout = str(payload.get("layout") or "")
    capacity = CanvasWorkspaceLayoutPolicy.capacity(layout)
    if capacity is None:
        raise CanvasWorkspaceStateSchemaError(
            "canvas_state_layout_invalid",
            f"Unsupported Canvas workspace layout {layout!r}.",
            version=CANVAS_WORKSPACE_SCHEMA_VERSION,
        )
    try:
        pane_order = CanvasWorkspaceLayoutPolicy.validate_pane_order(
            payload.get("pane_order")
        )
    except ValueError as exc:
        raise CanvasWorkspaceStateSchemaError(
            "canvas_state_pane_order_invalid",
            str(exc),
            version=CANVAS_WORKSPACE_SCHEMA_VERSION,
        ) from exc
    if len(pane_order) != capacity:
        raise CanvasWorkspaceStateSchemaError(
            "canvas_state_pane_order_layout_mismatch",
            (
                f"Canvas layout {layout!r} requires {capacity} panes, "
                f"but pane_order contains {len(pane_order)}."
            ),
            version=CANVAS_WORKSPACE_SCHEMA_VERSION,
        )
    _require_int_sequence(payload, "splitter_sizes")
    splitter_paths = _require_mapping(payload, "splitter_sizes_by_path")
    for path, sizes in splitter_paths.items():
        if not str(path):
            raise CanvasWorkspaceStateSchemaError(
                "canvas_state_splitter_path_invalid",
                "Canvas splitter path must not be empty.",
                version=CANVAS_WORKSPACE_SCHEMA_VERSION,
            )
        _validate_int_sequence(sizes, "splitter_sizes_by_path")
    for key in (
        "linked",
        "labels",
        "assignments",
        "display_modes",
        "crop_source_modes",
    ):
        _require_mapping(payload, key)
    descriptors = payload.get("presentation_descriptors")
    if not isinstance(descriptors, (list, tuple)) or any(
        not isinstance(item, Mapping) for item in descriptors
    ):
        raise CanvasWorkspaceStateSchemaError(
            "canvas_state_descriptors_invalid",
            "Canvas presentation descriptors must be a list of objects.",
            version=CANVAS_WORKSPACE_SCHEMA_VERSION,
        )
    if str(payload.get("crop_source_mode") or "") not in {
        "active_pane",
        "canonical_source",
    }:
        raise CanvasWorkspaceStateSchemaError(
            "canvas_state_crop_source_invalid",
            "Canvas crop source mode is invalid.",
            version=CANVAS_WORKSPACE_SCHEMA_VERSION,
        )
    for key in ("navigator_width", "navigator_height"):
        try:
            value = int(payload.get(key))
        except (TypeError, ValueError) as exc:
            raise CanvasWorkspaceStateSchemaError(
                f"canvas_state_{key}_invalid",
                f"Canvas {key} must be an integer.",
                version=CANVAS_WORKSPACE_SCHEMA_VERSION,
            ) from exc
        if value <= 0:
            raise CanvasWorkspaceStateSchemaError(
                f"canvas_state_{key}_invalid",
                f"Canvas {key} must be positive.",
                version=CANVAS_WORKSPACE_SCHEMA_VERSION,
            )


def _require_mapping(payload: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    value = payload.get(key)
    if not isinstance(value, Mapping):
        raise CanvasWorkspaceStateSchemaError(
            f"canvas_state_{key}_invalid",
            f"Canvas {key} must be an object.",
            version=CANVAS_WORKSPACE_SCHEMA_VERSION,
        )
    return value


def _require_int_sequence(payload: Mapping[str, Any], key: str) -> None:
    _validate_int_sequence(payload.get(key), key)


def _validate_int_sequence(value: Any, key: str) -> None:
    if not isinstance(value, (list, tuple)):
        raise CanvasWorkspaceStateSchemaError(
            f"canvas_state_{key}_invalid",
            f"Canvas {key} must be an integer list.",
            version=CANVAS_WORKSPACE_SCHEMA_VERSION,
        )
    try:
        values = tuple(int(item) for item in value)
    except (TypeError, ValueError) as exc:
        raise CanvasWorkspaceStateSchemaError(
            f"canvas_state_{key}_invalid",
            f"Canvas {key} must be an integer list.",
            version=CANVAS_WORKSPACE_SCHEMA_VERSION,
        ) from exc
    if any(item < 0 for item in values):
        raise CanvasWorkspaceStateSchemaError(
            f"canvas_state_{key}_invalid",
            f"Canvas {key} must contain non-negative values.",
            version=CANVAS_WORKSPACE_SCHEMA_VERSION,
        )


def _legacy_pane_order(payload: Mapping[str, Any]) -> tuple[str, ...]:
    layout = str(payload.get("layout") or CanvasWorkspaceLayoutPolicy.SINGLE)
    capacity = CanvasWorkspaceLayoutPolicy.capacity(layout) or 1
    allowed = tuple(
        pane_id for pane_id, _label in CanvasWorkspaceLayoutPolicy.PANE_SPECS
    )
    observed: set[str] = set()
    for key in (
        "linked",
        "labels",
        "assignments",
        "display_modes",
        "crop_source_modes",
    ):
        value = payload.get(key)
        if isinstance(value, Mapping):
            observed.update(str(pane_id) for pane_id in value)
    observed.add(str(payload.get("active_pane_id") or "primary"))
    ordered = [CanvasWorkspaceLayoutPolicy.PRIMARY_PANE_ID]
    ordered.extend(
        pane_id
        for pane_id in allowed[1:]
        if pane_id in observed and pane_id not in ordered
    )
    ordered.extend(
        pane_id for pane_id in allowed[1:] if pane_id not in ordered
    )
    return tuple(ordered[:capacity])
