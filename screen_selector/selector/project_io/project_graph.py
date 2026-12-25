from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from html import escape as html_escape
from pathlib import Path
from typing import Any, Iterable

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QColor, QPalette

from ui_common.palette import html_palette_tokens, mix_color

from .models import (
    PROJECT_KIND_TREE_MODULE,
    ProjectDiagnostic,
    ProjectEntry,
    ProjectMapNode,
)
from .scanner import ProjectScanner
from .project_graph_script import render_graph_script
from .project_graph_layout import branch_node_ids, compact_positions

logger = logging.getLogger(__name__)


class ProjectGraphError(RuntimeError):
    pass


@dataclass(frozen=True)
class ProjectGraphNode:
    node_id: str
    label: str
    kind: str
    status: str
    path: str = ""
    detail: str = ""
    tags: tuple[str, ...] = ()
    notes: str = ""
    diagnostics: tuple[ProjectDiagnostic, ...] = ()
    depth: int = 0
    description: str = ""
    coordinates: str = ""
    entity_type: str = ""
    thumbnail_key: str = ""


@dataclass(frozen=True)
class ProjectGraphEdge:
    source: str
    target: str
    kind: str = "contains"
    edge_id: str = ""


@dataclass(frozen=True)
class ProjectGraph:
    nodes: tuple[ProjectGraphNode, ...]
    edges: tuple[ProjectGraphEdge, ...]

    def to_cytoscape_elements(self) -> list[dict]:
        elements: list[dict] = []
        for node in self.nodes:
            elements.append(
                {
                    "data": {
                        "id": node.node_id,
                        "label": node.label,
                        "kind": node.kind,
                        "status": node.status,
                        "path": node.path,
                        "detail": node.detail,
                        "tags": list(node.tags),
                        "notes": node.notes,
                        "diagnostics": [
                            _diagnostic_to_dict(item) for item in node.diagnostics
                        ],
                    }
                }
            )
        for edge in self.edges:
            edge_data = _project_graph_edge_to_dict(edge)
            elements.append(
                {
                    "data": edge_data,
                }
            )
        return elements


def build_project_graph(
    *,
    selected: ProjectEntry,
    entries: Iterable[ProjectEntry],
    default_project_dir: str,
) -> ProjectGraph:
    scanner = ProjectScanner(default_project_dir)
    root = scanner.build_project_map(selected, tuple(entries))
    nodes: list[ProjectGraphNode] = []
    edges: list[ProjectGraphEdge] = []
    used_ids: set[str] = set()

    def visit(node: ProjectMapNode, parent_id: str = "", depth: int = 0) -> None:
        node_id = _unique_node_id(_node_key(node, parent_id), used_ids)
        nodes.append(
            ProjectGraphNode(
                node_id=node_id,
                label=node.title,
                kind=node.kind,
                status=node.status,
                path=node.path,
                detail=node.detail,
                tags=node.tags,
                notes=node.notes,
                diagnostics=node.diagnostics,
                depth=depth,
            )
        )
        if parent_id:
            edges.append(
                ProjectGraphEdge(
                    source=parent_id,
                    target=node_id,
                    kind="module" if node.kind == PROJECT_KIND_TREE_MODULE else "contains",
                )
            )
        for child in node.children:
            visit(child, node_id, depth + 1)

    visit(root)
    return ProjectGraph(nodes=tuple(nodes), edges=tuple(edges))


def export_graphml(graph: ProjectGraph, path: str | Path) -> str:
    try:
        import networkx as nx
    except Exception as exc:
        logger.exception("networkx is required for Project Manager GraphML export.")
        raise ProjectGraphError(
            QCoreApplication.translate(
                "SelectorMessages",
                "Экспорт GraphML требует установленный networkx.",
            )
        ) from exc

    nx_graph = nx.DiGraph()
    for node in graph.nodes:
        nx_graph.add_node(
            node.node_id,
            label=node.label,
            kind=node.kind,
            status=node.status,
            path=node.path,
            detail=node.detail,
        )
    for edge in graph.edges:
        nx_graph.add_edge(
            edge.source,
            edge.target,
            kind=edge.kind,
            edge_id=edge.edge_id,
        )
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    nx.write_graphml(nx_graph, output)
    return str(output)


def export_project_graph_html(graph: ProjectGraph, path: str | Path) -> str:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(render_project_graph_html(graph), encoding="utf-8")
    return str(output)


def export_project_graph_json(graph: ProjectGraph, path: str | Path) -> str:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(project_graph_to_dict(graph), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return str(output)


def project_graph_to_dict(graph: ProjectGraph) -> dict[str, Any]:
    return {
        "json_role": "screph_project_graph",
        "schema_version": "0.1.0",
        "tooling": {
            "primary": "Screph Project Manager",
            "open_formats": ["GraphML", "Cytoscape.js elements", "plain JSON"],
        },
        "nodes": [
            {
                "id": node.node_id,
                "label": node.label,
                "kind": node.kind,
                "status": node.status,
                "path": node.path,
                "detail": node.detail,
                "tags": list(node.tags),
                "notes": node.notes,
                "diagnostics": [
                    _diagnostic_to_dict(item) for item in node.diagnostics
                ],
                "depth": node.depth,
            }
            for node in graph.nodes
        ],
        "edges": [
            _project_graph_edge_to_dict(edge) for edge in graph.edges
        ],
        "cytoscape_elements": graph.to_cytoscape_elements(),
    }


def render_project_graph_html(
    graph: ProjectGraph,
    *,
    title: str = "Screph project graph",
    compact: bool = False,
    show_visibility_controls: bool = False,
    palette: QPalette | None = None,
    detail_options: dict[str, bool] | None = None,
    branch_root_id: str | None = None,
) -> str:
    payload = json.dumps(
        _svg_payload(graph, compact=compact, show_visibility_controls=show_visibility_controls,
                     detail_options=detail_options, branch_root_id=branch_root_id),
        ensure_ascii=False,
    )
    title_text = html_escape(str(title or "Screph project graph"), quote=True)
    active_palette = palette if palette is not None else QPalette()
    colors = html_palette_tokens(active_palette)
    base = QColor(active_palette.color(QPalette.ColorRole.Base))
    text = QColor(active_palette.color(QPalette.ColorRole.Text))

    def surface(accent: str, strength: float = 0.11) -> str:
        return mix_color(base, QColor(accent), strength).name()

    hidden_surface = mix_color(base, text, 0.15).name()
    return f"""<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<title>{title_text}</title>
<style>
body {{ margin: 0; font: 13px Segoe UI, sans-serif; background: {colors['base']}; color: {colors['text']}; }}
#graph {{ width: 100vw; height: 100vh; overflow: scroll; overflow-anchor: none; touch-action: none; user-select: none; cursor: grab; }}
#graphSurface {{ position: relative; overflow: clip; }}
#graphSurface > svg {{ position: absolute; display: block; }}
#graph.panning, #graph.panning * {{ cursor: grabbing; }}
.node {{ cursor: pointer; }}
.node:focus {{ outline: none; }}
.node:focus > rect {{ stroke: {colors['text']}; stroke-width: 3; }}
.edge-hit {{ stroke: transparent; stroke-width: 14; fill: none; pointer-events: stroke; cursor: pointer; }}
.edge {{ stroke: #64748b; stroke-width: 1.5; fill: none; }}
.edge.hierarchy {{ stroke: #38bdf8; }}
.edge.association {{ stroke: #a78bfa; stroke-dasharray: 5 4; }}
.edge.owns_feature {{ stroke: #94a3b8; stroke-dasharray: 2 3; }}
.edge.dataset_model {{ stroke: #a78bfa; stroke-width: 2.5; stroke-dasharray: 8 3; }}
.edge.selectable {{ pointer-events: stroke; cursor: pointer; }}
.edge.related-edge {{ stroke-width: 3; }}
.edge.selected-edge {{ stroke: {colors['text']}; stroke-width: 4; }}
.node.related-node > rect {{ stroke-width: 2.5; }}
.node.graph-muted > rect {{ stroke-opacity: .4; }}
.edge.graph-muted {{ opacity: .3; }}
.edge-arrow {{ fill: {colors['text']}; }}
.node rect {{ fill: {surface('#a78bfa')}; stroke: #a78bfa; stroke-width: 1.5; rx: 6; }}
.node text {{ fill: {colors['text']}; pointer-events: none; }}
.visibility-control {{ cursor: pointer; }}
.visibility-control rect {{ fill: {colors['alternate']}; stroke: {colors['border']}; stroke-width: 1; }}
.visibility-control path {{ fill: none; stroke: {colors['text']}; stroke-width: 1.4; pointer-events: none; }}
.hidden .visibility-control rect {{ stroke: #f97316; }}
.project rect {{ fill: {surface('#38bdf8')}; stroke: #38bdf8; }}
.autosave rect {{ fill: {surface('#f59e0b')}; stroke: #f59e0b; }}
.tree_module rect {{ fill: {surface('#a78bfa')}; stroke: #a78bfa; }}
.element rect {{ fill: {surface('#38bdf8')}; stroke: #38bdf8; }}
.selection_area rect {{ fill: {surface('#f59e0b')}; stroke: #f59e0b; }}
.dataset rect {{ fill: {surface('#a78bfa')}; stroke: var(--dataset-color, #a78bfa); stroke-width: 2.5; stroke-dasharray: 5 2; }}
.warning rect {{ stroke: #f59e0b; }}
.error rect {{ stroke: #ef4444; }}
.hidden rect {{ fill: {hidden_surface}; opacity: .58; stroke: {colors['border']}; }}
.hidden text {{ opacity: .68; }}
.node.frame-markup > rect {{ stroke: #ec4899; stroke-width: 3.5; filter: drop-shadow(0 0 4px #ec4899); }}
.selected rect {{ stroke: #22c55e; stroke-width: 3; }}
.node.chosen > rect {{ stroke: #22c55e; stroke-width: 4; stroke-opacity: 1; }}
</style>
</head>
<body>
<div id="graph"><div id="graphSurface"></div></div>
<script src="qrc:///qtwebchannel/qwebchannel.js"></script>
<script>
{render_graph_script(payload)}
</script>
</body>
</html>
"""


def _svg_payload(
    graph: ProjectGraph,
    *,
    compact: bool = False,
    show_visibility_controls: bool = False,
    detail_options: dict[str, bool] | None = None,
    branch_root_id: str | None = None,
) -> dict:
    total_nodes = len(graph.nodes)
    total_edges = len(graph.edges)
    if compact and branch_root_id:
        included = branch_node_ids(graph.nodes, graph.edges, branch_root_id)
        graph = ProjectGraph(
            tuple(node for node in graph.nodes if node.node_id in included),
            tuple(edge for edge in graph.edges if edge.source in included and edge.target in included),
        )
    levels: dict[int, list[ProjectGraphNode]] = {}
    for node in graph.nodes:
        levels.setdefault(node.depth, []).append(node)
    positions: dict[str, dict[str, int]] = {}
    node_width = 196 if compact else 170
    node_height = 42 if compact else 48
    row_gap = 60 if compact else 72
    col_gap = node_width + 60
    options = {key: bool(compact and (detail_options or {}).get(key))
               for key in ("thumbnails", "description", "coordinates", "entity_type")}
    if any(options.values()):
        node_width = 236
        node_height += (78 if options["thumbnails"] else 0)
        node_height += (32 if options["description"] else 0)
        node_height += 16 * (int(options["coordinates"]) + int(options["entity_type"]))
        row_gap = node_height + 18
        col_gap = node_width + 60
    label_x = 8 if compact else 10
    label_y = 17 if compact else 20
    subtitle_y = 33 if compact else 37
    for depth, nodes in levels.items():
        for row, node in enumerate(nodes):
            positions[node.node_id] = {"x": 24 + depth * col_gap, "y": 24 + row * row_gap}
    max_depth = max((node.depth for node in graph.nodes), default=0)
    max_rows = max((len(nodes) for nodes in levels.values()), default=1)
    width = node_width + (72 if compact else 90) + max_depth * col_gap
    height = node_height + (48 if compact else 42) + max(0, max_rows - (1 if compact else 0)) * row_gap
    layout_parents = {}
    if compact:
        positions, layout_parents = compact_positions(graph.nodes, graph.edges, row_gap, col_gap)
        width = max((pos["x"] for pos in positions.values()), default=24) + node_width + 48
        height = max((pos["y"] for pos in positions.values()), default=24) + node_height + 24
    return {
        "nodes": [
            {
                "id": node.node_id,
                "label": node.label,
                "kind": node.kind,
                "status": node.status,
                "path": node.path,
                "detail": node.detail,
                "tags": list(node.tags),
                "subtitle": (
                    QCoreApplication.translate("DatasetReferences", "Источник моделей")
                    if node.kind == "dataset" else _compact_subtitle(node) if compact else f"{node.kind} · {node.status}"
                ),
                "notes": node.notes,
                "description": node.description,
                "coordinates": node.coordinates,
                "entityType": node.entity_type,
                "thumbnailKey": node.thumbnail_key,
                "diagnostics": [
                    _diagnostic_to_dict(item) for item in node.diagnostics
                ],
            }
            for node in graph.nodes
        ],
        "edges": [
            _project_graph_edge_to_dict(edge) for edge in graph.edges
        ],
        "positions": positions,
        "layoutParents": layout_parents,
        "branchRootId": branch_root_id or "",
        "totalNodes": total_nodes,
        "totalEdges": total_edges,
        "width": width,
        "height": height,
        "nodeWidth": node_width,
        "nodeHeight": node_height,
        "labelX": label_x,
        "labelY": label_y,
        "subtitleY": subtitle_y,
        "labelFontSize": 12 if compact else 13,
        "subtitleFontSize": 10 if compact else 11,
        "labelLimit": 26,
        "visibilityButtonSize": 22,
        "compact": bool(compact),
        "labels": _graph_labels(),
        "showVisibilityControls": bool(show_visibility_controls),
        "detailOptions": options,
    }


def _graph_labels() -> dict[str, str]:
    return {
        "hide_tree": QCoreApplication.translate("ProjectGraphView", "Скрыть дерево"),
        "show_tree": QCoreApplication.translate("ProjectGraphView", "Показать дерево"),
        "hide_feature": QCoreApplication.translate("ProjectGraphView", "Скрыть признак"),
        "show_feature": QCoreApplication.translate("ProjectGraphView", "Показать признак"),
        "hierarchy": QCoreApplication.translate("ProjectGraphView", "Иерархия"),
        "owns_feature": QCoreApplication.translate("ProjectGraphView", "Владение признаком"),
        "association": QCoreApplication.translate("ProjectGraphView", "Связь"),
        "dataset_model": QCoreApplication.translate("ProjectGraphView", "Связь с датасетом"),
        "thumbnail_unavailable": QCoreApplication.translate("ProjectGraphView", "Нет изображения области"),
        "thumbnail_loading": QCoreApplication.translate("ProjectGraphView", "Загрузка изображения…"),
        "thumbnail_zoom": QCoreApplication.translate("ProjectGraphView", "Увеличьте масштаб для изображения"),
    }


def _compact_subtitle(node: ProjectGraphNode) -> str:
    if node.kind.startswith("feature_"):
        kind = QCoreApplication.translate("ProjectGraphView", "Признак")
    elif node.kind == "selection_area":
        kind = QCoreApplication.translate("ProjectGraphView", "Область")
    elif node.kind == "tree_module":
        kind = QCoreApplication.translate("ProjectGraphView", "Модуль")
    else:
        kind = QCoreApplication.translate("ProjectGraphView", "Элемент")
    identifier = next((tag.split("=", 1)[1] for tag in node.tags if tag.startswith("display_id=")), node.node_id)
    state = ""
    if node.status == "hidden" or "hidden" in node.tags:
        state = QCoreApplication.translate("ProjectGraphView", "скрыт")
    elif node.status == "warning":
        state = QCoreApplication.translate("ProjectGraphView", "внимание")
    elif node.status == "error":
        state = QCoreApplication.translate("ProjectGraphView", "ошибка")
    return " · ".join(part for part in (f"{kind} {identifier}", state) if part)


def _node_key(node: ProjectMapNode, parent_id: str) -> str:
    raw = node.path or f"{parent_id}/{node.kind}/{node.title}"
    return raw.replace("\\", "/")


def _diagnostic_to_dict(diagnostic: ProjectDiagnostic) -> dict[str, str]:
    return {
        "severity": diagnostic.severity,
        "code": diagnostic.code,
        "message": diagnostic.message,
        "path": diagnostic.path,
        "details": diagnostic.details,
    }


def _project_graph_edge_to_dict(edge: ProjectGraphEdge) -> dict[str, str]:
    payload = {
        "source": edge.source,
        "target": edge.target,
        "kind": edge.kind,
    }
    if edge.edge_id:
        payload["id"] = edge.edge_id
    return payload


def _unique_node_id(raw: str, used_ids: set[str]) -> str:
    base = raw.strip() or "node"
    candidate = base
    suffix = 2
    while candidate in used_ids:
        candidate = f"{base}#{suffix}"
        suffix += 1
    used_ids.add(candidate)
    return candidate
