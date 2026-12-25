from __future__ import annotations

import logging
import os
import json
from html import escape as html_escape
from urllib.parse import unquote

from PySide6.QtCore import (
    QBuffer,
    QByteArray,
    QCoreApplication,
    QEvent,
    QIODevice,
    QObject,
    Qt,
    QTimer,
    Signal,
    Slot,
)
from PySide6.QtGui import QGuiApplication, QImage
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget
from shiboken6 import isValid

from utils.webengine_privacy import install_webengine_geolocation_policy
from ui_common.palette import html_palette_tokens

from .project_graph import ProjectGraph, _svg_payload, render_project_graph_html
from .project_graph_layout import branch_node_ids

logger = logging.getLogger(__name__)
GRAPH_THUMBNAIL_PENDING = object()

try:
    from PySide6.QtWebEngineWidgets import QWebEngineView
    from PySide6.QtWebEngineCore import QWebEnginePage
    from PySide6.QtWebChannel import QWebChannel
except Exception:  # pragma: no cover - depends on runtime package split
    QWebEngineView = None
    QWebEnginePage = None
    logger.exception("QtWebEngine is unavailable; project graph web view disabled.")


class _GraphThumbnailBridge(QObject):
    def __init__(self, owner):
        super().__init__(owner)
        self._owner = owner

    @Slot(str)
    def request(self, payload: str) -> None:
        self._owner._request_thumbnails(payload)

    @Slot()
    def cancel(self) -> None:
        self._owner.cancel_thumbnail_requests()


class _GraphWebPage(QWebEnginePage if QWebEnginePage is not None else object):
    def __init__(self, parent, owner: "ProjectGraphView") -> None:
        super().__init__(parent)
        self._owner = owner
        install_webengine_geolocation_policy(
            self,
            surface="selector.project_graph",
            policy_logger=logger,
        )

    def acceptNavigationRequest(self, url, navigation_type, is_main_frame):
        if str(url.scheme()).lower() == "screph-edge":
            edge_id = unquote(str(url.path()).lstrip("/"))
            if edge_id:
                self._owner._emit_edge_selected(edge_id)
                if str(url.host()).lower() == "menu":
                    self._owner.menu_requested.emit(edge_id)
            return False
        if str(url.scheme()).lower() == "screph-node":
            action = str(url.host() or "select").strip().lower()
            node_id = unquote(str(url.path()).lstrip("/"))
            if node_id:
                if action == "visibility":
                    self._owner._emit_node_visibility_requested(node_id)
                elif action in ("toggle", "add"):
                    self._owner.node_picked.emit(node_id, action == "toggle")
                elif action == "menu":
                    self._owner.menu_requested.emit(node_id)
                else:
                    self._owner._emit_node_selected(node_id)
            return False
        return super().acceptNavigationRequest(url, navigation_type, is_main_frame)


class ProjectGraphView(QWidget):
    branch_changed = Signal(str)
    scope_changed = Signal()
    thumbnail_requests_cancelled = Signal()
    node_selected = Signal(str)
    edge_selected = Signal(str)
    node_visibility_requested = Signal(str)
    node_picked = Signal(str, bool)  # a click with Ctrl (True: in or out of the set) or Shift (in)
    menu_requested = Signal(str)  # a node or an edge

    def __init__(
        self,
        parent=None,
        *,
        title: str = "Screph project graph",
        empty_text: str = "Проект не выбран.",
        compact_nodes: bool = False,
        visibility_controls: bool = False,
    ) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._graph: ProjectGraph | None = None
        self._rendered_graph: ProjectGraph | None = None
        self._title = str(title or "Screph project graph")
        self._empty_text = str(empty_text or QCoreApplication.translate(
            "SelectorMessages",
            "Проект не выбран.",
        ))
        self._compact_nodes = bool(compact_nodes)
        self._visibility_controls = bool(visibility_controls)
        self._render_generation = 0
        self._has_graph_page = False
        self._page_ready = False
        self._graph_update_in_flight: int | None = None
        self._pending_scroll_restore: dict[str, int | float] | None = None
        self._selected_node_id: str | None = None
        self._selected_edge_id: str | None = None
        self._frame_markup_node_ids: tuple[str, ...] = ()
        self._chosen_node_ids: tuple[str, ...] = ()
        self._pending_focus_selection = False
        self._detail_options: dict[str, bool] = {}
        self._branch_root_id: str | None = None
        self._remembered_branch_root_id: str | None = None
        self._show_all = True   # a clip on the timeline shows all its frames until the user asks for a filter
        self._whole_before_branch = True
        self._branch_history: list[str | None] = []
        self._thumbnail_provider = None
        self._thumbnail_work = None
        self._thumbnail_results: dict[str, str] = {}
        self._thumbnail_invalidated: set[str] = set()
        self._thumbnail_retry_pending = False
        self._thumbnail_timer = QTimer(self)
        self._thumbnail_timer.setSingleShot(True)
        self._thumbnail_timer.timeout.connect(self._produce_thumbnails)
        if QWebEngineView is None or _web_graph_disabled():
            self._web = None
            self._fallback = QLabel(
                self.tr("QtWebEngine недоступен. Используйте вкладку дерева."),
                self,
            )
            self._fallback.setWordWrap(True)
            layout.addWidget(self._fallback)
        else:
            self._fallback = None
            self._web = QWebEngineView(self)
            self._web.setPage(_GraphWebPage(self._web, self))
            self._thumbnail_bridge = _GraphThumbnailBridge(self)
            self._channel = QWebChannel(self._web.page())
            self._channel.registerObject("graphThumbnails", self._thumbnail_bridge)
            self._web.page().setWebChannel(self._channel)
            self._web.loadFinished.connect(self._on_page_load_finished)
            layout.addWidget(self._web, 1)
            self.set_graph(None)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if (
            event.type() == QEvent.Type.PaletteChange
            and getattr(self, "_web", None) is not None
        ):
            self.set_graph(self._graph, force=True)

    def set_graph(self, graph: ProjectGraph | None, *, force: bool = False) -> None:
        if not force and graph == self._graph and self._has_graph_page:
            return
        self._graph = graph
        node_ids = {node.node_id for node in graph.nodes} if graph else set()
        previous_history = self._branch_history
        self._branch_history = [root for root in previous_history
                                if root is None or root in node_ids]
        if graph is None:
            self._branch_history.clear()
            self._set_scope(None, self._show_all, render=False)
        elif self._remembered_branch_root_id and self._remembered_branch_root_id not in node_ids:
            self._branch_history.clear()
            self._set_scope(None, self._show_all, render=False)
        if graph is None:
            self._graph_update_in_flight = None
            self._rendered_graph = None
            self._selected_node_id = None
            self._selected_edge_id = None
            self._pending_focus_selection = False
        else:
            if self._selected_node_id not in {node.node_id for node in graph.nodes}:
                self._selected_node_id = None
            if self._selected_edge_id not in {edge.edge_id for edge in graph.edges}:
                self._selected_edge_id = None
        if self._web is None:
            return
        self._render_generation += 1
        generation = self._render_generation
        if graph is None:
            self._has_graph_page = False
            self._page_ready = False
            self._pending_scroll_restore = None
            colors = html_palette_tokens(self.palette())
            self._web.setHtml(
                "<html><body style='font:13px Segoe UI;padding:12px;"
                f"background:{colors['base']};color:{colors['text']}'>"
                f"{html_escape(self._empty_text, quote=True)}</body></html>"
            )
            return
        if self._compact_nodes and self._has_graph_page and not force:
            # A loading page receives the latest projection after loadFinished.
            if self._page_ready:
                self._update_graph_in_place(graph, generation)
            return
        if self._page_ready:
            def _render_after_scroll_capture(scroll: object) -> None:
                self._load_graph_page(generation, scroll)

            self._web.page().runJavaScript(
                "JSON.stringify(getGraphViewport())",
                0,
                _render_after_scroll_capture,
            )
            return
        self._load_graph_page(generation, self._pending_scroll_restore)

    def _load_graph_page(self, generation: int, scroll: object) -> None:
        if not isValid(self) or self._web is None or generation != self._render_generation:
            return
        self._has_graph_page = True
        self._page_ready = False
        self._graph_update_in_flight = None
        self._rendered_graph = None
        self._pending_scroll_restore = self._normalize_scroll_position(scroll)
        # Qt encodes setHtml() as a data URL with a 2 MiB limit. Only load
        # the page shell here and send the graph through updateGraph.
        self._web.setHtml(
            render_project_graph_html(
                ProjectGraph((), ()),
                title=self._title,
                compact=self._compact_nodes,
                palette=self.palette(),
            )
        )

    def _update_graph_in_place(self, graph: ProjectGraph, generation: int) -> None:
        # Keep only the latest pending projection while Chromium renders one.
        # Qt callbacks cannot cancel JS that is already queued in the renderer.
        if self._graph_update_in_flight is not None:
            return
        self._graph_update_in_flight = generation
        payload = json.dumps(
            _svg_payload(
                graph,
                compact=self._compact_nodes,
                show_visibility_controls=self._visibility_controls,
                detail_options=self._detail_options,
                branch_root_id=self._branch_root_id,
            ),
            ensure_ascii=False,
        )
        scroll = self._pending_scroll_restore
        self._pending_scroll_restore = None
        restore_scroll = f"restoreGraphViewport({json.dumps(scroll)});" if scroll else ""

        def updated(ok: object) -> None:
            if not isValid(self) or self._web is None or self._graph_update_in_flight != generation:
                return
            self._graph_update_in_flight = None
            if generation != self._render_generation:
                if self._graph is not None and self._page_ready:
                    self._update_graph_in_place(self._graph, self._render_generation)
                return
            # Integer completion tokens survive all supported PySide bindings.
            if ok != 1:
                logger.error("ProjectGraphView: failed to render graph (%d nodes).", len(graph.nodes))
                return
            self._rendered_graph = graph
            self._apply_pending_selection()
            self._apply_pending_focus()

        self._web.page().runJavaScript(
            "(() => { if (typeof updateGraph !== 'function') return 0;"
            f"updateGraph({payload}); {restore_scroll} return 1; }})();",
            0, updated,
        )

    def _on_page_load_finished(self, ok: bool) -> None:
        if not isValid(self) or self._web is None:
            return
        # Rejecting a screph-node/edge command can emit loadFinished(False)
        # while the existing document remains ready for further interaction.
        if not ok or not self._has_graph_page or self._page_ready or self._graph is None:
            return
        self._page_ready = True
        self._update_graph_in_place(self._graph, self._render_generation)

    @property
    def has_selection(self) -> bool:
        return bool(self._selected_node_id or self._selected_edge_id)

    @property
    def selected_edge_id(self) -> str | None:
        return self._selected_edge_id

    def set_presentation_text(self, *, title: str, empty_text: str) -> None:
        if (title, empty_text) == (self._title, self._empty_text):
            return
        self._title = title
        self._empty_text = empty_text
        if self._graph is None:
            self.set_graph(None)

    def set_detail_options(self, options: dict[str, bool]) -> None:
        self._detail_options = dict(options)
        if not self._detail_options.get("thumbnails"):
            self._thumbnail_timer.stop()
            self._thumbnail_work = None
        if self._graph is not None and self._web is not None:
            self._render_generation += 1
            self._rendered_graph = None
            if self._page_ready:
                self._update_graph_in_place(self._graph, self._render_generation)

    def set_thumbnail_provider(self, provider) -> None:
        self._thumbnail_provider = provider
        self.invalidate_thumbnails()

    @property
    def branch_root_id(self) -> str | None:
        return self._branch_root_id

    @property
    def remembered_branch_root_id(self) -> str | None:
        return self._remembered_branch_root_id

    @property
    def show_all(self) -> bool:
        return self._show_all

    def set_show_all(self, show_all: bool) -> None:
        """Toggle full presentation without losing the chosen branch or history."""
        self._set_scope(self._remembered_branch_root_id, bool(show_all))

    def reset_scope(self) -> None:
        """Start a document's presentation scope; empty refreshes do not reset it."""
        self._branch_history.clear()
        self._set_scope(None, True)

    @property
    def can_go_back(self) -> bool:
        return bool(self._branch_history)

    def go_back(self) -> bool:
        """Return to the previous scope, keeping the current object selection."""
        if not self._branch_history:
            return False
        previous = self._branch_history.pop()
        self._set_scope(previous, previous is None and self._whole_before_branch)
        return True

    def set_branch_root(self, node_id: str | None) -> bool:
        """Restrict this view to a structural branch; never changes selection/data.

        Passing None restores the full graph. A missing target is rejected so
        callers cannot silently open a different branch after a project change.
        """
        node_id = str(node_id or "") or None
        if node_id is None:
            self.set_show_all(True)
            return True
        if node_id and (self._graph is None or node_id not in
                        {node.node_id for node in self._graph.nodes}):
            return False
        if node_id == self._remembered_branch_root_id:
            self.set_show_all(False)
            return True
        if node_id in self._branch_history:
            self._branch_history = self._branch_history[:self._branch_history.index(node_id)]
        else:
            if self._remembered_branch_root_id is None:
                self._whole_before_branch = self._show_all
            self._branch_history.append(self._remembered_branch_root_id)
        self._set_scope(node_id, False)
        return True

    def _set_scope(self, root_id: str | None, show_all: bool, *, render: bool = True) -> None:
        if (root_id, show_all) == (self._remembered_branch_root_id, self._show_all):
            return
        previous = self._branch_root_id
        self._remembered_branch_root_id = root_id
        self._show_all = show_all
        self._branch_root_id = None if show_all else root_id
        changed_projection = previous != self._branch_root_id
        if changed_projection:
            self.branch_changed.emit(self._branch_root_id or "")
        self.scope_changed.emit()
        if not render or not changed_projection:
            return
        self.cancel_thumbnail_requests()
        self._render_generation += 1
        self._rendered_graph = None
        self._pending_focus_selection = True
        if self._graph is not None and self._web is not None and self._page_ready:
            self._update_graph_in_place(self._graph, self._render_generation)

    def invalidate_thumbnails(self) -> None:
        self._thumbnail_timer.stop()
        self._thumbnail_work = None
        self._run_navigation("resetGraphThumbnails(); render()")

    def invalidate_thumbnail_nodes(self, node_ids) -> None:
        normalized = [str(node_id) for node_id in node_ids]
        if self._thumbnail_work is not None:
            self._thumbnail_invalidated.update(normalized)
        ids = json.dumps(normalized)
        self._run_navigation(f"invalidateGraphThumbnailNodes({ids})")

    def invalidate_pending_thumbnails(self) -> None:
        if self._thumbnail_work is not None:
            self._thumbnail_retry_pending = True
        self._run_navigation("retryPendingGraphThumbnails()")

    def cancel_thumbnail_requests(self) -> None:
        self._thumbnail_timer.stop()
        self._thumbnail_work = None
        self.thumbnail_requests_cancelled.emit()

    def _request_thumbnails(self, payload: str) -> None:
        if (not self._detail_options.get("thumbnails") or self._graph is None
                or not self.isVisible() or self._pending_focus_selection):
            return
        try:
            request = json.loads(payload)
            epoch = int(request["epoch"])
            requested = request["ids"]
            if not isinstance(requested, list):
                return
            known = {node.node_id for node in self._graph.nodes}
            ids = [node_id for node_id in requested[:24]
                   if isinstance(node_id, str) and node_id in known]
        except (ValueError, TypeError, KeyError):
            return
        self._thumbnail_work = (epoch, self._render_generation, ids)
        self._thumbnail_results = {}
        self._thumbnail_invalidated.clear()
        self._thumbnail_retry_pending = False
        self._thumbnail_timer.start(0)

    def _produce_thumbnails(self) -> None:
        work = self._thumbnail_work
        if work is None:
            return
        epoch, generation, ids = work
        if generation != self._render_generation or self._web is None or not self.isVisible():
            self._thumbnail_work = None
            return
        # Bound each GUI turn. The injected owner resolves source identity and
        # geometry; the renderer only encodes the small derived image.
        for _ in range(min(2, len(ids))):
            node_id = ids.pop(0)
            uri = ""
            try:
                image = self._thumbnail_provider(node_id) if self._thumbnail_provider else None
                if image is GRAPH_THUMBNAIL_PENDING:
                    uri = "pending"
                elif isinstance(image, QImage) and not image.isNull():
                    if image.width() > 220 or image.height() > 70:
                        image = image.scaled(220, 70, Qt.AspectRatioMode.KeepAspectRatio,
                                             Qt.TransformationMode.SmoothTransformation)
                    data = QByteArray()
                    buffer = QBuffer(data)
                    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
                    if image.save(buffer, "PNG"):
                        uri = "data:image/png;base64," + bytes(data.toBase64()).decode("ascii")
                    buffer.close()
            except Exception:
                logger.exception("Graph thumbnail unavailable for %s", node_id)
            self._thumbnail_results[node_id] = uri
        if ids:
            self._thumbnail_timer.start(0)
            return
        self._thumbnail_work = None
        result = json.dumps(self._thumbnail_results)
        invalidated = json.dumps(list(self._thumbnail_invalidated))
        retry = "retryPendingGraphThumbnails();" if self._thumbnail_retry_pending else ""
        self._web.page().runJavaScript(
            f"receiveGraphThumbnails({epoch}, {result}); invalidateGraphThumbnailNodes({invalidated}); {retry}"
        )

    def zoom_by(self, factor: float) -> None:
        self._run_navigation(f"zoomGraph({float(factor)!r})")

    def fit_graph(self) -> None:
        self._run_navigation("fitGraph()")

    def focus_selection(self) -> None:
        if self._branch_root_id and self._graph is not None:
            included = branch_node_ids(self._graph.nodes, self._graph.edges, self._branch_root_id)
            targets = {self._selected_node_id} if self._selected_node_id else set()
            for edge in self._graph.edges:
                if self._selected_edge_id and edge.edge_id == self._selected_edge_id:
                    targets.update((edge.source, edge.target))
            if not targets.issubset(included):
                self.set_branch_root(None)
        if self._detail_options.get("thumbnails"):
            self.cancel_thumbnail_requests()
        self._pending_focus_selection = True
        self._apply_pending_focus()

    def _apply_pending_focus(self) -> None:
        if (self._pending_focus_selection and self._page_ready
                and self._graph_update_in_flight is None and self._graph is not None
                and self._rendered_graph == self._graph):
            self._pending_focus_selection = False
            self._run_navigation("resetPendingGraphThumbnailRequests(); focusGraphSelection(); render()")

    def _run_navigation(self, expression: str) -> None:
        if self._web is not None and self._graph is not None and self._page_ready:
            self._web.page().runJavaScript(f"(() => {{ {expression}; }})();")

    @staticmethod
    def _normalize_scroll_position(scroll: object) -> dict[str, int | float] | None:
        if isinstance(scroll, str):
            try:
                scroll = json.loads(scroll)
            except (TypeError, ValueError):
                return None
        if not isinstance(scroll, dict):
            return None
        try:
            normalized = {
                "left": int(scroll.get("left", 0) or 0),
                "top": int(scroll.get("top", 0) or 0),
            }
            if "scale" in scroll:
                normalized["scale"] = max(0.02, min(2.5, float(scroll["scale"] or 1)))
            return normalized
        except (TypeError, ValueError):
            logger.error(
                "ProjectGraphView: invalid graph scroll position: %r",
                scroll,
            )
            return None

    def select_node(self, node_id: str | None) -> None:
        self._selected_node_id = str(node_id or "") or None
        if self._selected_node_id:
            self._selected_edge_id = None
            self._apply_edge_selection()
        self._apply_node_selection()

    def select_edge(self, edge_id: str | None) -> None:
        self._selected_edge_id = str(edge_id or "") or None
        if self._selected_edge_id:
            self._selected_node_id = None
            self._apply_node_selection()
        self._apply_edge_selection()

    def _apply_pending_selection(self) -> None:
        self._apply_node_selection()
        self._apply_edge_selection()
        self._apply_frame_markup()
        self._call_page("setChosenNodes", self._chosen_node_ids)

    @property
    def frame_markup_node_ids(self) -> tuple[str, ...]:
        return self._frame_markup_node_ids

    def set_frame_markup_nodes(self, node_ids) -> None:
        """Mark nodes of the current timeline frame without selecting them."""
        identifiers = tuple(sorted({str(value) for value in node_ids or () if value}))
        if identifiers == self._frame_markup_node_ids:
            return
        self._frame_markup_node_ids = identifiers
        self._apply_frame_markup()

    def set_chosen_nodes(self, node_ids) -> None:
        """The shared set of Ctrl and Shift."""
        self._chosen_node_ids = tuple(node_ids)
        self._call_page("setChosenNodes", self._chosen_node_ids)

    def _apply_frame_markup(self) -> None:
        self._call_page("setFrameMarkupNodes", self._frame_markup_node_ids)

    def _apply_node_selection(self) -> None:
        self._call_page("selectNode", self._selected_node_id or "")

    def _apply_edge_selection(self) -> None:
        self._call_page("selectEdge", self._selected_edge_id or "")

    def _call_page(self, function: str, value) -> None:
        if self._web is None or self._graph is None or not self._page_ready:
            return
        self._web.page().runJavaScript(
            f"if (typeof {function} === 'function') {function}({json.dumps(value, ensure_ascii=False)});")

    def _emit_node_selected(self, node_id: str) -> None:
        self.select_node(node_id)
        self.node_selected.emit(str(node_id or ""))

    def _emit_edge_selected(self, edge_id: str) -> None:
        self.select_edge(edge_id)
        self.edge_selected.emit(str(edge_id or ""))

    def _emit_node_visibility_requested(self, node_id: str) -> None:
        self.node_visibility_requested.emit(str(node_id or ""))


def _web_graph_disabled() -> bool:
    if os.environ.get("SCREPH_DISABLE_PROJECT_WEB_GRAPH"):
        logger.warning("Project graph web view disabled by environment.")
        return True
    app = QGuiApplication.instance()
    platform = str(app.platformName() if app else "").strip().lower()
    if platform == "offscreen":
        logger.warning("Project graph web view disabled on offscreen Qt platform.")
        return True
    return False
