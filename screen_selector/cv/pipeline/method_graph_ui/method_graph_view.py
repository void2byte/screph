from __future__ import annotations

"""Qt view for the processing graph inside the pipeline layer.

This widget renders method/dataflow nodes only. It must not be confused with
the higher-level selector `canvas_widget`, which operates on annotated image
elements and code-generation relationships.
"""

import logging
from typing import Any, Dict, Optional

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal, QCoreApplication, QSignalBlocker
from PySide6.QtGui import (
    QColor,
    QPainter,
    QPalette,
    QPen,
)
from PySide6.QtWidgets import (
    QGraphicsItem,
    QGraphicsScene,
    QGraphicsView,
    QToolButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from ui_common.assets import load_icon

from .compiler import compile_graph_spec
from .graph_layout import (
    aligned_node_positions, dependency_layout, distributed_node_positions,
    nearest_free_translation,
)
from .validation import analyze_graph_spec
from .comment_frames import CommentFrameSpec, get_comment_frames, update_comment_frame
from .models import (
    GraphEdgeSpec,
    GraphNodeSpec,
    GraphSpec,
    graph_spec_semantic_digest,
)
from .runtime_visuals import (
    payload_kind_color,
)
from .comment_frame_item import _CommentFrameItem
from .edge_items import _DragEdgeItem, _EdgeItem
from .navigation_view import GraphMiniMapView, GraphNavigationView
from .node_item import _NodeItem
from .node_presentation import (
    _estimated_node_total_height,
    _estimated_node_total_width,
)
from .text_formatting import plain_tooltip_html


logger = logging.getLogger(__name__)


_WORKSPACE_LEFT = 0.0
_WORKSPACE_TOP = 0.0
_WORKSPACE_PADDING = 140.0
_DEFAULT_WORKSPACE_WIDTH = 960.0
_DEFAULT_WORKSPACE_HEIGHT = 540.0


class CVMethodGraphViewWidget(QWidget):
    changed = Signal()
    selectionChanged = Signal(str)
    nodeMoveCommitted = Signal(object)
    nodeResizeCommitted = Signal(object)
    commentFrameMoveCommitted = Signal(object)
    commentFrameResizeCommitted = Signal(object)
    nodeSettingsRequested = Signal(str)
    connectionRequested = Signal(str, str, str, str)
    connectionDetachRequested = Signal(str)
    connectionReconnectRequested = Signal(str, str, str, str, str)
    nodeContextMenuRequested = Signal(str, object)
    edgeContextMenuRequested = Signal(str, object)
    commentFrameContextMenuRequested = Signal(str, object)
    canvasContextMenuRequested = Signal(object)
    canvasQuickAddRequested = Signal(object)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._controller = parent
        self._graph_spec = GraphSpec()
        self._comment_frame_items: Dict[str, _CommentFrameItem] = {}
        self._node_items: Dict[str, _NodeItem] = {}
        self._edge_items: list[_EdgeItem] = []
        self._runtime_trace_map: Dict[str, Dict[str, object]] = {}
        self._runtime_edge_map: Dict[str, Dict[str, object]] = {}
        self._validation_node_map: Dict[str, Dict[str, object]] = {}
        self._has_runtime_snapshot = False
        self._updating_scene = False
        self._settling_nodes = False
        self._drag_connection: Dict[str, object] | None = None
        self._drag_edge_item: _DragEdgeItem | None = None
        self._drag_hover_tooltip: str = ""
        self._move_tracking: Dict[str, tuple[str, tuple[float, float]]] | None = None
        self._resize_node_drag: Dict[str, object] | None = None
        self._resize_frame_drag: Dict[str, object] | None = None
        self._workspace_width = int(_DEFAULT_WORKSPACE_WIDTH)
        self._workspace_height = int(_DEFAULT_WORKSPACE_HEIGHT)
        self._snap_to_grid = False
        self._grid_size = 20
        self._show_minimap = True
        self._minimap_width = 220
        self._minimap_height = 150
        self._show_edge_labels = True
        self._show_runtime_badges = True
        self._show_validation_badges = True
        self._show_node_previews = False
        self._auto_layout_horizontal_spacing = 280
        self._auto_layout_vertical_spacing = 180

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.scene = QGraphicsScene(self)
        self.scene.selectionChanged.connect(self._on_selection_changed)
        self.view = GraphNavigationView(self.scene, self)
        root.addWidget(self.view)
        self.minimap = GraphMiniMapView(self.scene, self.view, self)
        self.minimap.setFixedSize(self._minimap_width, self._minimap_height)
        self.minimap.raise_()
        self.minimap_toggle_button = QToolButton(self)
        self.minimap_toggle_button.setObjectName("methodGraphMinimapToggle")
        self.minimap_toggle_button.setIcon(load_icon("workspace_minimap.svg"))
        self.minimap_toggle_button.setIconSize(QSize(16, 16))
        self.minimap_toggle_button.setFixedSize(24, 22)
        self.minimap_toggle_button.setCheckable(True)
        self.minimap_toggle_button.setChecked(True)
        self.minimap_toggle_button.setAutoRaise(True)
        self.minimap_toggle_button.setAccessibleName(
            QCoreApplication.translate("CVMethodGraphView", "Показать или скрыть миникарту")
        )
        self.minimap_toggle_button.toggled.connect(self.set_minimap_visibility)
        self._sync_minimap_toggle_tooltip()
        self.minimap_toggle_button.raise_()

    def _workspace_rect(self) -> QRectF:
        max_right = _WORKSPACE_LEFT + float(self._workspace_width)
        max_bottom = _WORKSPACE_TOP + float(self._workspace_height)
        for frame in get_comment_frames(self._graph_spec):
            x = float(getattr(frame, "position", (0.0, 0.0))[0])
            y = float(getattr(frame, "position", (0.0, 0.0))[1])
            width = max(float(getattr(frame, "size", (360.0, 220.0))[0]), 220.0)
            height = max(float(getattr(frame, "size", (360.0, 220.0))[1]), 140.0)
            max_right = max(max_right, x + width + _WORKSPACE_PADDING)
            max_bottom = max(max_bottom, y + height + _WORKSPACE_PADDING)
        for node in (self._graph_spec.nodes or []):
            x = float(getattr(node, "position", (0.0, 0.0))[0])
            y = float(getattr(node, "position", (0.0, 0.0))[1])
            item = self._node_items.get(str(getattr(node, "id", "") or ""))
            width = item.width if item is not None else _estimated_node_total_width(node)
            height = item.total_height if item is not None else _estimated_node_total_height(node)
            max_right = max(max_right, x + width + _WORKSPACE_PADDING)
            max_bottom = max(max_bottom, y + height + _WORKSPACE_PADDING)
        return QRectF(_WORKSPACE_LEFT, _WORKSPACE_TOP, max_right - _WORKSPACE_LEFT, max_bottom - _WORKSPACE_TOP)

    def set_graph_spec(self, spec: GraphSpec) -> None:
        # The host supplies a detached UI working copy, never committed authority.
        spec = spec or GraphSpec()
        if self._apply_layout_only_spec(spec):
            return
        self._graph_spec = spec
        self._rebuild_scene()

    def _apply_layout_only_spec(self, spec: GraphSpec) -> bool:
        spec_id = str(spec.spec_id or "").strip()
        if not spec_id or self.has_active_interaction() or spec_id != str(self._graph_spec.spec_id or "").strip():
            return False
        if graph_spec_semantic_digest(spec) != graph_spec_semantic_digest(self._graph_spec):
            return False
        nodes = list(spec.nodes or [])
        nodes_by_id = {str(node.id or ""): node for node in nodes}
        frames = get_comment_frames(spec)
        frames_by_id = {str(frame.id or ""): frame for frame in frames}
        rendered_edges = [
            edge for edge in (spec.edges or []) if bool(getattr(edge, "enabled", True))
            and str(edge.source_node_id or "") in nodes_by_id
            and str(edge.target_node_id or "") in nodes_by_id
        ]
        edges_by_id = {str(edge.id or ""): edge for edge in rendered_edges}
        if (
            not all((*nodes_by_id, *frames_by_id, *edges_by_id))
            or len(nodes_by_id) != len(nodes)
            or set(nodes_by_id) != set(self._node_items)
            or len(frames_by_id) != len(frames)
            or set(frames_by_id) != set(self._comment_frame_items)
            or not len(edges_by_id) == len(rendered_edges) == len(self._edge_items)
            or set(edges_by_id) != {str(item.edge.id or "") for item in self._edge_items}
        ):
            return False
        self._updating_scene = True
        blocker = QSignalBlocker(self.scene)
        try:
            self._graph_spec = spec
            self.scene.setSceneRect(self._workspace_rect())
            for item_id, item in self._comment_frame_items.items():
                item.prepareGeometryChange()
                item.frame = frames_by_id[item_id]
                item.setPos(QPointF(*item.frame.position))
                item._apply_interaction_state()
                item.update()
            for item_id, item in self._node_items.items():
                item.prepareGeometryChange()
                item.node = nodes_by_id[item_id]
                item.setPos(QPointF(*item.node.position))
                item._apply_interaction_state()
                item._refresh_tooltip()
                item.update()
            for item in self._edge_items:
                item.edge = edges_by_id[str(item.edge.id or "")]
            self._refresh_edges()
        except Exception:
            logger.exception("method_graph_view: layout-only scene update failed; rebuilding")
            return False
        finally:
            self._updating_scene = False
        return True

    def get_graph_spec(self) -> GraphSpec:
        return self._graph_spec

    def set_workspace_preferences(self, width: int, height: int) -> None:
        self._workspace_width = max(640, min(int(width or _DEFAULT_WORKSPACE_WIDTH), 960))
        self._workspace_height = max(360, min(int(height or _DEFAULT_WORKSPACE_HEIGHT), 540))
        self.scene.setSceneRect(self._workspace_rect())
        self._refresh_edges()
        try:
            self.view.horizontalScrollBar().setValue(0)
            self.view.verticalScrollBar().setValue(0)
        except Exception as exc:
            logger.debug("method_graph_view: failed to reset workspace scrollbars after resize", exc_info=exc)

    def get_workspace_preferences(self) -> tuple[int, int]:
        return int(self._workspace_width), int(self._workspace_height)

    def apply_module_settings(self, settings) -> None:
        if settings is None:
            return
        self._workspace_width = max(640, min(int(getattr(settings, "workspace_width", _DEFAULT_WORKSPACE_WIDTH) or _DEFAULT_WORKSPACE_WIDTH), 960))
        self._workspace_height = max(360, min(int(getattr(settings, "workspace_height", _DEFAULT_WORKSPACE_HEIGHT) or _DEFAULT_WORKSPACE_HEIGHT), 540))
        self._snap_to_grid = bool(getattr(settings, "snap_to_grid", False))
        self._grid_size = max(8, min(int(getattr(settings, "grid_size", 20) or 20), 80))
        self._show_minimap = bool(getattr(settings, "show_minimap", True))
        self._minimap_width = max(160, min(int(getattr(settings, "minimap_width", 220) or 220), 360))
        self._minimap_height = max(100, min(int(getattr(settings, "minimap_height", 150) or 150), 260))
        self._show_edge_labels = bool(getattr(settings, "show_edge_labels", True))
        self._show_runtime_badges = bool(getattr(settings, "show_runtime_badges", True))
        self._show_validation_badges = bool(getattr(settings, "show_validation_badges", True))
        self._auto_layout_horizontal_spacing = max(180, min(int(getattr(settings, "auto_layout_horizontal_spacing", 280) or 280), 520))
        self._auto_layout_vertical_spacing = max(120, min(int(getattr(settings, "auto_layout_vertical_spacing", 180) or 180), 360))
        self.minimap.setFixedSize(self._minimap_width, self._minimap_height)
        with QSignalBlocker(self.minimap_toggle_button):
            self.minimap_toggle_button.setChecked(self._show_minimap)
        self._sync_minimap_toggle_tooltip()
        self._rebuild_scene()
        self._layout_minimap()
        self.view.viewport().update()

    def set_minimap_visibility(self, visible: bool) -> None:
        self._show_minimap = bool(visible)
        if self.minimap_toggle_button.isChecked() != self._show_minimap:
            with QSignalBlocker(self.minimap_toggle_button):
                self.minimap_toggle_button.setChecked(self._show_minimap)
        self._sync_minimap_toggle_tooltip()
        self._layout_minimap()

    def _sync_minimap_toggle_tooltip(self) -> None:
        self.minimap_toggle_button.setToolTip(
            QCoreApplication.translate("CVMethodGraphView", "Показать или скрыть миникарту")
        )

    def get_module_settings(self) -> dict[str, object]:
        return {
            "workspace_width": int(self._workspace_width),
            "workspace_height": int(self._workspace_height),
            "snap_to_grid": bool(self._snap_to_grid),
            "grid_size": int(self._grid_size),
            "show_minimap": bool(self._show_minimap),
            "minimap_width": int(self._minimap_width),
            "minimap_height": int(self._minimap_height),
            "show_edge_labels": bool(self._show_edge_labels),
            "show_runtime_badges": bool(self._show_runtime_badges),
            "show_validation_badges": bool(self._show_validation_badges),
            "auto_layout_horizontal_spacing": int(self._auto_layout_horizontal_spacing),
            "auto_layout_vertical_spacing": int(self._auto_layout_vertical_spacing),
        }

    def set_runtime_trace(self, trace, edge_payloads=None) -> None:
        trace_map: Dict[str, Dict[str, object]] = {}
        for entry in (trace or []):
            if not isinstance(entry, dict):
                continue
            node_id = str(entry.get("id") or "").strip()
            if not node_id:
                continue
            trace_map[node_id] = dict(entry)
        self._runtime_trace_map = trace_map
        edge_map: Dict[str, Dict[str, object]] = {}
        for entry in (edge_payloads or []):
            if not isinstance(entry, dict):
                continue
            edge_id = str(entry.get("id") or "").strip()
            if not edge_id:
                continue
            edge_map[edge_id] = dict(entry)
        self._runtime_edge_map = edge_map
        self._has_runtime_snapshot = bool(self._runtime_trace_map or self._runtime_edge_map)
        self._apply_runtime_trace()

    def set_node_preview_visibility(self, visible: bool) -> None:
        normalized = bool(visible)
        if normalized == self._show_node_previews:
            return
        self._show_node_previews = normalized
        for item in self._node_items.values():
            item.prepareGeometryChange()
            item.update()
        self._refresh_edges()

    def set_validation_report(self, report) -> None:
        node_reports = dict(getattr(report, "node_reports", {}) or {})
        validation_map: Dict[str, Dict[str, object]] = {}
        for node in (self._graph_spec.nodes or []):
            entry = node_reports.get(str(node.id or ""))
            if entry is None:
                continue
            missing_input_keys = [
                str(getattr(port, "key", "") or "")
                for port in (node.inputs or ())
                if not bool(getattr(port, "optional", False))
                and not any(
                    str(edge.target_node_id or "") == str(node.id or "")
                    and str(edge.target_port_key or "") == str(getattr(port, "key", "") or "")
                    and bool(getattr(edge, "enabled", True))
                    for edge in (self._graph_spec.edges or [])
                )
            ]
            validation_map[str(node.id or "")] = {
                "in_execution": bool(getattr(entry, "in_execution", True)),
                "issues": list(getattr(entry, "issues", []) or []),
                "warnings": list(getattr(entry, "warnings", []) or []),
                "notes": list(getattr(entry, "notes", []) or []),
                "missing_input_keys": missing_input_keys,
                "available_inputs": sorted(
                    str(item) for item in (getattr(entry, "available_inputs", set()) or set())
                ),
                "required_inputs": sorted(
                    str(item) for item in (getattr(entry, "required_inputs", set()) or set())
                ),
                "optional_inputs": sorted(
                    str(item) for item in (getattr(entry, "optional_inputs", set()) or set())
                ),
                "outputs": sorted(
                    str(item) for item in (getattr(entry, "outputs", set()) or set())
                ),
                "stale_inputs": sorted(
                    str(item) for item in (getattr(entry, "stale_inputs", set()) or set())
                ),
                "invalidates": sorted(
                    str(item) for item in (getattr(entry, "invalidates", set()) or set())
                ),
                "adapter_suggestions": list(
                    getattr(entry, "adapter_suggestions", []) or []
                ),
            }
        self._validation_node_map = validation_map
        self._apply_validation_report()

    def auto_layout(self) -> None:
        spec = self._graph_spec
        plan = compile_graph_spec(spec)
        nodes_by_id = {node.id: node for node in (spec.nodes or [])}
        sizes = {
            node_id: (item.width, item.total_height) if (item := self._node_items.get(node_id)) is not None
            else (_estimated_node_total_width(node), _estimated_node_total_height(node))
            for node_id, node in nodes_by_id.items()
        }
        positions = dependency_layout(
            spec, plan.ordered_node_ids, sizes,
            {node_id for node_id, item in self._node_items.items() if item.is_locked()},
            horizontal_spacing=self._auto_layout_horizontal_spacing,
            vertical_spacing=self._auto_layout_vertical_spacing,
        )
        for node_id, position in positions.items():
            nodes_by_id[node_id].position = position
        self._rebuild_scene()
        self.changed.emit()

    def fit_to_graph(self) -> None:
        bounds = self.scene.itemsBoundingRect()
        if not bounds.isValid():
            return
        self.view.fitInView(bounds.adjusted(-80.0, -80.0, 80.0, 80.0), Qt.AspectRatioMode.KeepAspectRatio)
        self._update_minimap()

    def _safe_selected_items(self) -> list[QGraphicsItem]:
        try:
            return list(self.scene.selectedItems())
        except RuntimeError:
            logger.debug("method_graph_view: selectedItems() hit deleted graphics item during scene update")
            return []

    def get_selected_node_ids(self) -> list[str]:
        return [
            str(item.node.id or "")
            for item in self._safe_selected_items()
            if isinstance(item, _NodeItem)
        ]

    def subject_at_position(self, viewport_point):
        """Read native identities without triggering a graph gesture/selection."""
        scene_pos = self.view.mapToScene(viewport_point)
        port = self._find_port_hit(scene_pos)
        if port is not None:
            item, entry = port
            return "port", item.node.id, entry["direction"], entry["key"]
        item = self._find_node_item_at(scene_pos)
        if item is not None:
            return "step", item.node.id, "", ""
        item = self._find_edge_item_at(scene_pos)
        return ("edge", item.edge.id, "", "") if item is not None else None

    def subject_view_rect(self, kind, identifier, direction="", port_key=""):
        """Current viewport projection of an existing native graph entity."""
        item = (next((entry for entry in self._edge_items if entry.edge.id == identifier), None)
                if kind == "edge" else self._node_items.get(identifier))
        if item is None:
            return QRectF().toRect()
        if kind == "port":
            point = item.mapToScene(item.port_anchor(port_key, is_output=direction == "output"))
            scene_rect = QRectF(point.x() - 8, point.y() - 8, 16, 16)
        else:
            scene_rect = item.sceneBoundingRect()
        return self.view.mapFromScene(scene_rect).boundingRect().intersected(self.view.viewport().rect())

    def get_selected_edge_ids(self) -> list[str]:
        return [
            str(item.edge.id or "")
            for item in self._safe_selected_items()
            if isinstance(item, _EdgeItem)
        ]

    def get_selected_comment_frame_ids(self) -> list[str]:
        return [
            str(item.frame.id or "")
            for item in self._safe_selected_items()
            if isinstance(item, _CommentFrameItem)
        ]

    def get_selected_nodes(self) -> list[GraphNodeSpec]:
        node_ids = set(self.get_selected_node_ids())
        return [
            node
            for node in (self._graph_spec.nodes or [])
            if str(node.id or "") in node_ids
        ]

    def get_selected_edges(self) -> list[GraphEdgeSpec]:
        edge_ids = set(self.get_selected_edge_ids())
        return [
            edge
            for edge in (self._graph_spec.edges or [])
            if str(edge.id or "") in edge_ids
        ]

    def get_selected_comment_frames(self) -> list[CommentFrameSpec]:
        frame_ids = set(self.get_selected_comment_frame_ids())
        return [
            frame
            for frame in get_comment_frames(self._graph_spec)
            if str(frame.id or "") in frame_ids
        ]

    def get_selected_node(self) -> GraphNodeSpec | None:
        node_id = self.get_selected_node_id()
        if not node_id:
            return None
        for node in (self._graph_spec.nodes or []):
            if str(node.id or "") == node_id:
                return node
        return None

    def get_selected_edge(self) -> GraphEdgeSpec | None:
        edge_id = self.get_selected_edge_id()
        if not edge_id:
            return None
        for edge in (self._graph_spec.edges or []):
            if str(edge.id or "") == edge_id:
                return edge
        return None

    def get_selected_comment_frame(self) -> CommentFrameSpec | None:
        frame_id = self.get_selected_comment_frame_id()
        if not frame_id:
            return None
        for frame in get_comment_frames(self._graph_spec):
            if str(frame.id or "") == frame_id:
                return frame
        return None

    def get_selected_node_id(self) -> str:
        for item in self._safe_selected_items():
            if isinstance(item, _NodeItem):
                return str(item.node.id or "")
        return ""

    def get_selected_edge_id(self) -> str:
        for item in self._safe_selected_items():
            if isinstance(item, _EdgeItem):
                return str(item.edge.id or "")
        return ""

    def get_selected_comment_frame_id(self) -> str:
        for item in self._safe_selected_items():
            if isinstance(item, _CommentFrameItem):
                return str(item.frame.id or "")
        return ""

    def node_viewport_rect(self, node_id: str):
        """Live viewport coordinates, including nodes that need scrolling into view."""
        from PySide6.QtCore import QRect

        item = self._node_items.get(str(node_id))
        if item is None:
            return QRect()
        return self.view.mapFromScene(item.sceneBoundingRect()).boundingRect()

    def reveal_node(self, node_id: str) -> None:
        """Scroll a committed node into view without editing the graph."""
        item = self._node_items.get(str(node_id))
        if item is not None:
            self.view.ensureVisible(item)

    def select_node(self, node_id: str) -> None:
        target_id = str(node_id or "").strip()
        for frame_item in self._comment_frame_items.values():
            frame_item.setSelected(False)
        for item_id, item in self._node_items.items():
            item.setSelected(str(item_id or "") == target_id)
            if str(item_id or "") == target_id:
                self.view.centerOn(item)
        for edge_item in self._edge_items:
            edge_item.setSelected(False)

    def select_nodes(self, node_ids: list[str]) -> None:
        target_ids = {str(item or "").strip() for item in (node_ids or []) if str(item or "").strip()}
        focus_item = None
        for frame_item in self._comment_frame_items.values():
            frame_item.setSelected(False)
        for item_id, item in self._node_items.items():
            selected = str(item_id or "") in target_ids
            item.setSelected(selected)
            if focus_item is None and selected:
                focus_item = item
        for edge_item in self._edge_items:
            edge_item.setSelected(False)
        if focus_item is not None:
            self.view.centerOn(focus_item)

    def select_edge(self, edge_id: str) -> None:
        target_id = str(edge_id or "").strip()
        for frame_item in self._comment_frame_items.values():
            frame_item.setSelected(False)
        for item in self._node_items.values():
            item.setSelected(False)
        for edge_item in self._edge_items:
            selected = str(edge_item.edge.id or "") == target_id
            edge_item.setSelected(selected)
            if selected:
                self.view.centerOn(edge_item)

    def select_comment_frame(self, frame_id: str) -> None:
        target_id = str(frame_id or "").strip()
        for item in self._node_items.values():
            item.setSelected(False)
        for edge_item in self._edge_items:
            edge_item.setSelected(False)
        for item_id, item in self._comment_frame_items.items():
            selected = str(item_id or "") == target_id
            item.setSelected(selected)
            if selected:
                self.view.centerOn(item)

    def select_items(
        self,
        *,
        node_ids: list[str] | None = None,
        edge_ids: list[str] | None = None,
        frame_ids: list[str] | None = None,
    ) -> None:
        target_node_ids = {
            str(item or "").strip()
            for item in (node_ids or [])
            if str(item or "").strip()
        }
        target_edge_ids = {
            str(item or "").strip()
            for item in (edge_ids or [])
            if str(item or "").strip()
        }
        target_frame_ids = {
            str(item or "").strip()
            for item in (frame_ids or [])
            if str(item or "").strip()
        }
        focus_item = None
        for item_id, item in self._node_items.items():
            selected = str(item_id or "") in target_node_ids
            item.setSelected(selected)
            if focus_item is None and selected:
                focus_item = item
        for edge_item in self._edge_items:
            selected = str(edge_item.edge.id or "") in target_edge_ids
            edge_item.setSelected(selected)
            if focus_item is None and selected:
                focus_item = edge_item
        for item_id, item in self._comment_frame_items.items():
            selected = str(item_id or "") in target_frame_ids
            item.setSelected(selected)
            if focus_item is None and selected:
                focus_item = item
        if focus_item is not None:
            self.view.centerOn(focus_item)

    def _scene_pos_from_event(self, event) -> QPointF:
        try:
            return self.view.mapToScene(event.position().toPoint())
        except Exception as exc:
            logger.debug("method_graph_view: failed to map scene position from position()", exc_info=exc)
        return QPointF()

    def _find_comment_frame_resize_hit(self, scene_pos: QPointF) -> _CommentFrameItem | None:
        for item in self.scene.items(
            scene_pos,
            Qt.ItemSelectionMode.IntersectsItemShape,
            Qt.SortOrder.DescendingOrder,
            self.view.transform(),
        ):
            if not isinstance(item, _CommentFrameItem):
                continue
            if item.is_locked():
                continue
            local_pos = item.mapFromScene(scene_pos)
            if item.hit_test_resize_handle(local_pos):
                return item
        return None

    def _find_node_resize_hit(self, scene_pos: QPointF) -> _NodeItem | None:
        for item in self.scene.items(
            scene_pos,
            Qt.ItemSelectionMode.IntersectsItemShape,
            Qt.SortOrder.DescendingOrder,
            self.view.transform(),
        ):
            if not isinstance(item, _NodeItem):
                continue
            if item.is_locked():
                continue
            local_pos = item.mapFromScene(scene_pos)
            if item.hit_test_resize_handle(local_pos):
                return item
        return None

    def _find_port_hit(self, scene_pos: QPointF) -> tuple[_NodeItem, dict[str, Any]] | None:
        for item in self.scene.items(
            scene_pos,
            Qt.ItemSelectionMode.IntersectsItemShape,
            Qt.SortOrder.DescendingOrder,
            self.view.transform(),
        ):
            if not isinstance(item, _NodeItem):
                continue
            local_pos = item.mapFromScene(scene_pos)
            hit = item.hit_test_port(local_pos)
            if hit is not None:
                return item, hit
        return None

    def _find_node_item_at(self, scene_pos: QPointF) -> _NodeItem | None:
        for item in self.scene.items(
            scene_pos,
            Qt.ItemSelectionMode.IntersectsItemShape,
            Qt.SortOrder.DescendingOrder,
            self.view.transform(),
        ):
            if isinstance(item, _NodeItem):
                return item
        for item in self._node_items.values():
            local_pos = item.mapFromScene(scene_pos)
            if item.boundingRect().contains(local_pos):
                return item
        return None

    def _find_edge_item_at(self, scene_pos: QPointF) -> _EdgeItem | None:
        for item in self.scene.items(
            scene_pos,
            Qt.ItemSelectionMode.IntersectsItemShape,
            Qt.SortOrder.DescendingOrder,
            self.view.transform(),
        ):
            if isinstance(item, _EdgeItem):
                return item
        return None

    def _find_comment_frame_item_at(self, scene_pos: QPointF) -> _CommentFrameItem | None:
        for item in self.scene.items(
            scene_pos,
            Qt.ItemSelectionMode.IntersectsItemShape,
            Qt.SortOrder.DescendingOrder,
            self.view.transform(),
        ):
            if isinstance(item, _CommentFrameItem):
                return item
        return None

    @staticmethod
    def _describe_graph_item(item: object | None) -> str:
        if isinstance(item, _NodeItem):
            return f"node:{str(item.node.id or '')}:{str(item.node.title or '')}"
        if isinstance(item, _EdgeItem):
            return f"edge:{str(item.edge.id or '')}:{str(item.edge.source_node_id or '')}->{str(item.edge.target_node_id or '')}"
        if isinstance(item, _CommentFrameItem):
            return f"frame:{str(item.frame.id or '')}:{str(item.frame.title or '')}"
        return type(item).__name__ if item is not None else "None"

    @staticmethod
    def _port_info_from_model_port(port: object, *, direction: str, is_output: bool) -> dict[str, Any]:
        return {
            "direction": str(direction or ""),
            "is_output": bool(is_output),
            "key": str(getattr(port, "key", "") or ""),
            "kind": str(getattr(port, "kind", "") or ""),
            "optional": bool(getattr(port, "optional", False)),
        }

    @staticmethod
    def _drag_ports_compatible(start_port: dict[str, Any], target_port: dict[str, Any]) -> bool:
        if not start_port or not target_port:
            return False
        if str(start_port.get("kind") or "") != str(target_port.get("kind") or ""):
            return False
        return str(start_port.get("direction") or "") != str(target_port.get("direction") or "")

    def _resolve_drag_target_port(
        self,
        scene_pos: QPointF,
        start_port: dict[str, Any],
    ) -> tuple[_NodeItem | None, dict[str, Any] | None, dict[str, Any] | None, list[dict[str, Any]]]:
        hovered_hit = self._find_port_hit(scene_pos)
        node_item = hovered_hit[0] if hovered_hit is not None else self._find_node_item_at(scene_pos)
        hovered_port = hovered_hit[1] if hovered_hit is not None and hovered_hit[0] is node_item else None
        if node_item is None:
            return None, None, None, []
        target_is_output = not bool(start_port.get("is_output", False))
        target_ports = node_item._display_output_ports() if target_is_output else node_item._display_input_ports()
        compatible_ports = [
            port_info
            for port_info in target_ports
            if self._drag_ports_compatible(start_port, port_info)
        ]
        exact_port = hovered_port if self._drag_ports_compatible(start_port, hovered_port or {}) else None
        selected_port = exact_port or (compatible_ports[0] if compatible_ports else None)
        return node_item, hovered_port, selected_port, target_ports

    def _find_graph_item_at(self, scene_pos: QPointF) -> _NodeItem | _EdgeItem | _CommentFrameItem | None:
        for item in self.scene.items(
            scene_pos,
            Qt.ItemSelectionMode.IntersectsItemShape,
            Qt.SortOrder.DescendingOrder,
            self.view.transform(),
        ):
            if isinstance(item, (_NodeItem, _EdgeItem, _CommentFrameItem)):
                return item
        return None

    def _handle_inline_node_action_from_event(self, event) -> bool:
        if event.button() != Qt.MouseButton.LeftButton:
            return False
        scene_pos = self._scene_pos_from_event(event)
        item = self._find_node_item_at(scene_pos)
        if not isinstance(item, _NodeItem):
            return False
        if not item.hit_test_settings_button(item.mapFromScene(scene_pos)):
            return False
        logger.debug(
            "inline settings click node=%s title=%s scene_pos=(%.1f, %.1f) global_pos=(%d, %d)",
            str(item.node.id or ""),
            str(item.node.title or ""),
            float(scene_pos.x()),
            float(scene_pos.y()),
            int(event.globalPosition().x()),
            int(event.globalPosition().y()),
        )
        self.scene.clearSelection()
        item.setSelected(True)
        self.nodeSettingsRequested.emit(str(item.node.id or ""))
        event.accept()
        return True

    def _begin_move_tracking_from_event(self, event) -> None:
        if (
            event.button() != Qt.MouseButton.LeftButton
            or self._drag_connection is not None
            or self._resize_frame_drag is not None
        ):
            self._move_tracking = None
            return
        scene_pos = self._scene_pos_from_event(event)
        item = self._find_node_item_at(scene_pos)
        if item is None:
            item = self._find_comment_frame_item_at(scene_pos)
        if not isinstance(item, (_NodeItem, _CommentFrameItem)):
            self._move_tracking = None
            return
        tracked_items = [
            selected_item
            for selected_item in self._safe_selected_items()
            if isinstance(selected_item, (_NodeItem, _CommentFrameItem))
        ]
        if item not in tracked_items:
            tracked_items = [item]
        move_tracking: Dict[str, tuple[str, tuple[float, float]]] = {}
        for tracked_item in tracked_items:
            if isinstance(tracked_item, _NodeItem):
                move_tracking[f"node:{str(tracked_item.node.id or '')}"] = (
                    "node",
                    (
                        float(tracked_item.node.position[0]),
                        float(tracked_item.node.position[1]),
                    ),
                )
            elif isinstance(tracked_item, _CommentFrameItem):
                move_tracking[f"frame:{str(tracked_item.frame.id or '')}"] = (
                    "frame",
                    (
                        float(tracked_item.frame.position[0]),
                        float(tracked_item.frame.position[1]),
                    ),
                )
        self._move_tracking = move_tracking

    def _finish_move_tracking_from_event(self, event) -> None:
        del event
        if not self._move_tracking:
            self._move_tracking = None
            return
        changed_node_ids: list[str] = []
        changed_frame_ids: list[str] = []
        frame_by_id = {
            str(frame.id or ""): frame
            for frame in get_comment_frames(self._graph_spec)
        }
        for item_key, tracking_info in self._move_tracking.items():
            item_kind, before = tracking_info
            _, _, item_id = str(item_key or "").partition(":")
            if item_kind == "node":
                node = next(
                    (item for item in (self._graph_spec.nodes or []) if str(item.id or "") == item_id),
                    None,
                )
                if node is None:
                    continue
                after = (float(node.position[0]), float(node.position[1]))
                if after != before:
                    changed_node_ids.append(item_id)
            elif item_kind == "frame":
                frame = frame_by_id.get(item_id)
                if frame is None:
                    continue
                after = (float(frame.position[0]), float(frame.position[1]))
                if after != before:
                    changed_frame_ids.append(item_id)
        if changed_node_ids:
            self._settle_node_positions(changed_node_ids, changed_frame_ids)
        self._move_tracking = None
        if changed_node_ids:
            self.nodeMoveCommitted.emit(changed_node_ids)
        if changed_frame_ids:
            self.commentFrameMoveCommitted.emit(changed_frame_ids)
        if changed_node_ids or changed_frame_ids:
            self.changed.emit()

    def _settle_node_positions(self, node_ids, frame_ids=()) -> None:
        """Settle one gesture before its existing history/commit notification."""
        moving = [self._node_items[node_id] for node_id in node_ids
                  if node_id in self._node_items and not self._node_items[node_id].is_locked()]
        if not moving:
            return
        frames = [self._comment_frame_items[frame_id] for frame_id in frame_ids
                  if frame_id in self._comment_frame_items and not self._comment_frame_items[frame_id].is_locked()]
        all_moving = [*moving, *frames]
        bounds = [item.sceneBoundingRect() for item in all_moving]
        dx, dy = nearest_free_translation(
            [item.sceneBoundingRect() for item in moving],
            [item.sceneBoundingRect() for item in self._node_items.values() if item not in moving],
            minimum_translation=(max(8.0 - rect.left() for rect in bounds),
                                 max(8.0 - rect.top() for rect in bounds)),
            grid=float(self._grid_size) if self._snap_to_grid else 0.0,
        )
        if dx == 0.0 and dy == 0.0:
            return
        self._settling_nodes = True
        self._updating_scene = True
        try:
            for item in all_moving:
                item.setPos(item.pos() + QPointF(dx, dy))
                position = (float(item.pos().x()), float(item.pos().y()))
                if isinstance(item, _NodeItem):
                    item.node.position = position
                else:
                    item.frame.position = position
                    update_comment_frame(self._graph_spec, item.frame.id, position=position)
        finally:
            self._updating_scene = False
            self._settling_nodes = False
        self._refresh_edges()

    def node_layout_rects(self, spec: GraphSpec) -> dict[str, QRectF]:
        """Measure a candidate without publishing it or rebuilding the scene."""
        rectangles = {}
        for node in spec.nodes:
            item = self._node_items.get(node.id)
            if item is not None:
                size = item.boundingRect().size()
            else:
                measuring_item = _NodeItem(node, lambda *_: None, self)
                measuring_item.setParent(self)
                try:
                    size = measuring_item.boundingRect().size()
                finally:
                    measuring_item.deleteLater()
            rectangles[node.id] = QRectF(QPointF(*node.position), size)
        return rectangles

    def place_new_fragment(self, spec: GraphSpec, node_ids, frame_ids=()) -> None:
        """Place new identities as a rigid fragment before its first commit.

        Copied lock flags take effect at the published position. Existing locked
        nodes/frames can never enter this initial-placement operation.
        """
        new_ids = set(node_ids) - self._node_items.keys()
        new_frames = set(frame_ids) - self._comment_frame_items.keys()
        rectangles = self.node_layout_rects(spec)
        moving = [rect for key, rect in rectangles.items() if key in new_ids]
        frames = [frame for frame in get_comment_frames(spec) if frame.id in new_frames]
        bounds = moving + [QRectF(*frame.position, *frame.size) for frame in frames]
        if not bounds:
            return
        minimum = (max(8.0 - rect.left() for rect in bounds), max(8.0 - rect.top() for rect in bounds))
        delta = nearest_free_translation(
            moving, [rect for key, rect in rectangles.items() if key not in new_ids],
            minimum_translation=minimum,
            grid=float(self._grid_size) if self._snap_to_grid else 0.0,
        ) if moving else (max(0.0, minimum[0]), max(0.0, minimum[1]))
        for node in spec.nodes:
            if node.id in new_ids:
                node.position = (node.position[0] + delta[0], node.position[1] + delta[1])
        for frame in frames:
            update_comment_frame(spec, frame.id, position=(frame.position[0] + delta[0], frame.position[1] + delta[1]))

    def arrange_node_positions(self, spec: GraphSpec, node_ids, *, alignment=None, distribution=None) -> None:
        """Prepare exact alignment/equal gaps, leaving all obstacles stationary."""
        rectangles = self.node_layout_rects(spec)
        selected_ids = set(node_ids)
        selected = {key: rect for key, rect in rectangles.items() if key in selected_ids}
        if alignment is not None:
            positions = aligned_node_positions(selected, alignment)
            free_axis = "y" if alignment in {"left", "center_x"} else "x"
        else:
            positions = distributed_node_positions(selected, distribution)
            free_axis = "y" if distribution == "x" else "x"
        moving = [QRectF(QPointF(*positions[key]), rect.size()) for key, rect in selected.items()]
        dx, dy = nearest_free_translation(
            moving, [rect for key, rect in rectangles.items() if key not in selected], axis=free_axis,
        )
        for node in spec.nodes:
            if node.id in positions:
                x, y = positions[node.id]
                node.position = (x + dx, y + dy)

    def _connected_edges_for_port(self, node_id: str, port_key: str, *, is_output: bool) -> list[GraphEdgeSpec]:
        normalized_node_id = str(node_id or "").strip()
        normalized_port_key = str(port_key or "").strip()
        result: list[GraphEdgeSpec] = []
        for edge in (self._graph_spec.edges or []):
            if not bool(getattr(edge, "enabled", True)):
                continue
            if is_output:
                if (
                    str(edge.source_node_id or "") == normalized_node_id
                    and str(edge.source_port_key or "") == normalized_port_key
                ):
                    result.append(edge)
            else:
                if (
                    str(edge.target_node_id or "") == normalized_node_id
                    and str(edge.target_port_key or "") == normalized_port_key
                ):
                    result.append(edge)
        return result

    def _connected_edges_for_port_keys(
        self,
        node_id: str,
        port_keys: list[str] | set[str] | tuple[str, ...],
        *,
        is_output: bool,
    ) -> list[GraphEdgeSpec]:
        normalized_keys = {
            str(port_key or "").strip()
            for port_key in (port_keys or ())
            if str(port_key or "").strip()
        }
        if not normalized_keys:
            return []
        result: list[GraphEdgeSpec] = []
        seen_edge_ids: set[str] = set()
        for port_key in normalized_keys:
            for edge in self._connected_edges_for_port(node_id, port_key, is_output=is_output):
                edge_id = str(getattr(edge, "id", "") or "")
                if edge_id and edge_id in seen_edge_ids:
                    continue
                if edge_id:
                    seen_edge_ids.add(edge_id)
                result.append(edge)
        return result

    def _connected_edges_for_port_info(self, node_id: str, port_info: dict[str, Any]) -> list[GraphEdgeSpec]:
        return self._connected_edges_for_port_keys(
            node_id,
            list(port_info.get("match_keys") or [str(port_info.get("key") or "")]),
            is_output=bool(port_info.get("is_output", False)),
        )

    def _has_active_connection_drag(self) -> bool:
        return self._drag_connection is not None

    def has_active_interaction(self) -> bool:
        return bool(
            self._drag_connection is not None
            or self._resize_node_drag is not None
            or self._resize_frame_drag is not None
            or self._move_tracking
        )

    def _begin_node_resize_from_event(self, event) -> bool:
        if event.button() != Qt.MouseButton.LeftButton or self._drag_connection is not None:
            return False
        scene_pos = self._scene_pos_from_event(event)
        item = self._find_node_resize_hit(scene_pos)
        if item is None:
            return False
        self.scene.clearSelection()
        item.setSelected(True)
        self._resize_node_drag = {
            "node_id": str(item.node.id or ""),
            "item": item,
            "scene_start": QPointF(scene_pos),
            "start_size": (float(item.width), float(item.total_height)),
        }
        self.view.setDragMode(QGraphicsView.DragMode.NoDrag)
        self.view.viewport().setCursor(Qt.CursorShape.SizeFDiagCursor)
        self.selectionChanged.emit(self.get_selected_node_id() or self.get_selected_comment_frame_id())
        event.accept()
        return True

    def _apply_node_resize(self, scene_pos: QPointF) -> bool:
        if not self._resize_node_drag:
            return False
        item = self._resize_node_drag.get("item")
        if not isinstance(item, _NodeItem):
            return False
        scene_start = self._resize_node_drag.get("scene_start")
        start_size = self._resize_node_drag.get("start_size") or (item.width, item.total_height)
        if not isinstance(scene_start, QPointF):
            scene_start = QPointF()
        delta = scene_pos - scene_start
        width = float(start_size[0]) + float(delta.x())
        height = float(start_size[1]) + float(delta.y())
        min_width, max_width, min_height, max_height = item._size_bounds()
        scene_rect = self.scene.sceneRect()
        if scene_rect.isValid():
            node_pos = item.pos()
            max_width = min(max_width, max(scene_rect.right() - float(node_pos.x()) - 8.0, min_width))
            max_height = min(max_height, max(scene_rect.bottom() - float(node_pos.y()) - 8.0, min_height))
        width = min(max(width, min_width), max_width)
        height = min(max(height, min_height), max_height)
        if bool(self._snap_to_grid):
            grid = max(int(self._grid_size or 20), 8)
            width = round(width / grid) * grid
            height = round(height / grid) * grid
            width = min(max(width, min_width), max_width)
            height = min(max(height, min_height), max_height)
        item.set_size(width, height)
        self.scene.setSceneRect(self._workspace_rect())
        self._refresh_edges()
        self._update_minimap()
        return True

    def _update_node_resize_from_event(self, event) -> bool:
        if self._resize_node_drag is not None:
            self._apply_node_resize(self._scene_pos_from_event(event))
            event.accept()
            return True
        return False

    def _finish_node_resize_from_event(self, event) -> bool:
        if self._resize_node_drag is None:
            return False
        changed_node_ids: list[str] = []
        item = self._resize_node_drag.get("item")
        start_size = self._resize_node_drag.get("start_size") or ()
        node_id = str(self._resize_node_drag.get("node_id") or "")
        if isinstance(item, _NodeItem):
            end_size = (float(item.width), float(item.total_height))
            if tuple(float(value) for value in start_size[:2]) != end_size:
                changed_node_ids.append(node_id)
        self._resize_node_drag = None
        self.view.setDragMode(self.view._default_drag_mode)
        self.view.viewport().setCursor(Qt.CursorShape.ArrowCursor)
        if changed_node_ids:
            self._settle_node_positions(changed_node_ids)
            self.nodeResizeCommitted.emit(changed_node_ids)
            self.changed.emit()
        event.accept()
        return True

    def _begin_comment_frame_resize_from_event(self, event) -> bool:
        if event.button() != Qt.MouseButton.LeftButton or self._drag_connection is not None:
            return False
        scene_pos = self._scene_pos_from_event(event)
        item = self._find_comment_frame_resize_hit(scene_pos)
        if item is None:
            return False
        self.scene.clearSelection()
        item.setSelected(True)
        self._resize_frame_drag = {
            "frame_id": str(item.frame.id or ""),
            "item": item,
            "scene_start": QPointF(scene_pos),
            "start_size": (float(item.frame.size[0]), float(item.frame.size[1])),
            "start_pos": (float(item.frame.position[0]), float(item.frame.position[1])),
        }
        self.view.setDragMode(QGraphicsView.DragMode.NoDrag)
        self.view.viewport().setCursor(Qt.CursorShape.SizeFDiagCursor)
        self.selectionChanged.emit(self.get_selected_node_id() or self.get_selected_comment_frame_id())
        event.accept()
        return True

    def _apply_comment_frame_resize(self, scene_pos: QPointF) -> bool:
        if not self._resize_frame_drag:
            return False
        item = self._resize_frame_drag.get("item")
        if not isinstance(item, _CommentFrameItem):
            return False
        frame_id = str(self._resize_frame_drag.get("frame_id") or "")
        start_scene = self._resize_frame_drag.get("scene_start")
        start_size = self._resize_frame_drag.get("start_size") or (item.width, item.height)
        start_pos = self._resize_frame_drag.get("start_pos") or (float(item.frame.position[0]), float(item.frame.position[1]))
        if not isinstance(start_scene, QPointF):
            start_scene = QPointF()
        delta = scene_pos - start_scene
        width = float(start_size[0]) + float(delta.x())
        height = float(start_size[1]) + float(delta.y())
        scene_rect = self.scene.sceneRect()
        if scene_rect.isValid():
            max_width = max(
                _CommentFrameItem.min_width,
                float(scene_rect.right()) - float(start_pos[0]) - 8.0,
            )
            max_height = max(
                _CommentFrameItem.min_height,
                float(scene_rect.bottom()) - float(start_pos[1]) - 8.0,
            )
            width = min(width, max_width)
            height = min(height, max_height)
        width = max(width, _CommentFrameItem.min_width)
        height = max(height, _CommentFrameItem.min_height)
        if bool(self._snap_to_grid):
            grid = max(int(self._grid_size or 20), 8)
            width = round(width / grid) * grid
            height = round(height / grid) * grid
            width = max(width, _CommentFrameItem.min_width)
            height = max(height, _CommentFrameItem.min_height)
        item.set_size(width, height)
        update_comment_frame(
            self._graph_spec,
            frame_id,
            size=(float(width), float(height)),
        )
        self.scene.setSceneRect(self._workspace_rect())
        self._update_minimap()
        return True

    def _update_comment_frame_resize_from_event(self, event) -> bool:
        if self._resize_frame_drag is not None:
            self._apply_comment_frame_resize(self._scene_pos_from_event(event))
            event.accept()
            return True
        return False

    def _finish_comment_frame_resize_from_event(self, event) -> bool:
        if self._resize_frame_drag is None:
            return False
        changed_frame_ids: list[str] = []
        item = self._resize_frame_drag.get("item")
        start_size = self._resize_frame_drag.get("start_size") or ()
        frame_id = str(self._resize_frame_drag.get("frame_id") or "")
        if isinstance(item, _CommentFrameItem):
            end_size = (float(item.frame.size[0]), float(item.frame.size[1]))
            if tuple(float(value) for value in start_size[:2]) != end_size:
                changed_frame_ids.append(frame_id)
        self._resize_frame_drag = None
        self.view.setDragMode(self.view._default_drag_mode)
        self.view.viewport().setCursor(Qt.CursorShape.ArrowCursor)
        if changed_frame_ids:
            self.commentFrameResizeCommitted.emit(changed_frame_ids)
            self.changed.emit()
        event.accept()
        return True

    def _clear_port_highlights(self) -> None:
        for item in self._node_items.values():
            item.clear_port_highlights()

    def _connection_preview_color(self, kind: str, mode: str) -> QColor:
        normalized_mode = str(mode or "").strip()
        if normalized_mode == "invalid":
            return QColor(235, 110, 110)
        if normalized_mode == "warn":
            return QColor(255, 196, 94)
        if normalized_mode == "valid":
            return QColor(95, 214, 133)
        if normalized_mode == "detach":
            return QColor(255, 196, 94)
        return payload_kind_color(kind)

    def _show_drag_hover_tooltip(self, global_pos) -> None:
        tooltip = str(self._drag_hover_tooltip or "").strip()
        if tooltip:
            QToolTip.showText(global_pos, plain_tooltip_html(tooltip), self.view)
        else:
            QToolTip.hideText()

    def _build_drag_preview_tooltip(
        self,
        *,
        request: tuple[str, str, str, str] | None,
        impact,
        invalid_reason: str = "",
        drag_mode: str = "",
    ) -> str:
        if request is None:
            if str(drag_mode or "").strip() == "detach":
                if invalid_reason:
                    return invalid_reason
                return QCoreApplication.translate('CVMethodGraphView', "Отпустите на пустом месте, чтобы удалить это соединение.")
            return str(invalid_reason or "").strip()

        source_node_id, source_port_key, target_node_id, target_port_key = request
        source_item = self._node_items.get(str(source_node_id or ""))
        target_item = self._node_items.get(str(target_node_id or ""))
        source_title = getattr(getattr(source_item, "node", None), "title", source_node_id) or source_node_id
        target_title = getattr(getattr(target_item, "node", None), "title", target_node_id) or target_node_id
        lines = [
            QCoreApplication.translate('CVMethodGraphView', "Перетащите, чтобы соединить {source}:{source_port} -> {target}:{target_port}").format(
                source=source_title,
                source_port=source_port_key,
                target=target_title,
                target_port=target_port_key,
            ),
        ]
        if impact is None or not bool(getattr(impact, "ok", True)):
            return "\n".join(lines)
        warnings = list(getattr(impact, "warnings", ()) or ())
        notes = list(getattr(impact, "notes", ()) or ())
        if warnings:
            lines.append("")
            lines.append(QCoreApplication.translate('CVMethodGraphView', "Семантические предупреждения:"))
            lines.extend(QCoreApplication.translate('CVMethodGraphView', "- {item}").format(item=item) for item in warnings[:3])
            if len(warnings) > 3:
                lines.append(QCoreApplication.translate('CVMethodGraphView', "- ... и ещё {count}").format(count=len(warnings) - 3))
        elif notes:
            lines.append("")
            lines.append(QCoreApplication.translate('CVMethodGraphView', "Семантические заметки:"))
            lines.extend(QCoreApplication.translate('CVMethodGraphView', "- {item}").format(item=item) for item in notes[:2])
            if len(notes) > 2:
                lines.append(QCoreApplication.translate('CVMethodGraphView', "- ... и ещё {count}").format(count=len(notes) - 2))
        return "\n".join(lines)

    def _apply_drag_preview(self, scene_pos: QPointF) -> None:
        if not self._drag_connection or self._drag_edge_item is None:
            return
        self._clear_port_highlights()
        self._drag_hover_tooltip = ""
        start_item = self._drag_connection.get("request_node_item")
        start_port = dict(self._drag_connection.get("request_port") or {})
        drag_mode = str(self._drag_connection.get("mode") or "new")
        if isinstance(start_item, _NodeItem):
            start_item.set_port_highlight(
                str(start_port.get("key") or ""),
                str(start_port.get("direction") or ""),
                "source",
            )
        preview_mode = "detach" if drag_mode == "detach" else ""
        request = None
        impact = None
        invalid_reason = ""
        target_item, hovered_port, target_port, target_ports = self._resolve_drag_target_port(scene_pos, start_port)
        if isinstance(target_item, _NodeItem):
            target_is_locked = target_item.is_locked()
            start_node_id = str(getattr(start_item, "node", None).id if isinstance(start_item, _NodeItem) else "")
            target_node_id = str(target_item.node.id or "")
            same_node = bool(start_node_id and start_node_id == target_node_id)
            locked_block = bool((isinstance(start_item, _NodeItem) and start_item.is_locked()) or target_is_locked)
            if locked_block:
                invalid_reason = QCoreApplication.translate('CVMethodGraphView', "Заблокированные узлы нельзя переподключать.")
                preview_mode = "invalid"
                target_port = None
            elif same_node:
                invalid_reason = QCoreApplication.translate('CVMethodGraphView', "Узел не может соединяться сам с собой.")
                preview_mode = "invalid"
                target_port = None
            elif target_port is None:
                expected_side = "input" if bool(start_port.get("is_output", False)) else "output"
                invalid_reason = QCoreApplication.translate('CVMethodGraphView', "Для этого соединения нет поддерживаемых {side} портов.").format(
                    side=QCoreApplication.translate('CVMethodGraphView', "входных") if expected_side == "input" else QCoreApplication.translate('CVMethodGraphView', "выходных")
                )
                preview_mode = "invalid"
            else:
                exact_match = bool(
                    hovered_port is not None
                    and str(hovered_port.get("key") or "") == str(target_port.get("key") or "")
                    and str(hovered_port.get("direction") or "") == str(target_port.get("direction") or "")
                    and str(hovered_port.get("kind") or "") == str(target_port.get("kind") or "")
                )
                request = self._normalize_connection_request(
                    start_item,
                    start_port,
                    target_item,
                    target_port,
                )
                preview_mode = "valid" if exact_match else "warn"
                if request is None:
                    invalid_reason = QCoreApplication.translate('CVMethodGraphView', "Это соединение недопустимо.")
                    preview_mode = "invalid"
                else:
                    previewer = getattr(self._controller, "_preview_connection_drag_impact", None)
                    if callable(previewer):
                        try:
                            impact = previewer(
                                request[0],
                                request[1],
                                request[2],
                                request[3],
                                edge_id=str(self._drag_connection.get("edge_id") or ""),
                                reconnect=bool(drag_mode == "detach"),
                            )
                        except Exception as exc:
                            logger.debug(
                                "method_graph_view: connection impact preview failed target_node_id=%s",
                                target_node_id,
                                exc_info=exc,
                            )
                            impact = None
                    if impact is not None and bool(getattr(impact, "has_semantic_changes", False)):
                        preview_mode = "warn"
                logger.debug(
                    "drag preview target node_id=%s hovered_port=%s selected_port=%s exact=%s mode=%s",
                    target_node_id,
                    hovered_port.get("key") if hovered_port else "",
                    target_port.get("key") if target_port else "",
                    exact_match if target_port is not None else False,
                    preview_mode,
                )
            target_side_direction = "input" if bool(start_port.get("is_output", False)) else "output"
            compatible_ports = {
                str(port_info.get("key") or "")
                for port_info in target_ports
                if self._drag_ports_compatible(start_port, port_info)
            }
            selected_port_key = str(target_port.get("key") or "") if target_port is not None else ""
            for port_info in target_ports:
                port_key = str(port_info.get("key") or "")
                if str(port_info.get("direction") or "") != target_side_direction:
                    continue
                if port_key == selected_port_key and target_port is not None:
                    target_item.set_port_highlight(
                        port_key,
                        target_side_direction,
                        preview_mode,
                    )
                elif port_key in compatible_ports:
                    target_item.set_port_highlight(port_key, target_side_direction, "valid")
                else:
                    target_item.set_port_highlight(port_key, target_side_direction, "dim")
        elif drag_mode == "detach":
            self._drag_hover_tooltip = QCoreApplication.translate('CVMethodGraphView', "Отпустите на пустом месте, чтобы удалить это соединение.")
        self._drag_hover_tooltip = self._build_drag_preview_tooltip(
            request=request,
            impact=impact,
            invalid_reason=invalid_reason,
            drag_mode=drag_mode,
        )
        color = self._connection_preview_color(str(start_port.get("kind") or ""), preview_mode)
        drag_end = scene_pos
        if isinstance(target_item, _NodeItem) and target_port is not None:
            drag_end = target_item.mapToScene(
                target_item.port_anchor(
                    str(target_port.get("key") or ""),
                    is_output=bool(target_port.get("is_output", False)),
                )
            )
        self._drag_edge_item.set_preview(
            self._drag_connection.get("scene_start", QPointF()),
            drag_end,
            start_is_output=bool(start_port.get("is_output", False)),
            color=color,
        )

    def _normalize_connection_request(
        self,
        start_item: _NodeItem,
        start_port: dict[str, Any],
        target_item: _NodeItem,
        target_port: dict[str, Any],
    ) -> tuple[str, str, str, str] | None:
        if start_item.is_locked() or target_item.is_locked():
            return None
        if str(start_item.node.id or "") == str(target_item.node.id or ""):
            return None
        start_direction = str(start_port.get("direction") or "")
        target_direction = str(target_port.get("direction") or "")
        if start_direction == target_direction:
            return None
        if str(start_port.get("kind") or "") != str(target_port.get("kind") or ""):
            return None
        if bool(start_port.get("is_output", False)):
            return (
                str(start_item.node.id or ""),
                str(start_port.get("key") or ""),
                str(target_item.node.id or ""),
                str(target_port.get("key") or ""),
            )
        return (
            str(target_item.node.id or ""),
            str(target_port.get("key") or ""),
            str(start_item.node.id or ""),
            str(start_port.get("key") or ""),
        )

    def _cancel_connection_drag(self) -> None:
        self._drag_connection = None
        self._drag_hover_tooltip = ""
        if self._drag_edge_item is not None:
            try:
                self.scene.removeItem(self._drag_edge_item)
            except Exception as exc:
                logger.debug("method_graph_view: failed to remove drag edge preview item", exc_info=exc)
            self._drag_edge_item = None
        self._clear_port_highlights()
        QToolTip.hideText()
        self.view.setDragMode(self.view._default_drag_mode)
        self.view.viewport().update()

    def _begin_connection_drag_from_event(self, event) -> bool:
        if event.button() != Qt.MouseButton.LeftButton:
            return False
        scene_pos = self._scene_pos_from_event(event)
        hit = self._find_port_hit(scene_pos)
        if hit is None:
            return False
        node_item, port_info = hit
        if node_item.is_locked():
            return False
        self._cancel_connection_drag()
        self.scene.clearSelection()
        node_item.setSelected(True)
        connected_edges = self._connected_edges_for_port_info(
            str(node_item.node.id or ""),
            port_info,
        )
        drag_mode = "new"
        request_node_item = node_item
        request_port = dict(port_info)
        scene_start = node_item.mapToScene(
            node_item.port_anchor(
                str(port_info.get("key") or ""),
                is_output=bool(port_info.get("is_output", False)),
            )
        )
        existing_edge_id = ""
        if not bool(port_info.get("is_output", False)) and connected_edges:
            edge = connected_edges[0]
            fixed_node_item = self._node_items.get(str(edge.source_node_id or ""))
            if fixed_node_item is not None:
                if fixed_node_item.is_locked():
                    return False
                _source_port_index, source_port_info = fixed_node_item._find_display_port(
                    str(edge.source_port_key or ""),
                    is_output=True,
                )
                drag_mode = "detach"
                request_node_item = fixed_node_item
                request_port = {
                    "direction": "output",
                    "is_output": True,
                    "key": str(edge.source_port_key or ""),
                    "kind": str((source_port_info or {}).get("kind") or port_info.get("kind") or ""),
                    "optional": False,
                }
                scene_start = fixed_node_item.mapToScene(
                    fixed_node_item.port_anchor(str(edge.source_port_key or ""), is_output=True)
                )
                existing_edge_id = str(edge.id or "")
        elif bool(port_info.get("is_output", False)) and len(connected_edges) == 1:
            edge = connected_edges[0]
            fixed_node_item = self._node_items.get(str(edge.target_node_id or ""))
            if fixed_node_item is not None:
                if fixed_node_item.is_locked():
                    return False
                _target_port_index, target_port_info = fixed_node_item._find_display_port(
                    str(edge.target_port_key or ""),
                    is_output=False,
                )
                drag_mode = "detach"
                request_node_item = fixed_node_item
                request_port = {
                    "direction": "input",
                    "is_output": False,
                    "key": str(edge.target_port_key or ""),
                    "kind": str((target_port_info or {}).get("kind") or port_info.get("kind") or ""),
                    "optional": False,
                }
                scene_start = fixed_node_item.mapToScene(
                    fixed_node_item.port_anchor(str(edge.target_port_key or ""), is_output=False)
                )
                existing_edge_id = str(edge.id or "")
        elif bool(port_info.get("is_output", False)) and len(connected_edges) > 1:
            chooser = getattr(self._controller, "_choose_detach_edge_for_output", None)
            selected_edge_id = ""
            if callable(chooser):
                selected_edge_id = str(
                    chooser(
                        str(node_item.node.id or ""),
                        str(port_info.get("key") or ""),
                        list(connected_edges),
                        event.globalPosition().toPoint(),
                    )
                    or ""
                ).strip()
            if selected_edge_id == "__new__":
                selected_edge_id = ""
            elif not selected_edge_id:
                event.accept()
                return True
            else:
                drag_mode = "detach"
                existing_edge_id = selected_edge_id
        self._drag_connection = {
            "mode": drag_mode,
            "node_item": node_item,
            "port": dict(port_info),
            "request_node_item": request_node_item,
            "request_port": request_port,
            "scene_start": scene_start,
            "edge_id": existing_edge_id,
        }
        self._drag_edge_item = _DragEdgeItem()
        self.scene.addItem(self._drag_edge_item)
        self.view.setDragMode(QGraphicsView.DragMode.NoDrag)
        self._apply_drag_preview(scene_pos)
        self._show_drag_hover_tooltip(event.globalPosition().toPoint())
        self.selectionChanged.emit(self.get_selected_node_id() or self.get_selected_comment_frame_id())
        event.accept()
        return True

    def _update_connection_drag_from_event(self, event) -> bool:
        if self._drag_connection is None or self._drag_edge_item is None:
            return False
        self._apply_drag_preview(self._scene_pos_from_event(event))
        self._show_drag_hover_tooltip(event.globalPosition().toPoint())
        event.accept()
        return True

    def _finish_connection_drag_from_event(self, event) -> bool:
        if self._drag_connection is None:
            return False
        scene_pos = self._scene_pos_from_event(event)
        drag_mode = str(self._drag_connection.get("mode") or "new")
        start_item = self._drag_connection.get("request_node_item")
        start_port = dict(self._drag_connection.get("request_port") or {})
        original_port = dict(self._drag_connection.get("port") or {})
        original_node_item = self._drag_connection.get("node_item")
        edge_id = str(self._drag_connection.get("edge_id") or "")
        target_item, hovered_port, target_port, _ = self._resolve_drag_target_port(scene_pos, start_port)
        request = None
        if isinstance(start_item, _NodeItem) and isinstance(target_item, _NodeItem) and target_port is not None:
            request = self._normalize_connection_request(
                start_item,
                start_port,
                target_item,
                target_port,
            )
            if (
                drag_mode == "detach"
                and isinstance(original_node_item, _NodeItem)
                and str(target_item.node.id or "") == str(original_node_item.node.id or "")
                and str(target_port.get("key") or "") == str(original_port.get("key") or "")
                and str(target_port.get("direction") or "") == str(original_port.get("direction") or "")
            ):
                request = None
        logger.debug(
            "finish connection drag scene_pos=(%.1f, %.1f) target_node=%s hovered_port=%s target_port=%s request=%s mode=%s",
            float(scene_pos.x()),
            float(scene_pos.y()),
            str(target_item.node.id or "") if isinstance(target_item, _NodeItem) else "",
            str(hovered_port.get("key") or "") if hovered_port else "",
            str(target_port.get("key") or "") if target_port else "",
            "yes" if request is not None else "no",
            drag_mode,
        )
        self._cancel_connection_drag()
        if request is not None and drag_mode == "detach" and edge_id:
            self.connectionReconnectRequested.emit(edge_id, *request)
        elif request is not None:
            self.connectionRequested.emit(*request)
        elif drag_mode == "detach" and edge_id and target_item is None:
            self.connectionDetachRequested.emit(edge_id)
        event.accept()
        return True

    def _show_context_menu_from_event(self, event) -> bool:
        if self._drag_connection is not None:
            self._cancel_connection_drag()
        scene_pos = self._scene_pos_from_event(event)
        global_pos = event.globalPos()
        node_item = self._find_node_item_at(scene_pos)
        edge_item = None if node_item is not None else self._find_edge_item_at(scene_pos)
        frame_item = None if node_item is not None or edge_item is not None else self._find_comment_frame_item_at(scene_pos)
        selected_node_ids = self.get_selected_node_ids()
        selected_edge_ids = self.get_selected_edge_ids()
        selected_frame_ids = self.get_selected_comment_frame_ids()
        multi_selection_count = len(selected_node_ids) + len(selected_edge_ids) + len(selected_frame_ids)
        logger.debug(
            "context menu request scene_pos=(%.1f, %.1f) global_pos=(%d, %d) hit=%s selected_nodes=%d selected_edges=%d selected_frames=%d",
            float(scene_pos.x()),
            float(scene_pos.y()),
            int(global_pos.x()),
            int(global_pos.y()),
            self._describe_graph_item(node_item or edge_item or frame_item),
            len(selected_node_ids),
            len(selected_edge_ids),
            len(selected_frame_ids),
        )
        if isinstance(node_item, _NodeItem):
            node_id = str(node_item.node.id or "")
            if node_item.isSelected():
                logger.debug(
                    "context menu on selected node keeps current selection node_id=%s multi_selection=%s",
                    node_id,
                    multi_selection_count > 1,
                )
            else:
                logger.debug(
                    "context menu on unselected node selects node_id=%s and clears other selections",
                    node_id,
                )
                self.select_node(node_id)
            self.nodeContextMenuRequested.emit(str(node_item.node.id or ""), global_pos)
            event.accept()
            return True
        if isinstance(edge_item, _EdgeItem):
            edge_id = str(edge_item.edge.id or "")
            if not edge_item.isSelected():
                logger.debug("context menu on unselected edge selects edge_id=%s", edge_id)
                self.select_edge(edge_id)
            else:
                logger.debug(
                    "context menu on selected edge keeps current selection edge_id=%s multi_selection=%s",
                    edge_id,
                    multi_selection_count > 1,
                )
            self.edgeContextMenuRequested.emit(str(edge_item.edge.id or ""), global_pos)
            event.accept()
            return True
        if isinstance(frame_item, _CommentFrameItem):
            frame_id = str(frame_item.frame.id or "")
            if not frame_item.isSelected():
                logger.debug("context menu on unselected frame selects frame_id=%s", frame_id)
                self.select_comment_frame(frame_id)
            else:
                logger.debug(
                    "context menu on selected frame keeps current selection frame_id=%s multi_selection=%s",
                    frame_id,
                    multi_selection_count > 1,
                )
            self.commentFrameContextMenuRequested.emit(str(frame_item.frame.id or ""), global_pos)
            event.accept()
            return True
        self.scene.clearSelection()
        logger.debug(
            "context menu routed to canvas scene_pos=(%.1f, %.1f)",
            float(scene_pos.x()),
            float(scene_pos.y()),
        )
        self.canvasContextMenuRequested.emit(global_pos)
        event.accept()
        return True

    def _compatible_port_labels(self, node_item: _NodeItem, port_info: dict[str, Any]) -> list[str]:
        opposite_is_output = not bool(port_info.get("is_output", False))
        expected_kind = str(port_info.get("kind") or "")
        labels: list[str] = []
        for other_item in self._node_items.values():
            if str(other_item.node.id or "") == str(node_item.node.id or ""):
                continue
            ports = other_item._display_output_ports() if opposite_is_output else other_item._display_input_ports()
            for port in (ports or ()):
                if str(port.get("kind") or "") != expected_kind:
                    continue
                labels.append(
                    f"{other_item.node.title}:{str(port.get('display_name') or port.get('key') or '')}"
                )
        return labels

    def _draw_background_grid(self, painter: QPainter, rect: QRectF) -> None:
        if not self._snap_to_grid:
            return
        grid = max(int(self._grid_size or 20), 8)
        left = int(rect.left()) - (int(rect.left()) % grid)
        top = int(rect.top()) - (int(rect.top()) % grid)
        painter.save()
        grid_color = self.palette().color(QPalette.ColorRole.Text)
        grid_color.setAlpha(24)
        painter.setPen(QPen(grid_color, 1.0))
        x = left
        while x <= int(rect.right()):
            painter.drawLine(x, int(rect.top()), x, int(rect.bottom()))
            x += grid
        y = top
        while y <= int(rect.bottom()):
            painter.drawLine(int(rect.left()), y, int(rect.right()), y)
            y += grid
        painter.restore()

    def _build_port_tooltip(self, node_item: _NodeItem, port_info: dict[str, Any]) -> str:
        node_id = str(node_item.node.id or "")
        port_key = str(port_info.get("key") or "")
        direction = "output" if bool(port_info.get("is_output", False)) else "input"
        kind = str(port_info.get("kind") or "")
        connected_edges = self._connected_edges_for_port_info(node_id, port_info)
        lines = [
            QCoreApplication.translate('CVMethodGraphView', "Выходной порт") if direction == "output" else QCoreApplication.translate('CVMethodGraphView', "Входной порт"),
            QCoreApplication.translate('CVMethodGraphView', "- ключ: {key}").format(key=port_key),
            QCoreApplication.translate('CVMethodGraphView', "- тип: {kind}").format(kind=kind),
            QCoreApplication.translate('CVMethodGraphView', "- необязательный: {value}").format(value=bool(port_info.get("optional", False))),
            QCoreApplication.translate('CVMethodGraphView', "- соединений: {count}").format(count=len(connected_edges)),
            QCoreApplication.translate('CVMethodGraphView', "- заблокирован: {value}").format(value=node_item.is_locked()),
        ]
        if str(port_info.get("display_role") or "") == "collapsed_result":
            lines.append(
                QCoreApplication.translate('CVMethodGraphView', "- видимый режим результата: {mode}").format(
                    mode=str(port_info.get("display_mode_label") or "")
                )
            )
            lines.append(
                QCoreApplication.translate('CVMethodGraphView', "- фактический runtime-порт: {key}:{kind}").format(
                    key=port_key,
                    kind=kind,
                )
            )
        node_validation = dict(self._validation_node_map.get(node_id, {}) or {})
        available_inputs = {
            str(item) for item in (node_validation.get("available_inputs") or []) if str(item).strip()
        }
        required_inputs = {
            str(item) for item in (node_validation.get("required_inputs") or []) if str(item).strip()
        }
        optional_inputs = {
            str(item) for item in (node_validation.get("optional_inputs") or []) if str(item).strip()
        }
        stale_inputs = {
            str(item) for item in (node_validation.get("stale_inputs") or []) if str(item).strip()
        }
        invalidates = {
            str(item) for item in (node_validation.get("invalidates") or []) if str(item).strip()
        }
        adapter_suggestions = [
            str(item).strip()
            for item in (node_validation.get("adapter_suggestions") or [])
            if str(item).strip()
        ]
        filtered_suggestions = [
            item
            for item in adapter_suggestions
            if (
                kind and kind in item.lower()
            )
            or (kind == "image" and "image branch" in item.lower())
            or (kind == "mask" and "mask branch" in item.lower())
            or (kind == "contours" and "contours" in item.lower())
        ]
        if not filtered_suggestions:
            filtered_suggestions = list(adapter_suggestions)
        if not bool(port_info.get("is_output", False)):
            if kind in required_inputs:
                lines.append(QCoreApplication.translate('CVMethodGraphView', "- контракт: обязательный вход"))
            elif kind in optional_inputs:
                lines.append(QCoreApplication.translate('CVMethodGraphView', "- контракт: необязательный вход"))
            if kind in available_inputs:
                lines.append(QCoreApplication.translate('CVMethodGraphView', "- состояние графа: доступно во входящем потоке"))
            elif kind in required_inputs:
                lines.append(QCoreApplication.translate('CVMethodGraphView', "- состояние графа: сейчас недоступно во входящем потоке"))
        if not bool(port_info.get("is_output", False)) and port_key in set(node_validation.get("missing_input_keys") or []):
            lines.append(QCoreApplication.translate('CVMethodGraphView', "- состояние: отсутствует обязательный вход"))
        if not bool(port_info.get("is_output", False)) and kind in stale_inputs:
            lines.append(QCoreApplication.translate('CVMethodGraphView', "- семантический риск: этот вход может устареть относительно текущей ветки"))
        if bool(port_info.get("is_output", False)):
            if kind == "mask" and "contours" in invalidates:
                lines.append(QCoreApplication.translate('CVMethodGraphView', "- влияние вниз по потоку: старые contours устареют, пока их не пересчитают"))
            elif kind == "image":
                impacted = [item for item in ("mask", "contours", "detections", "elements", "text") if item in invalidates]
                if impacted:
                    lines.append(
                        QCoreApplication.translate('CVMethodGraphView', "- влияние вниз по потоку: пересчитайте ")
                        + ", ".join(impacted)
                        + QCoreApplication.translate('CVMethodGraphView', " после этой image-ветки")
                    )
        runtime_summaries = []
        for edge in connected_edges[:3]:
            entry = dict(self._runtime_edge_map.get(str(edge.id or ""), {}) or {})
            if entry:
                runtime_summaries.append(str(entry.get("summary") or entry.get("reason") or "").strip())
        if runtime_summaries:
            lines.append(QCoreApplication.translate('CVMethodGraphView', "- последний runtime:"))
            lines.extend(QCoreApplication.translate('CVMethodGraphView', "  {text}").format(text=text) for text in runtime_summaries if text)
        compatible = self._compatible_port_labels(node_item, port_info)
        if compatible:
            lines.append(QCoreApplication.translate('CVMethodGraphView', "- совместимых целей: {count}").format(count=len(compatible)))
            for label in compatible[:5]:
                lines.append(QCoreApplication.translate('CVMethodGraphView', "  {label}").format(label=label))
            if len(compatible) > 5:
                lines.append(QCoreApplication.translate('CVMethodGraphView', "  ... и ещё {count}").format(count=len(compatible) - 5))
        if filtered_suggestions:
            lines.append(QCoreApplication.translate('CVMethodGraphView', "- предложенные исправления:"))
            for suggestion in filtered_suggestions[:2]:
                lines.append(QCoreApplication.translate('CVMethodGraphView', "  {suggestion}").format(suggestion=suggestion))
            if len(filtered_suggestions) > 2:
                lines.append(QCoreApplication.translate('CVMethodGraphView', "  ... и ещё {count}").format(count=len(filtered_suggestions) - 2))
        return "\n".join(lines)

    def _update_port_hover_from_event(self, event) -> None:
        if self._drag_connection is not None or self._resize_frame_drag is not None:
            return
        scene_pos = self._scene_pos_from_event(event)
        if self._find_comment_frame_resize_hit(scene_pos) is not None:
            QToolTip.showText(
                event.globalPosition().toPoint(),
                plain_tooltip_html(
                    QCoreApplication.translate('CVMethodGraphView', "Перетащите, чтобы изменить размер этой группы/комментария")
                ),
                self.view,
            )
            return
        hit = self._find_port_hit(scene_pos)
        if hit is None:
            QToolTip.hideText()
            return
        node_item, port_info = hit
        tooltip = self._build_port_tooltip(node_item, port_info)
        QToolTip.showText(event.globalPosition().toPoint(), plain_tooltip_html(tooltip), self.view)

    def _update_hover_cursor_from_event(self, event) -> None:
        if self._resize_frame_drag is not None:
            self.view.viewport().setCursor(Qt.CursorShape.SizeFDiagCursor)
            return
        scene_pos = self._scene_pos_from_event(event)
        if self._find_node_resize_hit(scene_pos) is not None:
            self.view.viewport().setCursor(Qt.CursorShape.SizeFDiagCursor)
            return
        if self._find_comment_frame_resize_hit(scene_pos) is not None:
            self.view.viewport().setCursor(Qt.CursorShape.SizeFDiagCursor)
        else:
            self.view.viewport().setCursor(Qt.CursorShape.ArrowCursor)

    def _handle_double_click_from_event(self, event) -> bool:
        scene_pos = self._scene_pos_from_event(event)
        if self._find_graph_item_at(scene_pos) is not None:
            return False
        self.canvasQuickAddRequested.emit(scene_pos)
        event.accept()
        return True

    def _rebuild_scene(self) -> None:
        self._updating_scene = True
        try:
            self._cancel_connection_drag()
            blocker = QSignalBlocker(self.scene)
            try:
                self.scene.clear()
                self._comment_frame_items = {}
                self._node_items = {}
                self._edge_items = []

                for frame in get_comment_frames(self._graph_spec):
                    item = _CommentFrameItem(frame, self._on_comment_frame_moved, self)
                    item.setPos(QPointF(float(frame.position[0]), float(frame.position[1])))
                    self.scene.addItem(item)
                    self._comment_frame_items[str(frame.id or "")] = item

                for node in (self._graph_spec.nodes or []):
                    item = _NodeItem(node, self._on_node_moved, self)
                    item.setPos(QPointF(float(node.position[0]), float(node.position[1])))
                    self.scene.addItem(item)
                    self._node_items[node.id] = item

                for edge in (self._graph_spec.edges or []):
                    if not getattr(edge, "enabled", True):
                        continue
                    source_item = self._node_items.get(edge.source_node_id)
                    target_item = self._node_items.get(edge.target_node_id)
                    if source_item is None or target_item is None:
                        continue
                    edge_item = _EdgeItem(source_item, target_item, edge)
                    self.scene.addItem(edge_item)
                    self._edge_items.append(edge_item)

                self.scene.setSceneRect(self._workspace_rect())
                self._apply_runtime_trace()
            finally:
                del blocker
        finally:
            self._updating_scene = False

    def _refresh_edges(self) -> None:
        for edge_item in self._edge_items:
            edge_item.refresh_path()
        self.scene.setSceneRect(self._workspace_rect())
        self._update_minimap()

    def _apply_runtime_trace(self) -> None:
        for node_id, item in self._node_items.items():
            entry = dict(self._runtime_trace_map.get(str(node_id or ""), {}) or {})
            if self._has_runtime_snapshot and not entry:
                entry = {"inactive_runtime": True}
            item.set_runtime_entry(entry)
        for edge_item in self._edge_items:
            entry = dict(self._runtime_edge_map.get(str(edge_item.edge.id or ""), {}) or {})
            if self._has_runtime_snapshot and not entry:
                entry = {"inactive_runtime": True}
            edge_item.set_runtime_entry(entry)
        self._apply_validation_report()
        self._refresh_edges()

    def _apply_validation_report(self) -> None:
        for node_id, item in self._node_items.items():
            item.set_validation_entry(dict(self._validation_node_map.get(str(node_id or ""), {}) or {}))

    def _update_minimap(self) -> None:
        if not self._show_minimap:
            return
        try:
            self.minimap.viewport().update()
        except Exception as exc:
            logger.debug("method_graph_view: failed to refresh minimap viewport", exc_info=exc)

    def _layout_minimap(self) -> None:
        button_x = max(4, self.width() - self.minimap_toggle_button.width() - 12)
        bottom = self.height() - 28  # The child viewport can still have its old size here.
        self.minimap_toggle_button.move(button_x, max(4, bottom - self.minimap_toggle_button.height()))
        self.minimap.setVisible(self._show_minimap)
        if self._show_minimap:
            self.minimap.setGeometry(
                max(4, button_x - self._minimap_width - 8),
                max(4, bottom - self._minimap_height),
                self._minimap_width,
                self._minimap_height,
            )
            self.minimap.raise_()
            self._update_minimap()
        self.minimap_toggle_button.raise_()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._layout_minimap()

    def _on_node_moved(self, node_id: str, pos: QPointF) -> None:
        if self._updating_scene:
            return
        for node in (self._graph_spec.nodes or []):
            if str(node.id or "") == str(node_id or ""):
                node.position = (float(pos.x()), float(pos.y()))
                break
        self._refresh_edges()

    def _on_comment_frame_moved(self, frame_id: str, pos: QPointF) -> None:
        if self._updating_scene:
            return
        result = update_comment_frame(
            self._graph_spec,
            frame_id,
            position=(float(pos.x()), float(pos.y())),
        )
        if not result.ok:
            return
        self.scene.setSceneRect(self._workspace_rect())
        self._update_minimap()

    def _on_selection_changed(self) -> None:
        if self._updating_scene:
            return
        self.selectionChanged.emit(self.get_selected_node_id() or self.get_selected_comment_frame_id())
