from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from enum import Enum
from typing import Any, Optional

from ...utils import get_logger
from ..settings_access import (
    load_pipeline_setting_for_panel,
    save_pipeline_setting_for_panel,
)
from ..persistence import (
    DraftPersistenceOutcome,
    DraftPersistenceStatus,
)
from ..spec_migration import CVSpecMigrationReport
from .models import (
    GRAPH_JSON_ROLE,
    GraphSpec,
    deserialize_graph_spec_with_report,
    serialize_graph_spec,
)
from .relationship import (
    DraftRelationshipEvidence,
    DraftRelationshipState,
    deserialize_draft_relationship_evidence,
    relationship_evidence_matches_graph_spec,
    serialize_draft_relationship_evidence,
)

logger = get_logger(__name__)


METHOD_FLOW_GRAPH_KEY = "cv_panel.method_flow.last_graph_spec"
METHOD_FLOW_ACTIVE_TAB_KEY = "cv_panel.method_flow.active_tab"
METHOD_FLOW_DIRTY_KEY = "cv_panel.method_flow.has_local_edits"
METHOD_FLOW_DRAFT_ENVELOPE_KEY = "cv_panel.method_flow.authored_draft"
METHOD_FLOW_DRAFT_JSON_ROLE = "cv_method_flow_authored_draft"
METHOD_FLOW_DRAFT_SCHEMA_VERSION = "0.1.0"
METHOD_FLOW_WORKSPACE_WIDTH_KEY = "cv_panel.method_flow.workspace_width"
METHOD_FLOW_WORKSPACE_HEIGHT_KEY = "cv_panel.method_flow.workspace_height"
METHOD_FLOW_SNAP_TO_GRID_KEY = "cv_panel.method_flow.snap_to_grid"
METHOD_FLOW_GRID_SIZE_KEY = "cv_panel.method_flow.grid_size"
METHOD_FLOW_SHOW_MINIMAP_KEY = "cv_panel.method_flow.show_minimap"
METHOD_FLOW_MINIMAP_WIDTH_KEY = "cv_panel.method_flow.minimap_width"
METHOD_FLOW_MINIMAP_HEIGHT_KEY = "cv_panel.method_flow.minimap_height"
METHOD_FLOW_SHOW_EDGE_LABELS_KEY = "cv_panel.method_flow.show_edge_labels"
METHOD_FLOW_SHOW_RUNTIME_BADGES_KEY = "cv_panel.method_flow.show_runtime_badges"
METHOD_FLOW_SHOW_VALIDATION_BADGES_KEY = "cv_panel.method_flow.show_validation_badges"
METHOD_FLOW_AUTO_LAYOUT_H_SPACING_KEY = "cv_panel.method_flow.auto_layout_h_spacing"
METHOD_FLOW_AUTO_LAYOUT_V_SPACING_KEY = "cv_panel.method_flow.auto_layout_v_spacing"
METHOD_FLOW_PROTECT_REQUIRED_NODES_KEY = "cv_panel.method_flow.protect_required_nodes"
METHOD_FLOW_NODE_LAYOUT_DEFAULTS_KEY = "cv_panel.method_flow.node_layout_defaults"
METHOD_FLOW_RECENT_NODE_TYPES_KEY = "cv_panel.method_flow.recent_node_types"
METHOD_FLOW_FAVORITE_NODE_TYPES_KEY = "cv_panel.method_flow.favorite_node_types"
METHOD_FLOW_RECENT_SNIPPET_IDS_KEY = "cv_panel.method_flow.recent_snippet_ids"
METHOD_FLOW_EXTRACT_CONTOURS_IMAGE_WARNING_SUPPRESSED_KEY = (
    "cv_panel.method_flow.extract_contours_image_warning_suppressed"
)


def _load_setting(panel, key: str, default, *, expected_type=None):
    return load_pipeline_setting_for_panel(
        panel,
        key=key,
        default=default,
        expected_type=expected_type,
        context="MethodFlowPersistence",
    )


def _save_setting(panel, key: str, value) -> bool:
    return save_pipeline_setting_for_panel(
        panel,
        key=key,
        value=value,
        context="MethodFlowPersistence",
    )


class MethodFlowArtifactHealth(str, Enum):
    MISSING = "missing"
    CURRENT = "current"
    MIGRATED = "migrated"
    QUARANTINED = "quarantined"


@dataclass
class MethodFlowState:
    graph_spec: GraphSpec | None = None
    active_tab: str = "linear"
    graph_dirty: bool = False
    relationship_evidence: DraftRelationshipEvidence | None = None
    graph_migration_report: CVSpecMigrationReport | None = None
    graph_artifact_health: MethodFlowArtifactHealth = (
        MethodFlowArtifactHealth.MISSING
    )
    graph_artifact_reason: str = ""
    graph_raw_artifact: Any = None
    graph_decode_error: str = ""

    @property
    def graph_quarantined(self) -> bool:
        return self.graph_artifact_health is MethodFlowArtifactHealth.QUARANTINED

    @property
    def relationship_state(self) -> DraftRelationshipState:
        if self.relationship_evidence is not None:
            return self.relationship_evidence.state
        return (
            DraftRelationshipState.DIVERGED
            if self.graph_dirty
            else DraftRelationshipState.STALE
        )


@dataclass
class MethodFlowModuleSettings:
    workspace_width: int = 960
    workspace_height: int = 540
    snap_to_grid: bool = False
    grid_size: int = 20
    show_minimap: bool = True
    minimap_width: int = 220
    minimap_height: int = 150
    show_edge_labels: bool = True
    show_runtime_badges: bool = True
    show_validation_badges: bool = True
    auto_layout_horizontal_spacing: int = 280
    auto_layout_vertical_spacing: int = 180
    protect_required_nodes: bool = True


def _normalize_node_layout_defaults(value) -> dict[str, tuple[float, float]]:
    if not isinstance(value, dict):
        return {}
    normalized: dict[str, tuple[float, float]] = {}
    for node_type, raw_size in value.items():
        node_key = str(node_type or "").strip()
        if not node_key:
            continue
        if not isinstance(raw_size, (list, tuple)) or len(raw_size) < 2:
            continue
        try:
            width = max(float(raw_size[0]), 1.0)
            height = max(float(raw_size[1]), 1.0)
        except Exception as exc:
            logger.debug(
                "Method-flow persistence: failed to normalize node layout default for %s",
                node_key,
                exc_info=exc,
            )
            continue
        normalized[node_key] = (width, height)
    return normalized


MethodFlowWorkspaceSettings = MethodFlowModuleSettings


def _normalize_string_list(value, *, limit: int = 16) -> list[str]:
    if not isinstance(value, (list, tuple, set)):
        return []
    seen: set[str] = set()
    result: list[str] = []
    for item in value:
        normalized = str(item or "").strip()
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        result.append(normalized)
        if len(result) >= max(int(limit or 16), 1):
            break
    return result


def load_method_flow_state(panel) -> MethodFlowState:
    active_tab = str(
        _load_setting(
            panel,
            METHOD_FLOW_ACTIVE_TAB_KEY,
            "linear",
            expected_type=str,
        )
        or "linear"
    )
    legacy_graph_dirty = bool(
        _load_setting(
            panel,
            METHOD_FLOW_DIRTY_KEY,
            False,
            expected_type=bool,
        )
    )
    raw_envelope = _load_setting(
        panel,
        METHOD_FLOW_DRAFT_ENVELOPE_KEY,
        None,
    )
    raw_spec = None
    relationship_evidence: DraftRelationshipEvidence | None = None
    envelope_error: Exception | None = None
    if raw_envelope is not None:
        try:
            if not isinstance(raw_envelope, dict):
                raise ValueError("Method-flow draft envelope must be an object.")
            if str(raw_envelope.get("json_role") or "") != (
                METHOD_FLOW_DRAFT_JSON_ROLE
            ):
                raise ValueError("Unexpected method-flow draft json_role.")
            if str(raw_envelope.get("schema_version") or "") != (
                METHOD_FLOW_DRAFT_SCHEMA_VERSION
            ):
                raise ValueError("Unsupported method-flow draft schema.")
            if "graph_spec" not in raw_envelope or not isinstance(
                raw_envelope.get("graph_spec"), dict
            ):
                raise ValueError(
                    "Method-flow draft envelope graph_spec must be an object."
                )
            raw_spec = raw_envelope["graph_spec"]
            raw_evidence = raw_envelope.get("relationship_evidence")
            legacy_graph_dirty = bool(
                raw_envelope.get(
                    "legacy_graph_dirty_hint",
                    legacy_graph_dirty,
                )
            )
            if raw_evidence is not None:
                if not isinstance(raw_evidence, dict):
                    raise ValueError(
                        "Method-flow relationship evidence must be an object."
                    )
                relationship_evidence = (
                    deserialize_draft_relationship_evidence(raw_evidence)
                )
        except Exception as exc:
            envelope_error = exc
    else:
        raw_spec = _load_setting(panel, METHOD_FLOW_GRAPH_KEY, None)

    graph_spec: Optional[GraphSpec] = None
    migration_report: CVSpecMigrationReport | None = None
    artifact_health = MethodFlowArtifactHealth.MISSING
    artifact_reason = ""
    raw_artifact = _copy_raw_artifact(
        raw_envelope if raw_envelope is not None else raw_spec
    )
    decode_error = ""
    if envelope_error is not None:
        artifact_health = MethodFlowArtifactHealth.QUARANTINED
        artifact_reason = "invalid_draft_envelope"
        decode_error = str(envelope_error)
        relationship_evidence = None
    elif raw_spec is not None:
        try:
            decoded = deserialize_graph_spec_with_report(raw_spec)
            graph_spec = decoded.spec
            if (
                relationship_evidence is not None
                and not relationship_evidence_matches_graph_spec(
                    relationship_evidence,
                    graph_spec,
                )
            ):
                raise ValueError(
                    "Method-flow relationship evidence does not match "
                    "the graph in its draft envelope."
                )
            migration_report = decoded.migration_report
            artifact_health = (
                MethodFlowArtifactHealth.MIGRATED
                if decoded.migration_report.migrated
                else MethodFlowArtifactHealth.CURRENT
            )
        except Exception as exc:
            logger.debug(
                "Method-flow persistence: quarantined saved graph spec",
                exc_info=exc,
            )
            graph_spec = None
            if raw_envelope is not None:
                relationship_evidence = None
            artifact_health = MethodFlowArtifactHealth.QUARANTINED
            artifact_reason = (
                "invalid_draft_envelope"
                if raw_envelope is not None
                else _artifact_quarantine_reason(raw_spec, exc)
            )
            decode_error = str(exc)

    if active_tab not in {"linear", "advanced"}:
        active_tab = "linear"
    graph_dirty = (
        relationship_evidence.has_graph_local_edits
        if relationship_evidence is not None
        else legacy_graph_dirty
    )
    return MethodFlowState(
        graph_spec=graph_spec,
        active_tab=active_tab,
        graph_dirty=graph_dirty,
        relationship_evidence=relationship_evidence,
        graph_migration_report=migration_report,
        graph_artifact_health=artifact_health,
        graph_artifact_reason=artifact_reason,
        graph_raw_artifact=raw_artifact,
        graph_decode_error=decode_error,
    )


def _copy_raw_artifact(value: Any) -> Any:
    try:
        return deepcopy(value)
    except Exception:
        return value


def _artifact_quarantine_reason(raw_spec: Any, error: Exception) -> str:
    if not isinstance(raw_spec, dict):
        return "payload_not_object"
    json_role = str(raw_spec.get("json_role") or "").strip()
    if json_role and json_role != GRAPH_JSON_ROLE:
        return "unexpected_json_role"
    message = str(error or "").lower()
    if "unsupported" in message and "schema" in message:
        return "unsupported_schema"
    if "producer" in message:
        return "unexpected_producer"
    if "spec kind" in message:
        return "unexpected_spec_kind"
    return "decode_error"


def save_method_flow_state(
    panel,
    graph_spec: GraphSpec,
    *,
    graph_dirty: bool = False,
    relationship_evidence: DraftRelationshipEvidence | None = None,
) -> DraftPersistenceOutcome:
    envelope = {
        "json_role": METHOD_FLOW_DRAFT_JSON_ROLE,
        "schema_version": METHOD_FLOW_DRAFT_SCHEMA_VERSION,
        "graph_spec": serialize_graph_spec(graph_spec or GraphSpec()),
        "relationship_evidence": (
            serialize_draft_relationship_evidence(relationship_evidence)
            if relationship_evidence is not None
            else None
        ),
        "legacy_graph_dirty_hint": bool(graph_dirty),
    }
    saved = _save_setting(
        panel,
        METHOD_FLOW_DRAFT_ENVELOPE_KEY,
        envelope,
    )
    return DraftPersistenceOutcome(
        status=(
            DraftPersistenceStatus.SAVED
            if saved
            else DraftPersistenceStatus.FAILED
        ),
        failed_keys=(
            () if saved else (METHOD_FLOW_DRAFT_ENVELOPE_KEY,)
        ),
    )


def save_method_flow_active_tab(panel, active_tab: str) -> bool:
    active_tab_value = (
        "advanced"
        if str(active_tab or "").strip().lower() == "advanced"
        else "linear"
    )
    return _save_setting(
        panel,
        METHOD_FLOW_ACTIVE_TAB_KEY,
        active_tab_value,
    )


def load_method_flow_recent_node_types(panel) -> list[str]:
    raw = _load_setting(
        panel,
        METHOD_FLOW_RECENT_NODE_TYPES_KEY,
        [],
        expected_type=list,
    )
    return _normalize_string_list(raw, limit=24)


def save_method_flow_recent_node_types(panel, node_types) -> None:
    _save_setting(
        panel,
        METHOD_FLOW_RECENT_NODE_TYPES_KEY,
        _normalize_string_list(node_types, limit=24),
    )


def load_method_flow_favorite_node_types(panel) -> list[str]:
    raw = _load_setting(
        panel,
        METHOD_FLOW_FAVORITE_NODE_TYPES_KEY,
        [],
        expected_type=list,
    )
    return _normalize_string_list(raw, limit=48)


def save_method_flow_favorite_node_types(panel, node_types) -> None:
    _save_setting(
        panel,
        METHOD_FLOW_FAVORITE_NODE_TYPES_KEY,
        _normalize_string_list(node_types, limit=48),
    )


def load_method_flow_recent_snippet_ids(panel) -> list[str]:
    raw = _load_setting(
        panel,
        METHOD_FLOW_RECENT_SNIPPET_IDS_KEY,
        [],
        expected_type=list,
    )
    return _normalize_string_list(raw, limit=16)


def save_method_flow_recent_snippet_ids(panel, snippet_ids) -> None:
    _save_setting(
        panel,
        METHOD_FLOW_RECENT_SNIPPET_IDS_KEY,
        _normalize_string_list(snippet_ids, limit=16),
    )


def load_method_flow_node_layout_defaults(panel) -> dict[str, tuple[float, float]]:
    raw = _load_setting(
        panel,
        METHOD_FLOW_NODE_LAYOUT_DEFAULTS_KEY,
        {},
        expected_type=dict,
    )
    return _normalize_node_layout_defaults(raw)


def save_method_flow_node_layout_defaults(panel, node_layout_defaults) -> None:
    _save_setting(
        panel,
        METHOD_FLOW_NODE_LAYOUT_DEFAULTS_KEY,
        {
            str(node_type or "").strip(): [float(size[0]), float(size[1])]
            for node_type, size in _normalize_node_layout_defaults(dict(node_layout_defaults or {})).items()
        },
    )


def load_method_flow_module_settings(panel) -> MethodFlowModuleSettings:
    workspace_width = int(
        _load_setting(
            panel,
            METHOD_FLOW_WORKSPACE_WIDTH_KEY,
            960,
            expected_type=int,
        )
        or 960
    )
    workspace_height = int(
        _load_setting(
            panel,
            METHOD_FLOW_WORKSPACE_HEIGHT_KEY,
            540,
            expected_type=int,
        )
        or 540
    )
    snap_to_grid = bool(
        _load_setting(
            panel,
            METHOD_FLOW_SNAP_TO_GRID_KEY,
            False,
            expected_type=bool,
        )
    )
    grid_size = int(
        _load_setting(panel, METHOD_FLOW_GRID_SIZE_KEY, 20, expected_type=int) or 20
    )
    show_minimap = bool(
        _load_setting(
            panel,
            METHOD_FLOW_SHOW_MINIMAP_KEY,
            True,
            expected_type=bool,
        )
    )
    minimap_width = int(
        _load_setting(
            panel,
            METHOD_FLOW_MINIMAP_WIDTH_KEY,
            220,
            expected_type=int,
        )
        or 220
    )
    minimap_height = int(
        _load_setting(
            panel,
            METHOD_FLOW_MINIMAP_HEIGHT_KEY,
            150,
            expected_type=int,
        )
        or 150
    )
    show_edge_labels = bool(
        _load_setting(
            panel,
            METHOD_FLOW_SHOW_EDGE_LABELS_KEY,
            True,
            expected_type=bool,
        )
    )
    show_runtime_badges = bool(
        _load_setting(
            panel,
            METHOD_FLOW_SHOW_RUNTIME_BADGES_KEY,
            True,
            expected_type=bool,
        )
    )
    show_validation_badges = bool(
        _load_setting(
            panel,
            METHOD_FLOW_SHOW_VALIDATION_BADGES_KEY,
            True,
            expected_type=bool,
        )
    )
    auto_layout_horizontal_spacing = int(
        _load_setting(
            panel,
            METHOD_FLOW_AUTO_LAYOUT_H_SPACING_KEY,
            280,
            expected_type=int,
        )
        or 280
    )
    auto_layout_vertical_spacing = int(
        _load_setting(
            panel,
            METHOD_FLOW_AUTO_LAYOUT_V_SPACING_KEY,
            180,
            expected_type=int,
        )
        or 180
    )
    protect_required_nodes = bool(
        _load_setting(
            panel,
            METHOD_FLOW_PROTECT_REQUIRED_NODES_KEY,
            True,
            expected_type=bool,
        )
    )
    workspace_width = max(640, min(workspace_width, 960))
    workspace_height = max(360, min(workspace_height, 540))
    grid_size = max(8, min(grid_size, 80))
    minimap_width = max(160, min(minimap_width, 360))
    minimap_height = max(100, min(minimap_height, 260))
    auto_layout_horizontal_spacing = max(180, min(auto_layout_horizontal_spacing, 520))
    auto_layout_vertical_spacing = max(120, min(auto_layout_vertical_spacing, 360))
    return MethodFlowModuleSettings(
        workspace_width=workspace_width,
        workspace_height=workspace_height,
        snap_to_grid=snap_to_grid,
        grid_size=grid_size,
        show_minimap=show_minimap,
        minimap_width=minimap_width,
        minimap_height=minimap_height,
        show_edge_labels=show_edge_labels,
        show_runtime_badges=show_runtime_badges,
        show_validation_badges=show_validation_badges,
        auto_layout_horizontal_spacing=auto_layout_horizontal_spacing,
        auto_layout_vertical_spacing=auto_layout_vertical_spacing,
        protect_required_nodes=protect_required_nodes,
    )


def save_method_flow_module_settings(
    panel,
    *,
    workspace_width: int = 960,
    workspace_height: int = 540,
    snap_to_grid: bool = False,
    grid_size: int = 20,
    show_minimap: bool = True,
    minimap_width: int = 220,
    minimap_height: int = 150,
    show_edge_labels: bool = True,
    show_runtime_badges: bool = True,
    show_validation_badges: bool = True,
    auto_layout_horizontal_spacing: int = 280,
    auto_layout_vertical_spacing: int = 180,
    protect_required_nodes: bool = True,
) -> None:
    width_value = max(640, min(int(workspace_width or 960), 960))
    height_value = max(360, min(int(workspace_height or 540), 540))
    grid_size_value = max(8, min(int(grid_size or 20), 80))
    minimap_width_value = max(160, min(int(minimap_width or 220), 360))
    minimap_height_value = max(100, min(int(minimap_height or 150), 260))
    auto_layout_h_value = max(180, min(int(auto_layout_horizontal_spacing or 280), 520))
    auto_layout_v_value = max(120, min(int(auto_layout_vertical_spacing or 180), 360))
    _save_setting(panel, METHOD_FLOW_WORKSPACE_WIDTH_KEY, width_value)
    _save_setting(panel, METHOD_FLOW_WORKSPACE_HEIGHT_KEY, height_value)
    _save_setting(panel, METHOD_FLOW_SNAP_TO_GRID_KEY, bool(snap_to_grid))
    _save_setting(panel, METHOD_FLOW_GRID_SIZE_KEY, grid_size_value)
    _save_setting(panel, METHOD_FLOW_SHOW_MINIMAP_KEY, bool(show_minimap))
    _save_setting(panel, METHOD_FLOW_MINIMAP_WIDTH_KEY, minimap_width_value)
    _save_setting(panel, METHOD_FLOW_MINIMAP_HEIGHT_KEY, minimap_height_value)
    _save_setting(panel, METHOD_FLOW_SHOW_EDGE_LABELS_KEY, bool(show_edge_labels))
    _save_setting(panel, METHOD_FLOW_SHOW_RUNTIME_BADGES_KEY, bool(show_runtime_badges))
    _save_setting(panel, METHOD_FLOW_SHOW_VALIDATION_BADGES_KEY, bool(show_validation_badges))
    _save_setting(panel, METHOD_FLOW_AUTO_LAYOUT_H_SPACING_KEY, auto_layout_h_value)
    _save_setting(panel, METHOD_FLOW_AUTO_LAYOUT_V_SPACING_KEY, auto_layout_v_value)
    _save_setting(panel, METHOD_FLOW_PROTECT_REQUIRED_NODES_KEY, bool(protect_required_nodes))


def load_method_flow_workspace_settings(panel) -> MethodFlowWorkspaceSettings:
    return load_method_flow_module_settings(panel)


def save_method_flow_workspace_settings(panel, **kwargs) -> None:
    save_method_flow_module_settings(panel, **kwargs)
