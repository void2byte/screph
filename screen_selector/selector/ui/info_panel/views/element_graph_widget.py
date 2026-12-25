from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from typing import Any

from PySide6.QtCore import Qt, Signal, QTimer, QSize
from PySide6.QtGui import QCursor, QPainter, QPalette
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QStyle,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from screen_selector.selector.project_io.graph_view import ProjectGraphView
from screen_selector.settings_schema import GRAPH_DETAIL_DEFAULTS
from screen_selector.selector.project_io.project_graph import ProjectGraph, ProjectGraphNode
from screen_selector.selector.ui.info_panel.element_graph import build_element_graph
from ui_common.icons import themed_icon
from ..dataset_references import with_dataset_references

logger = logging.getLogger(__name__)


class _GraphScopeLabel(QLabel):
    """One-line scope with the full name retained for tooltip/accessibility."""

    def minimumSizeHint(self) -> QSize:
        return QSize(self.fontMetrics().horizontalAdvance("…"), super().minimumSizeHint().height())

    def paintEvent(self, event) -> None:
        with QPainter(self) as painter:
            self.style().drawItemText(
                painter, self.contentsRect(), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                self.palette(), self.isEnabled(),
                self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight,
                                             self.contentsRect().width()),
                QPalette.ColorRole.WindowText,
            )


class ElementGraphWidget(QWidget):
    thumbnail_requests_cancelled = Signal()
    window_requested = Signal()
    dataset_selected = Signal(str)
    element_selected = Signal(str)
    feature_clicked = Signal(str)
    edge_clicked = Signal(str)
    element_visibility_toggled = Signal(str, bool)
    feature_visibility_toggled = Signal(str, bool)
    selection_set_requested = Signal(object)  # as from the tree
    context_menu_requested = Signal(str, object, object)

    def __init__(self, parent=None, *, settings_manager=None) -> None:
        super().__init__(parent)
        self._settings_manager = settings_manager
        self._elements_data: Mapping[str, Any] | None = None
        self._edges_data: Mapping[str, Any] | Iterable[Any] | None = None
        self._features_data: Mapping[str, Any] | None = None
        self._feature_statuses: Mapping[str, Any] | None = None
        self._current_selected_id: str | None = None
        self._chosen: tuple[str, ...] = ()  # the shared set of Ctrl and Shift
        self._hidden_element_ids: set[str] = set()
        self._hidden_feature_ids: set[str] = set()
        self._tree_module_statuses: Mapping[str, Mapping[str, Any]] | None = None
        self._datasets = {}
        self._dataset_connections = ()
        self._dataset_nodes = {}
        self._graph_dirty = False
        self._force_graph_refresh = False
        self._in_separate_window = False
        self._rebuild_timer = QTimer(self)
        self._rebuild_timer.setSingleShot(True)
        self._rebuild_timer.timeout.connect(self._flush_graph)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.toolbar = QWidget(self)
        self.toolbar_layout = QHBoxLayout(self.toolbar)
        self.toolbar_layout.setContentsMargins(6, 4, 6, 4)
        self.toolbar_layout.setSpacing(6)
        self.scope_row = QWidget(self)
        scope_layout = QVBoxLayout(self.scope_row)
        scope_layout.setContentsMargins(6, 4, 6, 0)
        scope_layout.setSpacing(2)
        self.scope_label = _GraphScopeLabel(self.scope_row)
        self.scope_label.setObjectName("graph_current_scope")
        self.scope_label.setTextFormat(Qt.TextFormat.PlainText)
        scope_layout.addWidget(self.scope_label)
        scope_actions = QHBoxLayout()
        self.full_graph_button = QToolButton(self.scope_row)
        self.full_graph_button.setObjectName("graph_full_scope")
        self.full_graph_button.setAutoRaise(True)
        self.full_graph_button.setCheckable(True)
        self.full_graph_button.toggled.connect(self.set_show_all)
        scope_actions.addWidget(self.full_graph_button)
        self.back_button = QToolButton(self.scope_row)
        self.back_button.setObjectName("graph_scope_back")
        self.back_button.setAutoRaise(True)
        self.back_button.clicked.connect(self._go_back)
        scope_actions.addWidget(self.back_button)
        scope_actions.addStretch(1)
        scope_layout.addLayout(scope_actions)
        layout.addWidget(self.scope_row)
        self.selection_row = QWidget(self)
        selection_layout = QHBoxLayout(self.selection_row)
        selection_layout.setContentsMargins(6, 4, 6, 0)
        self.selection_label = QLabel(self.tr("Элемент не выбран"), self.selection_row)
        self.selection_label.setTextFormat(Qt.TextFormat.PlainText)
        self.selection_label.setWordWrap(True)
        selection_layout.addWidget(self.selection_label, 1)
        self.branch_button = QToolButton(self.selection_row)
        self.branch_button.setObjectName("graph_selected_branch")
        self.branch_button.setAutoRaise(True)
        self.branch_button.clicked.connect(self._open_selected_branch)
        selection_layout.addWidget(self.branch_button)
        self.window_button = QToolButton(self.selection_row)
        self.window_button.setObjectName("graph_open_window")
        self.window_button.setAutoRaise(True)
        self.window_button.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_TitleBarNormalButton))
        self.window_button.clicked.connect(self.window_requested)
        selection_layout.addWidget(self.window_button)
        layout.addWidget(self.selection_row)
        self.ownership_filter = QCheckBox(self.tr("Владение"), self.toolbar)
        self.ownership_filter.setObjectName("graph_ownership_filter")
        self.ownership_filter.setChecked(True)
        self.ownership_filter.setToolTip(
            self.tr("Показывать системные связи владельца признака")
        )
        self.relations_filter = QCheckBox(self.tr("Связи"), self.toolbar)
        self.relations_filter.setObjectName("graph_relations_filter")
        self.relations_filter.setChecked(True)
        self.relations_filter.setToolTip(
            self.tr("Показывать пользовательские связи")
        )
        self.ownership_filter.toggled.connect(self._rebuild_graph)
        self.relations_filter.toggled.connect(self._rebuild_graph)
        self.toolbar_layout.addWidget(self.ownership_filter)
        self.toolbar_layout.addWidget(self.relations_filter)
        self.toolbar_layout.addStretch(1)
        self.zoom_out_button = self._navigation_button("graph_zoom_out", "−")
        self.zoom_in_button = self._navigation_button("graph_zoom_in", "+")
        self.fit_button = self._navigation_button("graph_fit", "")
        self.fit_button.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_TitleBarMaxButton))
        self.focus_button = self._navigation_button("graph_focus_selection", "")
        self.focus_button.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_ArrowRight))
        layout.addWidget(self.toolbar)
        self.details_toolbar = QWidget(self)
        self.details_layout = QHBoxLayout(self.details_toolbar)
        self.details_layout.setContentsMargins(6, 0, 6, 4)
        self.details_layout.setSpacing(6)
        self.detail_buttons = {}
        for key, glyph in (("thumbnails", "image"), ("description", "text"),
                           ("coordinates", "move"), ("entity_type", "state")):
            button = QToolButton(self.details_toolbar)
            button.setObjectName("graph_show_" + key)
            button.setAutoRaise(True)
            button.setCheckable(True)
            button.setIcon(themed_icon(glyph))
            button.setChecked(
                settings_manager.get_setting("selector.graph_details." + key, expected_type=bool)
                if settings_manager is not None else GRAPH_DETAIL_DEFAULTS[key]
            )
            button.toggled.connect(lambda checked, name=key: self._save_detail_option(name, checked))
            self.details_layout.addWidget(button)
            self.detail_buttons[key] = button
        self.details_layout.addStretch(1)
        layout.addWidget(self.details_toolbar)
        self.graph_view = ProjectGraphView(
            self,
            title=self.tr("Граф элементов Screph"),
            empty_text=self.tr("Добавьте область или признак на Canvas, чтобы увидеть граф."),
            compact_nodes=True,
            visibility_controls=True,
        )
        self.zoom_out_button.clicked.connect(lambda: self.graph_view.zoom_by(1 / 1.2))
        self.zoom_in_button.clicked.connect(lambda: self.graph_view.zoom_by(1.2))
        self.fit_button.clicked.connect(self.graph_view.fit_graph)
        self.focus_button.clicked.connect(self.graph_view.focus_selection)
        self.graph_view.node_selected.connect(self._on_graph_node_selected)
        self.graph_view.scope_changed.connect(self._sync_selection_label)
        self.graph_view.thumbnail_requests_cancelled.connect(self.thumbnail_requests_cancelled)
        self.graph_view.edge_selected.connect(self._on_graph_edge_selected)
        self.graph_view.node_visibility_requested.connect(
            self._toggle_visibility_for_element_id
        )
        self.graph_view.node_picked.connect(self._on_graph_node_picked)
        # Queued: the menu opens after the page has finished its own event.
        self.graph_view.menu_requested.connect(self._on_graph_menu, Qt.ConnectionType.QueuedConnection)
        layout.addWidget(self.graph_view, 1)
        self._update_detail_options()
        self._retranslate_navigation()
        self._sync_selection_label()

    def _navigation_button(self, name: str, text: str) -> QToolButton:
        button = QToolButton(self.toolbar)
        button.setObjectName(name)
        button.setText(text)
        button.setAutoRaise(True)
        self.toolbar_layout.addWidget(button)
        return button

    def _save_detail_option(self, key: str, checked: bool) -> None:
        if self._settings_manager is not None:
            setting_key = "selector.graph_details." + key
            if self._settings_manager.set_setting(setting_key, checked) is False:
                logger.error("Graph detail preference write rejected: %s", setting_key)
                button = self.detail_buttons[key]
                button.blockSignals(True)
                button.setChecked(self._settings_manager.get_setting(setting_key, expected_type=bool))
                button.blockSignals(False)
        self._update_detail_options()

    def _update_detail_options(self) -> None:
        if not self.detail_buttons["thumbnails"].isChecked():
            self.thumbnail_requests_cancelled.emit()
        self.graph_view.set_detail_options({key: button.isChecked()
                                           for key, button in self.detail_buttons.items()})

    def _open_selected_branch(self) -> None:
        if self._current_selected_id:
            self.set_branch_root(self._current_selected_id)

    def _go_back(self) -> None:
        if self._graph_dirty:
            self._flush_graph(force=True)
        self.graph_view.go_back()

    def set_branch_root(self, node_id: str | None) -> bool:
        """Apply an explicit branch navigation to the latest lazy projection."""
        if self._graph_dirty:
            self._flush_graph(force=True)
        return self.graph_view.set_branch_root(node_id)

    def set_show_all(self, show_all: bool) -> None:
        if self._graph_dirty:
            self._flush_graph(force=True)
        self.graph_view.set_show_all(show_all)

    def set_thumbnail_provider(self, provider) -> None:
        """Inject the owner resolver; no source lookup belongs to this view."""
        self.graph_view.set_thumbnail_provider(provider)

    def invalidate_thumbnails(self) -> None:
        self.graph_view.invalidate_thumbnails()

    def invalidate_thumbnail_nodes(self, node_ids) -> None:
        self.graph_view.invalidate_thumbnail_nodes(node_ids)

    def invalidate_pending_thumbnails(self) -> None:
        self.graph_view.invalidate_pending_thumbnails()

    def _retranslate_navigation(self) -> None:
        self.full_graph_button.setText(self.tr("Весь граф"))
        self.full_graph_button.setAccessibleName(self.tr("Показать весь граф проекта"))
        self.full_graph_button.setToolTip(self.tr(
            "Показать весь граф и все кадры таймлайна. Выключите, чтобы вернуться "
            "к выбранной ветке и её размеченным кадрам."))
        self.back_button.setText(self.tr("Назад"))
        self.back_button.setAccessibleName(self.tr("Вернуться к предыдущей ветке графа"))
        self.back_button.setToolTip(self.tr("Вернуться к предыдущему виду графа, сохранив выбор объекта"))
        self.branch_button.setText(self.tr("Открыть ветку"))
        self.branch_button.setAccessibleName(self.tr("Показать ветку выбранного объекта"))
        self.branch_button.setToolTip(self.tr(
            "Показать потомков выбранного объекта и путь к корню. "
            "Остальные объекты и внешние связи исключаются только из этого вида. "
            "Для возврата используйте «Весь граф» или «Назад»."))
        for key, text in (
            ("thumbnails", self.tr("Показывать изображения областей объектов")),
            ("description", self.tr("Показывать описания объектов")),
            ("coordinates", self.tr("Показывать координаты объектов")),
            ("entity_type", self.tr("Показывать типы объектов")),
        ):
            self.detail_buttons[key].setAccessibleName(text)
            self.detail_buttons[key].setToolTip(text)
        self.graph_view.set_presentation_text(
            title=self.tr("Граф элементов Screph"),
            empty_text=self.tr("Добавьте область или признак на Canvas, чтобы увидеть граф."),
        )
        for button, text in (
            (self.zoom_out_button, self.tr("Уменьшить граф")),
            (self.zoom_in_button, self.tr("Увеличить граф")),
            (self.fit_button, self.tr("Уместить граф в окне")),
            (self.focus_button, self.tr("Показать выбранный объект или связь")),
            (self.window_button, self.tr("Вернуть граф в панель") if self._in_separate_window
             else self.tr("Открыть граф в отдельном окне")),
        ):
            button.setAccessibleName(text)
            button.setToolTip(text)
        self.graph_view.setAccessibleName(self.tr("Граф областей, признаков и связей"))
        self.graph_view.setToolTip(self.tr("Перетаскивайте фон для перемещения. Колесо — масштаб вокруг курсора."))

    def set_separate_window(self, detached: bool) -> None:
        self._in_separate_window = bool(detached)
        target_layout = self.toolbar_layout if detached else self.details_layout
        insert_at = 2 if detached else 0
        for index, button in enumerate(self.detail_buttons.values(), insert_at):
            target_layout.insertWidget(index, button)
            button.show()
        self.details_toolbar.setVisible(not detached)
        self._retranslate_navigation()

    def update_graph(
        self,
        elements_data: Mapping[str, Any] | None,
        current_selected_id: str | None,
        *,
        edges_data: Mapping[str, Any] | Iterable[Any] | None = None,
        hidden_element_ids: set[str] | None = None,
        hidden_feature_ids: set[str] | None = None,
        tree_module_statuses: Mapping[str, Mapping[str, Any]] | None = None,
        features_data: Mapping[str, Any] | None = None,
        feature_statuses: Mapping[str, Any] | None = None,
        datasets: dict | None = None,
        dataset_connections: tuple = (),
    ) -> None:
        self._elements_data = elements_data
        self._edges_data = edges_data
        self._features_data = features_data
        self._feature_statuses = feature_statuses
        selected_id = str(current_selected_id or "") or None
        if selected_id != self._current_selected_id:
            self.graph_view.select_node(selected_id)
        self._current_selected_id = selected_id
        self._hidden_element_ids = {
            str(item) for item in (hidden_element_ids or set()) if str(item or "")
        }
        self._hidden_feature_ids = {
            str(item) for item in (hidden_feature_ids or set()) if str(item or "")
        }
        self._tree_module_statuses = tree_module_statuses
        self._datasets = dict(datasets or {})
        self._dataset_connections = dataset_connections
        self._dataset_nodes = {self._datasets[c.dataset_key].node_id: c.dataset_key for c in dataset_connections}
        self._rebuild_graph()

    def retranslate_ui(self) -> None:
        self._retranslate_navigation()
        self.ownership_filter.setText(self.tr("Владение"))
        self.ownership_filter.setToolTip(
            self.tr("Показывать системные связи владельца признака")
        )
        self.relations_filter.setText(self.tr("Связи"))
        self.relations_filter.setToolTip(self.tr("Показывать пользовательские связи"))
        self._rebuild_graph(force=True)
        self._sync_selection_label()

    def select_element(self, element_id: str | None) -> None:
        self._current_selected_id = str(element_id or "") or None
        self.graph_view.select_node(self._current_selected_id)
        self._sync_selection_label()

    def select_edge(self, edge_id: str | None) -> None:
        self.graph_view.select_edge(edge_id)
        self._sync_selection_label()

    def _on_graph_edge_selected(self, edge_id: str) -> None:
        self._sync_selection_label()
        self.edge_clicked.emit(edge_id)

    def clear(self) -> None:
        self.thumbnail_requests_cancelled.emit()
        self._elements_data = None
        self._edges_data = None
        self._features_data = None
        self._feature_statuses = None
        self._current_selected_id = None
        self._hidden_element_ids = set()
        self._hidden_feature_ids = set()
        self._tree_module_statuses = None
        self._datasets = {}
        self._dataset_connections = ()
        self._dataset_nodes = {}
        self._rebuild_graph()
        self._sync_selection_label()

    def _rebuild_graph(self, *, force: bool = False) -> None:
        self._force_graph_refresh = self._force_graph_refresh or force
        self._graph_dirty = True
        self._sync_selection_label()
        if not self.isVisible():
            return
        if not self._rebuild_timer.isActive():
            self._rebuild_timer.start(0)

    def _flush_graph(self, *, force: bool = False) -> None:
        self._rebuild_timer.stop()
        if not self._graph_dirty or (not force and not self.isVisible()):
            return
        self._graph_dirty = False
        try:
            graph = build_element_graph(
                self._elements_data,
                self._edges_data,
                hidden_element_ids=self._hidden_element_ids,
                hidden_feature_ids=self._hidden_feature_ids,
                tree_module_statuses=self._tree_module_statuses,
                features_data=self._features_data,
                feature_statuses=self._feature_statuses,
                include_ownership_edges=self.ownership_filter.isChecked(),
                include_user_relations=self.relations_filter.isChecked(),
            )
            if self.relations_filter.isChecked():
                graph = with_dataset_references(graph, self._datasets, self._dataset_connections)
        except Exception as exc:
            logger.exception("ElementGraphWidget: failed to build element graph.")
            graph = ProjectGraph(
                nodes=(
                    ProjectGraphNode(
                        node_id="element_graph_error",
                        label=self.tr("Ошибка графа элементов"),
                        kind="error",
                        status="error",
                        detail=str(exc),
                    ),
                ),
                edges=(),
            )
        if not graph.nodes:
            self.graph_view.set_graph(None)
            self._sync_selection_label()
            return
        if graph != self.graph_view._graph:
            self.thumbnail_requests_cancelled.emit()
        self.graph_view.set_graph(graph, force=self._force_graph_refresh)
        self._force_graph_refresh = False
        if not self.graph_view.has_selection:
            self.graph_view.select_node(self._current_selected_id)
        self._sync_selection_label()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._graph_dirty:
            self._flush_graph()
        if self.detail_buttons["thumbnails"].isChecked():
            self.invalidate_thumbnails()

    def hideEvent(self, event) -> None:
        self.thumbnail_requests_cancelled.emit()
        super().hideEvent(event)

    def _toggle_visibility_for_element_id(self, element_id: str) -> None:
        element_id = str(element_id or "").strip()
        if element_id in self._dataset_nodes:
            return
        if not element_id:
            logger.error("ElementGraphWidget: visibility toggle without selection.")
            return
        features = self._features_data if isinstance(self._features_data, Mapping) else {}
        if element_id in features:
            self.feature_visibility_toggled.emit(
                element_id,
                element_id in self._hidden_feature_ids,
            )
            return
        if element_id not in (self._elements_data or {}):
            logger.error("ElementGraphWidget: unknown visibility target: %s", element_id)
            return
        next_visible = element_id in self._hidden_element_ids
        self.element_visibility_toggled.emit(element_id, next_visible)

    def set_selection_set(self, element_ids, feature_ids) -> None:
        self._chosen = (*element_ids, *feature_ids)
        self.graph_view.set_chosen_nodes(self._chosen)
        self._sync_selection_label()

    def _on_graph_node_picked(self, node_id: str, toggle: bool) -> None:
        """Ctrl and Shift work as on Canvas: Shift only adds, for a graph has no order to fill between two nodes."""
        if self._subject_kind(node_id) is None:
            return
        begun = self._chosen or ((self._current_selected_id,) if self._subject_kind(self._current_selected_id) else ())
        chosen = dict.fromkeys(begun)
        if toggle and node_id in chosen:
            del chosen[node_id]
        else:
            chosen[node_id] = None
        self._request_selection_set(tuple(chosen), node_id if node_id in chosen else next(reversed(chosen), node_id))

    def _request_selection_set(self, chosen: tuple[str, ...], anchor_id: str) -> None:
        subjects = [{"kind": self._subject_kind(item), "id": item} for item in chosen]
        self.selection_set_requested.emit({
            "element_ids": [row["id"] for row in subjects if row["kind"] == "element"],
            "feature_ids": [row["id"] for row in subjects if row["kind"] == "feature"],
            "subjects": subjects, "anchor_kind": self._subject_kind(anchor_id), "anchor_id": anchor_id})

    def _on_graph_menu(self, object_id: str) -> None:
        if object_id in self._dataset_nodes:
            return
        if self._subject_kind(object_id) and object_id not in self._chosen:
            self.graph_view._emit_node_selected(object_id)  # the menu is about this node, not about the set beside it
        self.context_menu_requested.emit(
            object_id, list(self._chosen) if object_id in self._chosen else [object_id], QCursor.pos())

    def _subject_kind(self, node_id: str | None) -> str | None:
        for kind, objects in (("feature", self._features_data), ("element", self._elements_data)):
            if isinstance(objects, Mapping) and node_id in objects:
                return kind
        return None

    def _on_graph_node_selected(self, node_id: str) -> None:
        selected_id = str(node_id or "").strip()
        if self._chosen:
            self._request_selection_set((), selected_id)
        if selected_id in self._dataset_nodes:
            self._current_selected_id = selected_id
            self._sync_selection_label()
            self.dataset_selected.emit(self._dataset_nodes[selected_id])
            return
        if not selected_id:
            logger.error("ElementGraphWidget: empty node selection from graph view.")
            return
            
        features = self._features_data if isinstance(self._features_data, Mapping) else {}
        if selected_id in features:
            self._current_selected_id = selected_id
            self._sync_selection_label()
            logger.debug(f"ElementGraphWidget: graph selected feature id: {selected_id}")
            self.feature_clicked.emit(selected_id)
            return
            
        elements = self._elements_data if isinstance(self._elements_data, Mapping) else {}
        if selected_id not in elements:
            logger.error(
                "ElementGraphWidget: graph selected unknown element id: %s",
                selected_id,
            )
            return
        self._current_selected_id = selected_id
        self._sync_selection_label()
        self.element_selected.emit(selected_id)

    def _sync_selection_label(self) -> None:
        has_graph = bool(self._elements_data or self._features_data)
        for button in (self.zoom_out_button, self.zoom_in_button, self.fit_button):
            button.setEnabled(has_graph)
        self.focus_button.setEnabled(has_graph and bool(self._current_selected_id or self.graph_view.has_selection))
        root_id = self.graph_view.branch_root_id
        self.full_graph_button.blockSignals(True)
        self.full_graph_button.setChecked(self.graph_view.show_all)
        self.full_graph_button.blockSignals(False)
        self.back_button.setEnabled(self.graph_view.can_go_back)
        self.branch_button.setEnabled(has_graph and bool(self._current_selected_id)
                                      and self._current_selected_id != root_id
                                      and not self.graph_view.selected_edge_id)
        if self.graph_view.show_all:
            scope_text = self.tr("Весь граф проекта · все кадры")
        elif root_id:
            scope_text = self.tr("Ветка: {label}").format(label=self._element_label(root_id))
        else:
            scope_text = self.tr("Все объекты · размеченные кадры")
        self.scope_label.setText(scope_text)
        self.scope_label.setAccessibleName(scope_text)
        self.scope_label.setToolTip(scope_text)
        element_id = str(self._current_selected_id or "").strip()
        if len(self._chosen) > 1:
            text = self.tr("Выбрано объектов: {count}").format(count=len(self._chosen))
        elif self.graph_view.selected_edge_id:
            text = self.tr("Выбрана связь")
        elif not element_id:
            text = self.tr("Элемент не выбран")
        else:
            label = self._element_label(element_id)
            text = self.tr("Выбран: {label}").format(label=label or element_id)
        self.selection_label.setText(text)

    def _element_label(self, element_id: str) -> str:
        if element_id in self._dataset_nodes:
            return self._datasets[self._dataset_nodes[element_id]].name
        elements = self._elements_data if isinstance(self._elements_data, Mapping) else {}
        features = self._features_data if isinstance(self._features_data, Mapping) else {}
        raw = elements.get(element_id) or features.get(element_id)
        if raw is None:
            return element_id
        name = getattr(raw, "name", None)
        if name:
            return str(name)
        if isinstance(raw, Mapping):
            return str(raw.get("name") or raw.get("id") or element_id)
        return element_id
