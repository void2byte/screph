from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from ...utils import get_logger
from .models import GraphSpec, deserialize_graph_spec, serialize_graph_spec

logger = get_logger(__name__)


METHOD_FLOW_GRAPH_KEY = "cv_panel.method_flow.last_graph_spec"
METHOD_FLOW_ACTIVE_TAB_KEY = "cv_panel.method_flow.active_tab"
METHOD_FLOW_DIRTY_KEY = "cv_panel.method_flow.has_local_edits"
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


def _get_setting(sm, key: str, default):
    try:
        return sm.get_setting(key, default)
    except Exception as exc:
        logger.debug(
            "Method-flow persistence: failed to read setting %s; using default",
            key,
            exc_info=exc,
        )
        return default


def _set_setting(sm, key: str, value) -> bool:
    try:
        sm.set_setting(key, value)
        return True
    except Exception as exc:
        logger.debug(
            "Method-flow persistence: failed to write setting %s",
            key,
            exc_info=exc,
        )
        return False


@dataclass
class MethodFlowState:
    graph_spec: GraphSpec | None = None
    active_tab: str = "linear"
    graph_dirty: bool = False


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


def _get_settings_manager(panel):
    return getattr(getattr(panel, "mw", None), "settings_manager", None)


def load_method_flow_state(panel) -> MethodFlowState:
    sm = _get_settings_manager(panel)
    if not sm:
        return MethodFlowState()
    raw_spec = _get_setting(sm, METHOD_FLOW_GRAPH_KEY, None)
    active_tab = str(_get_setting(sm, METHOD_FLOW_ACTIVE_TAB_KEY, "linear") or "linear")
    graph_dirty = bool(_get_setting(sm, METHOD_FLOW_DIRTY_KEY, False))

    graph_spec: Optional[GraphSpec] = None
    if raw_spec is not None:
        try:
            graph_spec = deserialize_graph_spec(raw_spec)
        except Exception as exc:
            logger.debug("Method-flow persistence: failed to deserialize saved graph spec", exc_info=exc)
            graph_spec = None

    if active_tab not in {"linear", "advanced"}:
        active_tab = "linear"
    return MethodFlowState(
        graph_spec=graph_spec,
        active_tab=active_tab,
        graph_dirty=graph_dirty,
    )


def save_method_flow_state(
    panel,
    graph_spec: GraphSpec,
    *,
    active_tab: str = "linear",
    graph_dirty: bool = False,
) -> None:
    sm = _get_settings_manager(panel)
    if not sm:
        return
    active_tab_value = "advanced" if str(active_tab or "").strip().lower() == "advanced" else "linear"
    _set_setting(sm, METHOD_FLOW_GRAPH_KEY, serialize_graph_spec(graph_spec or GraphSpec()))
    _set_setting(sm, METHOD_FLOW_ACTIVE_TAB_KEY, active_tab_value)
    _set_setting(sm, METHOD_FLOW_DIRTY_KEY, bool(graph_dirty))


def load_method_flow_recent_node_types(panel) -> list[str]:
    sm = _get_settings_manager(panel)
    if not sm:
        return []
    raw = _get_setting(sm, METHOD_FLOW_RECENT_NODE_TYPES_KEY, [])
    return _normalize_string_list(raw, limit=24)


def save_method_flow_recent_node_types(panel, node_types) -> None:
    sm = _get_settings_manager(panel)
    if not sm:
        return
    _set_setting(
        sm,
        METHOD_FLOW_RECENT_NODE_TYPES_KEY,
        _normalize_string_list(node_types, limit=24),
    )


def load_method_flow_favorite_node_types(panel) -> list[str]:
    sm = _get_settings_manager(panel)
    if not sm:
        return []
    raw = _get_setting(sm, METHOD_FLOW_FAVORITE_NODE_TYPES_KEY, [])
    return _normalize_string_list(raw, limit=48)


def save_method_flow_favorite_node_types(panel, node_types) -> None:
    sm = _get_settings_manager(panel)
    if not sm:
        return
    _set_setting(
        sm,
        METHOD_FLOW_FAVORITE_NODE_TYPES_KEY,
        _normalize_string_list(node_types, limit=48),
    )


def load_method_flow_recent_snippet_ids(panel) -> list[str]:
    sm = _get_settings_manager(panel)
    if not sm:
        return []
    raw = _get_setting(sm, METHOD_FLOW_RECENT_SNIPPET_IDS_KEY, [])
    return _normalize_string_list(raw, limit=16)


def save_method_flow_recent_snippet_ids(panel, snippet_ids) -> None:
    sm = _get_settings_manager(panel)
    if not sm:
        return
    _set_setting(
        sm,
        METHOD_FLOW_RECENT_SNIPPET_IDS_KEY,
        _normalize_string_list(snippet_ids, limit=16),
    )


def load_method_flow_node_layout_defaults(panel) -> dict[str, tuple[float, float]]:
    sm = _get_settings_manager(panel)
    if not sm:
        return {}
    raw = _get_setting(sm, METHOD_FLOW_NODE_LAYOUT_DEFAULTS_KEY, {})
    return _normalize_node_layout_defaults(raw)


def save_method_flow_node_layout_defaults(panel, node_layout_defaults) -> None:
    sm = _get_settings_manager(panel)
    if not sm:
        return
    _set_setting(
        sm,
        METHOD_FLOW_NODE_LAYOUT_DEFAULTS_KEY,
        {
            str(node_type or "").strip(): [float(size[0]), float(size[1])]
            for node_type, size in _normalize_node_layout_defaults(dict(node_layout_defaults or {})).items()
        },
    )


def load_method_flow_module_settings(panel) -> MethodFlowModuleSettings:
    sm = _get_settings_manager(panel)
    if not sm:
        return MethodFlowModuleSettings()
    workspace_width = int(_get_setting(sm, METHOD_FLOW_WORKSPACE_WIDTH_KEY, 960) or 960)
    workspace_height = int(_get_setting(sm, METHOD_FLOW_WORKSPACE_HEIGHT_KEY, 540) or 540)
    snap_to_grid = bool(_get_setting(sm, METHOD_FLOW_SNAP_TO_GRID_KEY, False))
    grid_size = int(_get_setting(sm, METHOD_FLOW_GRID_SIZE_KEY, 20) or 20)
    show_minimap = bool(_get_setting(sm, METHOD_FLOW_SHOW_MINIMAP_KEY, True))
    minimap_width = int(_get_setting(sm, METHOD_FLOW_MINIMAP_WIDTH_KEY, 220) or 220)
    minimap_height = int(_get_setting(sm, METHOD_FLOW_MINIMAP_HEIGHT_KEY, 150) or 150)
    show_edge_labels = bool(_get_setting(sm, METHOD_FLOW_SHOW_EDGE_LABELS_KEY, True))
    show_runtime_badges = bool(_get_setting(sm, METHOD_FLOW_SHOW_RUNTIME_BADGES_KEY, True))
    show_validation_badges = bool(_get_setting(sm, METHOD_FLOW_SHOW_VALIDATION_BADGES_KEY, True))
    auto_layout_horizontal_spacing = int(_get_setting(sm, METHOD_FLOW_AUTO_LAYOUT_H_SPACING_KEY, 280) or 280)
    auto_layout_vertical_spacing = int(_get_setting(sm, METHOD_FLOW_AUTO_LAYOUT_V_SPACING_KEY, 180) or 180)
    protect_required_nodes = bool(_get_setting(sm, METHOD_FLOW_PROTECT_REQUIRED_NODES_KEY, True))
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
    sm = _get_settings_manager(panel)
    if not sm:
        return
    width_value = max(640, min(int(workspace_width or 960), 960))
    height_value = max(360, min(int(workspace_height or 540), 540))
    grid_size_value = max(8, min(int(grid_size or 20), 80))
    minimap_width_value = max(160, min(int(minimap_width or 220), 360))
    minimap_height_value = max(100, min(int(minimap_height or 150), 260))
    auto_layout_h_value = max(180, min(int(auto_layout_horizontal_spacing or 280), 520))
    auto_layout_v_value = max(120, min(int(auto_layout_vertical_spacing or 180), 360))
    _set_setting(sm, METHOD_FLOW_WORKSPACE_WIDTH_KEY, width_value)
    _set_setting(sm, METHOD_FLOW_WORKSPACE_HEIGHT_KEY, height_value)
    _set_setting(sm, METHOD_FLOW_SNAP_TO_GRID_KEY, bool(snap_to_grid))
    _set_setting(sm, METHOD_FLOW_GRID_SIZE_KEY, grid_size_value)
    _set_setting(sm, METHOD_FLOW_SHOW_MINIMAP_KEY, bool(show_minimap))
    _set_setting(sm, METHOD_FLOW_MINIMAP_WIDTH_KEY, minimap_width_value)
    _set_setting(sm, METHOD_FLOW_MINIMAP_HEIGHT_KEY, minimap_height_value)
    _set_setting(sm, METHOD_FLOW_SHOW_EDGE_LABELS_KEY, bool(show_edge_labels))
    _set_setting(sm, METHOD_FLOW_SHOW_RUNTIME_BADGES_KEY, bool(show_runtime_badges))
    _set_setting(sm, METHOD_FLOW_SHOW_VALIDATION_BADGES_KEY, bool(show_validation_badges))
    _set_setting(sm, METHOD_FLOW_AUTO_LAYOUT_H_SPACING_KEY, auto_layout_h_value)
    _set_setting(sm, METHOD_FLOW_AUTO_LAYOUT_V_SPACING_KEY, auto_layout_v_value)
    _set_setting(sm, METHOD_FLOW_PROTECT_REQUIRED_NODES_KEY, bool(protect_required_nodes))


def load_method_flow_workspace_settings(panel) -> MethodFlowWorkspaceSettings:
    return load_method_flow_module_settings(panel)


def save_method_flow_workspace_settings(panel, **kwargs) -> None:
    save_method_flow_module_settings(panel, **kwargs)
