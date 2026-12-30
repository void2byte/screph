from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable, Optional

from PySide6.QtCore import QEvent, Qt, Signal, Slot, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QHBoxLayout,
    QComboBox,
    QDockWidget,
    QFrame,
    QGridLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QTabWidget,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ui_common.palette import make_secondary
from ui_common.scroll_area import (
    install_scroll_area_content_guard,
    refresh_scroll_area_content_size,
)

from ..models import PipelineSpec
from .adapters import GraphToPipelineConversion, graph_spec_to_pipeline_spec, pipeline_spec_to_graph_spec
from .connection_impact import (
    GraphConnectionImpact,
)
from .graph_search import GraphSearchMatch
from .history import MethodFlowHistory
from .method_graph_view import CVMethodGraphViewWidget
from .mutation_service import (
    GraphIdentityPolicy,
    GraphMutationExpectation,
    GraphMutationRequest,
    GraphMutationService,
    clone_graph_spec,
)
from .payload_browser import StructuredPayloadBrowser
from .models import (
    GraphSpec,
)
from .recovery import GraphRepairSuggestion
from .persistence import (
    load_method_flow_favorite_node_types,
    load_method_flow_module_settings,
    load_method_flow_node_layout_defaults,
    load_method_flow_recent_node_types,
    load_method_flow_recent_snippet_ids,
)
from .runtime_visuals import build_runtime_legend_html
from .validation_navigator import (
    GraphValidationFinding,
)
from .host_widget_parts import (
    MethodFlowActionMethods,
    MethodFlowConnectionMethods,
    MethodFlowEventMethods,
    MethodFlowGraphEditMethods,
    MethodFlowInspectorMethods,
    MethodFlowNavigationMethods,
    MethodFlowRecommendationMethods,
    MethodFlowRuntimeMethods,
    MethodFlowSelectionMethods,
    MethodFlowStateMethods,
    MethodFlowViewMethods,
)
from ...widgets.flow_layout import FlowLayout
from ..ui.step_previews import StepPreviewsPanel

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _RecommendedAction:
    action_id: str
    title: str
    description: str = ""
    kind: str = ""
    priority: int = 0
    metadata: dict | None = None


class AdvancedCVMethodFlowHost(
    MethodFlowActionMethods,
    MethodFlowConnectionMethods,
    MethodFlowEventMethods,
    MethodFlowGraphEditMethods,
    MethodFlowInspectorMethods,
    MethodFlowNavigationMethods,
    MethodFlowRecommendationMethods,
    MethodFlowRuntimeMethods,
    MethodFlowSelectionMethods,
    MethodFlowStateMethods,
    MethodFlowViewMethods,
    QWidget,
):
    """Advanced editor for processing graphs inside the pipeline layer.

    This host is intentionally limited to CV methods and their dataflow. It is
    not related to the higher-level selector canvas/element graph.
    """

    changed = Signal()
    layoutChanged = Signal()
    resyncRequested = Signal()
    applyLinearRequested = Signal()

    @staticmethod
    def _clone_runtime_entry_value(value):
        if isinstance(value, dict):
            return {
                str(key): AdvancedCVMethodFlowHost._clone_runtime_entry_value(item)
                for key, item in value.items()
            }
        if isinstance(value, list):
            return [AdvancedCVMethodFlowHost._clone_runtime_entry_value(item) for item in value]
        if isinstance(value, tuple):
            return tuple(AdvancedCVMethodFlowHost._clone_runtime_entry_value(item) for item in value)
        return value

    def __init__(self, panel=None, parent: Optional[QWidget] = None, *, settings_context=None):
        super().__init__(parent)
        self._panel = panel
        self._settings_context = settings_context if settings_context is not None else panel
        self._graph_spec = GraphSpec()
        self._committed_graph_spec = clone_graph_spec(self._graph_spec)
        self._graph_authority_generation = 0
        self._graph_mutation_service = GraphMutationService()
        self._status_message = ""
        self._history = MethodFlowHistory()
        self._pinned_selection: dict[str, str] | None = None
        self._runtime_step_index: int | None = None
        self._pinned_runtime_step: dict[str, object] | None = None
        self._repair_suggestions: list[GraphRepairSuggestion] = []
        self._validation_findings: list[GraphValidationFinding] = []
        self._validation_focus_key: str | None = None
        self._analysis_snapshot = None
        self._graph_search_matches: list[GraphSearchMatch] = []
        self._graph_search_index: int | None = None
        self._connection_impact_cache: dict[tuple[str, str, str, str, str, str], GraphConnectionImpact] = {}
        self._recommended_actions: list[_RecommendedAction] = []
        self._runtime_refresh_pending = False
        self._runtime_result_refresh_pending = False
        self._result_previews_runtime_token = None
        self._changing_execution_family = False
        self._favorite_node_types = set(load_method_flow_favorite_node_types(self._settings_context))
        self._recent_node_types = list(load_method_flow_recent_node_types(self._settings_context))
        self._recent_snippet_ids = list(load_method_flow_recent_snippet_ids(self._settings_context))
        self._node_layout_defaults = dict(load_method_flow_node_layout_defaults(self._settings_context))
        self._runtime_ui_refresh_timer = QTimer(self)
        self._runtime_ui_refresh_timer.setSingleShot(True)
        self._runtime_ui_refresh_timer.setInterval(120)
        self._runtime_ui_refresh_timer.timeout.connect(self._flush_runtime_ui_refresh)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._dock_host = QMainWindow(self, Qt.WindowType.Widget)
        self._dock_host.setWindowFlags(Qt.WindowType.Widget)
        self._dock_host.setDockOptions(
            QMainWindow.DockOption.AnimatedDocks
            | QMainWindow.DockOption.AllowTabbedDocks
            | QMainWindow.DockOption.GroupedDragging
        )
        root.addWidget(self._dock_host, 1)

        self._dock_toolbar = QToolBar(self._dock_host)
        self._dock_toolbar.setObjectName("AdvancedGraphPanelHeader")
        self._dock_toolbar.setMovable(False)
        self._dock_toolbar.setFloatable(False)
        self._dock_toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self._dock_host.addToolBar(Qt.ToolBarArea.TopToolBarArea, self._dock_toolbar)

        def create_dock_panel(
            title: str,
            object_name: str,
            area: Qt.DockWidgetArea,
        ) -> tuple[QDockWidget, QScrollArea, QVBoxLayout]:
            dock = QDockWidget(title, self._dock_host)
            dock.setObjectName(object_name)
            dock.setAllowedAreas(Qt.DockWidgetArea.AllDockWidgetAreas)
            scroll = QScrollArea(dock)
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
            scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
            panel = QWidget(scroll)
            panel_layout = QVBoxLayout(panel)
            panel_layout.setContentsMargins(6, 6, 6, 6)
            panel_layout.setSpacing(6)
            scroll.setWidget(panel)
            install_scroll_area_content_guard(
                scroll,
                panel,
                preserve_vertical=True,
                preserve_horizontal=True,
            )
            dock.setWidget(scroll)
            self._dock_host.addDockWidget(area, dock)
            dock.hide()
            return dock, scroll, panel_layout

        self.controls_dock, self._controls_scroll, controls_layout = create_dock_panel(
            self.tr("Управление"),
            "AdvancedGraphControlsDock",
            Qt.DockWidgetArea.TopDockWidgetArea,
        )
        self.inspectors_dock, self._inspectors_scroll, inspectors_layout = create_dock_panel(
            self.tr("Инспекторы"),
            "AdvancedGraphInspectorsDock",
            Qt.DockWidgetArea.RightDockWidgetArea,
        )
        self.preview_dock = QDockWidget(self.tr("Результаты"), self._dock_host)
        self.preview_dock.setObjectName("AdvancedGraphResultsDock")
        self.preview_dock.setAllowedAreas(Qt.DockWidgetArea.AllDockWidgetAreas)
        self._dock_host.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.preview_dock)
        self.preview_dock.hide()
        self.runtime_dock, self._runtime_scroll, runtime_layout = create_dock_panel(
            self.tr("Трасса выполнения"),
            "AdvancedGraphRuntimeDock",
            Qt.DockWidgetArea.RightDockWidgetArea,
        )
        self.analysis_dock, self._secondary_scroll, analysis_layout = create_dock_panel(
            self.tr("Проверка и поиск"),
            "AdvancedGraphAnalysisDock",
            Qt.DockWidgetArea.LeftDockWidgetArea,
        )
        self._dock_panels = (
            self.controls_dock,
            self.inspectors_dock,
            self.preview_dock,
            self.runtime_dock,
            self.analysis_dock,
        )
        for dock in self._dock_panels:
            self._dock_toolbar.addAction(dock.toggleViewAction())

        header = QGridLayout()
        header.setSpacing(6)
        controls_layout.addLayout(header)

        self.title_label = QLabel(self.tr("Граф обработки (экспериментальный)"), self)
        self.title_label.setWordWrap(True)
        self.execution_family_title = QLabel(self.tr("Выполнение"), self)
        self.execution_family_box = QComboBox(self)
        self.execution_family_box.addItem(self.tr("Покадровое"), "frame")
        self.execution_family_box.addItem(self.tr("Temporal / Video"), "temporal")
        self.state_label = QLabel("", self)
        self.state_label.setWordWrap(True)
        self.state_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        header.addWidget(self.title_label, 0, 0)
        header.addWidget(self.execution_family_title, 0, 1)
        header.addWidget(self.execution_family_box, 0, 2)
        header.addWidget(self.state_label, 1, 0, 1, 3)
        header.setColumnStretch(0, 1)

        self._actions_scroll = QScrollArea(self)
        self._actions_scroll.setWidgetResizable(True)
        self._actions_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._actions_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self._actions_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        actions_panel = QWidget(self._actions_scroll)
        actions = QHBoxLayout(actions_panel)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(6)
        self._actions_scroll.setWidget(actions_panel)
        install_scroll_area_content_guard(
            self._actions_scroll,
            actions_panel,
            preserve_vertical=False,
            preserve_horizontal=True,
        )
        root.insertWidget(0, self._actions_scroll)

        self.resync_btn = QPushButton(self.tr("Перестроить из линейного"), self)
        self.quick_add_btn = QPushButton(self.tr("Добавить операцию"), self)
        self.inspect_output_btn = QPushButton(self.tr("Проверить выход…"), self)
        self.inspect_output_btn.setObjectName("CVGraphInspectOutput")
        self.inspect_output_btn.setVisible(panel is not None)
        from .target_inspection_dialog import open_target_inspection
        self.inspect_output_btn.clicked.connect(lambda: open_target_inspection(self))
        self.snippets_btn = QPushButton(self.tr("Фрагменты"), self)
        self.add_node_btn = QPushButton(self.tr("Добавить узел"), self)
        self.add_group_btn = QPushButton(self.tr("Добавить группу"), self)
        self.delete_node_btn = QPushButton(self.tr("Удалить выбранное"), self)
        self.connect_nodes_btn = QPushButton(self.tr("Соединить"), self)
        self.disconnect_edge_btn = QPushButton(self.tr("Разъединить"), self)
        self.undo_btn = QPushButton(self.tr("Отменить"), self)
        self.redo_btn = QPushButton(self.tr("Повторить"), self)
        self.zoom_fit_btn = QPushButton(self.tr("Уместить"), self)
        self.workspace_settings_btn = QPushButton(self.tr("Настройки модуля"), self)
        self.auto_layout_btn = QPushButton(self.tr("Автораскладка"), self)
        self.repair_btn = QPushButton(self.tr("Починить граф"), self)
        self.exportability_btn = QPushButton(self.tr("Проверить экспорт в линейный"), self)
        self.apply_to_linear_btn = QPushButton(self.tr("Применить к линейному"), self)
        self._advanced_actions_btn = QPushButton(self)
        self._advanced_actions_btn.setCheckable(True)
        self._primary_actions = QWidget(self)
        self._primary_actions.setObjectName("CVGraphPrimaryActions")
        primary = FlowLayout(self._primary_actions)
        primary.setContentsMargins(8, 6, 8, 6)
        primary.setSpacing(6)
        root.insertWidget(0, self._primary_actions)
        for button in (self.quick_add_btn, self.inspect_output_btn, self.connect_nodes_btn, self.zoom_fit_btn, self.undo_btn, self.redo_btn, self._advanced_actions_btn):
            primary.addWidget(button)
        self.quick_add_btn.setObjectName("CVGraphAddMethod")
        self.zoom_fit_btn.setObjectName("CVGraphFit")
        self.quick_add_btn.setStyleSheet("QPushButton { font-weight: bold; border: 1px solid palette(highlight); padding: 5px 10px; }")
        self.quick_add_btn.setToolTip(self.tr("Найти операцию или узел · Ctrl+Пробел"))
        self.zoom_fit_btn.setToolTip(self.tr("Показать весь граф · Ctrl+0"))
        self._advanced_action_buttons = (
            self.snippets_btn, self.add_node_btn, self.add_group_btn,
            self.delete_node_btn, self.disconnect_edge_btn,
            self.workspace_settings_btn, self.auto_layout_btn,
            self.apply_to_linear_btn, self.resync_btn,
            self.repair_btn, self.exportability_btn,
        )
        for button in self._advanced_action_buttons:
            actions.addWidget(button)
        self._set_advanced_actions_visible(False)
        action_focus_order = (self.quick_add_btn, self.connect_nodes_btn, self.inspect_output_btn, self.zoom_fit_btn, self.undo_btn, self.redo_btn, self._advanced_actions_btn, *self._advanced_action_buttons)
        for current, following in zip(action_focus_order, action_focus_order[1:]):
            QWidget.setTabOrder(current, following)
        actions.addStretch()

        self.selection_menu = QMenu(self)
        self.selection_menu.setToolTipsVisible(True)

        self.info_label = QLabel(
            self.tr(
                "Соедините выход шага со входом следующего узла и с выбранным результатом. "
                "Ветви вне результата и предпросмотра не выполняются."
            ),
            self,
        )
        self.info_label.setWordWrap(True)
        self._info_base_text = str(self.info_label.text() or "")
        controls_layout.addWidget(self.info_label)

        self.execution_family_label = QLabel(self)
        self.execution_family_label.setObjectName("AdvancedGraphExecutionFamily")
        self.execution_family_label.setWordWrap(True)
        controls_layout.addWidget(self.execution_family_label)

        self.runtime_legend = QLabel(self)
        self.runtime_legend.setWordWrap(True)
        self.runtime_legend.setTextFormat(Qt.TextFormat.RichText)
        self.runtime_legend.setText(build_runtime_legend_html())
        controls_layout.addWidget(self.runtime_legend)
        self._refresh_snippet_actions()

        self.graph_view = CVMethodGraphViewWidget(self)
        module_settings = load_method_flow_module_settings(self._settings_context)
        self._protect_required_nodes = bool(getattr(module_settings, "protect_required_nodes", True))
        self.graph_view.apply_module_settings(module_settings)
        self._dock_host.setCentralWidget(self.graph_view)
        self._dock_host.show()
        self.canvas_status_label = QLabel(self)
        self.canvas_status_label.setObjectName("CVGraphCanvasStatus")
        self.canvas_status_label.setWordWrap(True)
        root.addWidget(self.canvas_status_label)
        self.navigation_hint = QLabel(self.tr("Ctrl + колесо: масштаб · Пробел + перетаскивание: перемещение · Ctrl+Пробел: добавить шаг"), self)
        self.navigation_hint.setWordWrap(True)
        make_secondary(self.navigation_hint, "padding: 3px 8px;")
        root.addWidget(self.navigation_hint)

        inspectors_header = QHBoxLayout()
        inspectors_header.setSpacing(6)
        inspectors_layout.addLayout(inspectors_header)

        self.selection_title = QLabel(self.tr("Инспекторы"), self)
        self.selection_title.setObjectName("AdvancedGraphSelectionTitle")
        inspectors_header.addWidget(self.selection_title)
        inspectors_header.addStretch()

        self.pin_current_btn = QPushButton(self.tr("Закрепить текущее"), self)
        self.swap_pin_btn = QPushButton(self.tr("Поменять"), self)
        self.clear_pin_btn = QPushButton(self.tr("Снять закрепление"), self)
        inspectors_header.addWidget(self.pin_current_btn)
        inspectors_header.addWidget(self.swap_pin_btn)
        inspectors_header.addWidget(self.clear_pin_btn)

        self.inspectors_tabs = QTabWidget(self)
        self.inspectors_tabs.setDocumentMode(True)
        inspectors_layout.addWidget(self.inspectors_tabs, 1)

        current_tab = QWidget(self)
        current_layout = QVBoxLayout(current_tab)
        current_layout.setContentsMargins(0, 0, 0, 0)
        current_layout.setSpacing(6)

        current_header = QHBoxLayout()
        current_header.setSpacing(6)
        current_layout.addLayout(current_header)

        self.current_title = QLabel(self.tr("Выбранный элемент"), self)
        current_header.addWidget(self.current_title)
        current_header.addStretch()

        self.apply_suggested_fix_btn = QPushButton(self.tr("Применить предложенное исправление"), self)
        self.apply_suggested_fix_btn.setEnabled(False)
        current_header.addWidget(self.apply_suggested_fix_btn)

        self.node_details = QPlainTextEdit(self)
        self.node_details.setReadOnly(True)
        self.node_details.setPlaceholderText(self.tr("Выберите узел или соединение в графе обработки"))
        current_layout.addWidget(self.node_details, 1)

        self.payload_title = QLabel(self.tr("Данные payload выбранного элемента"), self)
        current_layout.addWidget(self.payload_title)

        self.payload_tabs = QTabWidget(self)
        self.payload_tabs.setDocumentMode(True)

        self.payload_details = QPlainTextEdit(self)
        self.payload_details.setReadOnly(True)
        self.payload_details.setPlaceholderText(self.tr("Структурированные данные payload для текущего выбора"))
        self.payload_tabs.addTab(self.payload_details, self.tr("Сводка"))

        self.payload_browser = StructuredPayloadBrowser(self)
        self.payload_tabs.addTab(self.payload_browser, self.tr("Таблица"))
        current_layout.addWidget(self.payload_tabs, 1)

        pinned_tab = QWidget(self)
        pinned_layout = QVBoxLayout(pinned_tab)
        pinned_layout.setContentsMargins(0, 0, 0, 0)
        pinned_layout.setSpacing(6)

        self.pinned_title = QLabel(self.tr("Закреплённый элемент"), self)
        pinned_layout.addWidget(self.pinned_title)

        self.pinned_details = QPlainTextEdit(self)
        self.pinned_details.setReadOnly(True)
        self.pinned_details.setPlaceholderText(self.tr("Закрепите узел, связь или frame комментария, чтобы сравнить его здесь"))
        pinned_layout.addWidget(self.pinned_details, 1)

        self.pinned_payload_title = QLabel(self.tr("Данные payload закреплённого элемента"), self)
        pinned_layout.addWidget(self.pinned_payload_title)

        self.pinned_payload_tabs = QTabWidget(self)
        self.pinned_payload_tabs.setDocumentMode(True)

        self.pinned_payload_details = QPlainTextEdit(self)
        self.pinned_payload_details.setReadOnly(True)
        self.pinned_payload_details.setPlaceholderText(self.tr("Структурированные данные payload для закреплённого элемента"))
        self.pinned_payload_tabs.addTab(self.pinned_payload_details, self.tr("Сводка"))

        self.pinned_payload_browser = StructuredPayloadBrowser(self)
        self.pinned_payload_tabs.addTab(self.pinned_payload_browser, self.tr("Таблица"))
        pinned_layout.addWidget(self.pinned_payload_tabs, 1)

        self.inspectors_tabs.addTab(current_tab, self.tr("Текущее"))
        self.inspectors_tabs.addTab(pinned_tab, self.tr("Закреплённое"))

        selection_previews = QWidget(self)
        selection_previews_layout = QVBoxLayout(selection_previews)
        selection_previews_layout.setContentsMargins(0, 0, 0, 0)
        selection_previews_layout.setSpacing(6)
        self.selection_preview_title = QLabel(self.tr("Разделённый предпросмотр"), self)
        selection_previews_layout.addWidget(self.selection_preview_title)

        preview_row = QHBoxLayout()
        preview_row.setSpacing(6)
        selection_previews_layout.addLayout(preview_row)

        current_preview_col = QVBoxLayout()
        current_preview_col.setSpacing(4)
        self.current_preview_title = QLabel(self.tr("Текущее"), self)
        current_preview_col.addWidget(self.current_preview_title)
        self.selection_preview = QLabel(self)
        self.selection_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.selection_preview.setFrameShape(QFrame.Shape.StyledPanel)
        self.selection_preview.setMinimumHeight(120)
        current_preview_col.addWidget(self.selection_preview, 1)
        preview_row.addLayout(current_preview_col, 1)

        pinned_preview_col = QVBoxLayout()
        pinned_preview_col.setSpacing(4)
        self.pinned_preview_title = QLabel(self.tr("Закреплённое"), self)
        pinned_preview_col.addWidget(self.pinned_preview_title)
        self.pinned_preview = QLabel(self)
        self.pinned_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.pinned_preview.setFrameShape(QFrame.Shape.StyledPanel)
        self.pinned_preview.setMinimumHeight(120)
        pinned_preview_col.addWidget(self.pinned_preview, 1)
        preview_row.addLayout(pinned_preview_col, 1)
        inspectors_layout.addWidget(selection_previews)

        results_panel = QWidget(self.preview_dock)
        results_layout = QVBoxLayout(results_panel)
        results_layout.setContentsMargins(6, 6, 6, 6)
        results_layout.setSpacing(6)
        results_header = QHBoxLayout()
        results_header.setSpacing(6)
        self.results_title = QLabel(self.tr("Результаты графа"), results_panel)
        results_header.addWidget(self.results_title)
        results_header.addStretch()
        self.open_runtime_btn = QToolButton(results_panel)
        self.open_runtime_btn.setObjectName("CVGraphOpenAdvancedRuntime")
        self.open_runtime_btn.setText(self.tr("Подробнее…"))
        self.open_runtime_btn.setToolTip(self.tr("Подробности запуска"))
        self.open_runtime_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.open_runtime_btn.setPopupMode(
            QToolButton.ToolButtonPopupMode.MenuButtonPopup
        )
        self.runtime_actions_menu = QMenu(self.open_runtime_btn)
        self.open_run_inspection_action = self.runtime_actions_menu.addAction(
            self.tr("Открыть «Запуск и проверка»")
        )
        self.open_runtime_btn.setMenu(self.runtime_actions_menu)
        results_header.addWidget(self.open_runtime_btn)
        results_layout.addLayout(results_header)
        self.result_previews = StepPreviewsPanel(results_panel)
        self.result_previews.setObjectName("CVGraphResultPreviews")
        results_layout.addWidget(self.result_previews, 1)
        self.preview_dock.setWidget(results_panel)
        result_minimum_width = max(
            results_header.minimumSize().width(),
            self.result_previews.minimumWidth(),
        ) + results_layout.contentsMargins().left() + results_layout.contentsMargins().right()
        results_panel.setMinimumWidth(result_minimum_width)
        self.preview_dock.setMinimumWidth(result_minimum_width)

        self.runtime_title = QLabel(self.tr("Последняя трасса выполнения"), self)
        runtime_layout.addWidget(self.runtime_title)

        runtime_nav = QHBoxLayout()
        runtime_nav.setSpacing(6)
        runtime_layout.addLayout(runtime_nav)

        self.runtime_step_first_btn = QPushButton(self.tr("В начало"), self)
        self.runtime_step_prev_btn = QPushButton(self.tr("Назад"), self)
        self.runtime_step_next_btn = QPushButton(self.tr("Вперёд"), self)
        self.runtime_step_method_btn = QPushButton(self.tr("Следующий шаг"), self)
        self.runtime_step_control_btn = QPushButton(self.tr("Следующий контроль"), self)
        self.runtime_step_warn_btn = QPushButton(self.tr("Следующее предупреждение"), self)
        self.runtime_step_error_btn = QPushButton(self.tr("Следующая ошибка"), self)
        self.runtime_step_full_btn = QPushButton(self.tr("Полностью"), self)
        self.runtime_step_label = QLabel(self.tr("Полная трасса выполнения"), self)
        self.runtime_step_label.setWordWrap(True)
        runtime_nav.addWidget(self.runtime_step_first_btn)
        runtime_nav.addWidget(self.runtime_step_prev_btn)
        runtime_nav.addWidget(self.runtime_step_next_btn)
        runtime_nav.addWidget(self.runtime_step_method_btn)
        runtime_nav.addWidget(self.runtime_step_control_btn)
        runtime_nav.addWidget(self.runtime_step_warn_btn)
        runtime_nav.addWidget(self.runtime_step_error_btn)
        runtime_nav.addWidget(self.runtime_step_full_btn)
        runtime_nav.addWidget(self.runtime_step_label, 1)

        runtime_pin_bar = QHBoxLayout()
        runtime_pin_bar.setSpacing(6)
        runtime_layout.addLayout(runtime_pin_bar)

        self.runtime_step_pin_btn = QPushButton(self.tr("Закрепить шаг"), self)
        self.runtime_step_jump_btn = QPushButton(self.tr("Перейти к закреплённому"), self)
        self.runtime_step_clear_pin_btn = QPushButton(self.tr("Снять закрепление шага"), self)
        self.runtime_pinned_step_label = QLabel(self.tr("Закреплённый шаг отсутствует"), self)
        self.runtime_pinned_step_label.setWordWrap(True)
        runtime_pin_bar.addWidget(self.runtime_step_pin_btn)
        runtime_pin_bar.addWidget(self.runtime_step_jump_btn)
        runtime_pin_bar.addWidget(self.runtime_step_clear_pin_btn)
        runtime_pin_bar.addWidget(self.runtime_pinned_step_label, 1)

        runtime_scrub_bar = QHBoxLayout()
        runtime_scrub_bar.setSpacing(6)
        runtime_layout.addLayout(runtime_scrub_bar)

        self.runtime_scrubber_title = QLabel(self.tr("Прокрутка трассы"), self)
        self.runtime_step_scrubber = QSlider(Qt.Orientation.Horizontal, self)
        self.runtime_step_scrubber.setEnabled(False)
        self.runtime_step_scrubber.setSingleStep(1)
        self.runtime_step_scrubber.setPageStep(1)
        self.runtime_step_scrubber.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.runtime_step_scrubber.setTickInterval(1)
        self.runtime_step_scrubber.setToolTip(
            self.tr("Прокручивайте трассу. Позиция 0 показывает полную трассу выполнения.")
        )
        self.runtime_scrubber_value = QLabel(self.tr("Полностью"), self)
        self.runtime_scrubber_value.setMinimumWidth(80)
        runtime_scrub_bar.addWidget(self.runtime_scrubber_title)
        runtime_scrub_bar.addWidget(self.runtime_step_scrubber, 1)
        runtime_scrub_bar.addWidget(self.runtime_scrubber_value)

        self.runtime_debug = QPlainTextEdit(self)
        self.runtime_debug.setReadOnly(True)
        self.runtime_debug.setPlaceholderText(self.tr("Примените граф обработки, чтобы просмотреть решения по шагам"))
        runtime_layout.addWidget(self.runtime_debug, 1)

        self.runtime_diff_title = QLabel(self.tr("Разница шага / пояснение"), self)
        runtime_layout.addWidget(self.runtime_diff_title)

        self.runtime_diff = QPlainTextEdit(self)
        self.runtime_diff.setReadOnly(True)
        self.runtime_diff.setPlaceholderText(self.tr("Выберите шаг выполнения, чтобы посмотреть изменения данных и пояснение ветвлений"))
        runtime_layout.addWidget(self.runtime_diff, 1)

        self.runtime_pinned_title = QLabel(self.tr("Закреплённый шаг / сравнение"), self)
        runtime_layout.addWidget(self.runtime_pinned_title)

        self.runtime_pinned_details = QPlainTextEdit(self)
        self.runtime_pinned_details.setReadOnly(True)
        self.runtime_pinned_details.setPlaceholderText(
            self.tr("Закрепите шаг выполнения, чтобы сравнить его с выбранным шагом трассы.")
        )
        runtime_layout.addWidget(self.runtime_pinned_details, 1)

        self.runtime_point_prompt_title = QLabel(self.tr("Контекст point-prompt при выполнении"), self)
        runtime_layout.addWidget(self.runtime_point_prompt_title)

        self.runtime_point_prompt_details = QPlainTextEdit(self)
        self.runtime_point_prompt_details.setReadOnly(True)
        self.runtime_point_prompt_details.setPlaceholderText(
            self.tr("Контекст point-prompt для текущего шага трассы появится здесь.")
        )
        runtime_layout.addWidget(self.runtime_point_prompt_details, 1)

        self.runtime_preview_title = QLabel(self.tr("История предпросмотра шагов выполнения"), self)
        runtime_layout.addWidget(self.runtime_preview_title)

        runtime_preview_row = QHBoxLayout()
        runtime_preview_row.setSpacing(6)
        runtime_layout.addLayout(runtime_preview_row)

        runtime_current_preview_col = QVBoxLayout()
        runtime_current_preview_col.setSpacing(4)
        self.runtime_current_preview_title = QLabel(self.tr("Текущий шаг"), self)
        runtime_current_preview_col.addWidget(self.runtime_current_preview_title)
        self.runtime_current_preview = QLabel(self)
        self.runtime_current_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.runtime_current_preview.setFrameShape(QFrame.Shape.StyledPanel)
        self.runtime_current_preview.setMinimumHeight(120)
        runtime_current_preview_col.addWidget(self.runtime_current_preview, 1)
        runtime_preview_row.addLayout(runtime_current_preview_col, 1)

        runtime_pinned_preview_col = QVBoxLayout()
        runtime_pinned_preview_col.setSpacing(4)
        self.runtime_pinned_preview_title = QLabel(self.tr("Закреплённый шаг"), self)
        runtime_pinned_preview_col.addWidget(self.runtime_pinned_preview_title)
        self.runtime_pinned_preview = QLabel(self)
        self.runtime_pinned_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.runtime_pinned_preview.setFrameShape(QFrame.Shape.StyledPanel)
        self.runtime_pinned_preview.setMinimumHeight(120)
        runtime_pinned_preview_col.addWidget(self.runtime_pinned_preview, 1)
        runtime_preview_row.addLayout(runtime_pinned_preview_col, 1)

        self.validation_nav_title = QLabel(self.tr("Навигатор проверки"), self)
        analysis_layout.addWidget(self.validation_nav_title)

        validation_nav_bar = QHBoxLayout()
        validation_nav_bar.setSpacing(6)
        analysis_layout.addLayout(validation_nav_bar)

        self.validation_next_blocker_btn = QPushButton(self.tr("Следующий блокер"), self)
        self.validation_next_warning_btn = QPushButton(self.tr("Следующее предупреждение"), self)
        self.validation_next_note_btn = QPushButton(self.tr("Следующая заметка"), self)
        self.validation_focus_label = QLabel(self.tr("Проверка не выбрана"), self)
        self.validation_focus_label.setWordWrap(True)
        validation_nav_bar.addWidget(self.validation_next_blocker_btn)
        validation_nav_bar.addWidget(self.validation_next_warning_btn)
        validation_nav_bar.addWidget(self.validation_next_note_btn)
        validation_nav_bar.addWidget(self.validation_focus_label, 1)

        self.validation_focus_details = QPlainTextEdit(self)
        self.validation_focus_details.setReadOnly(True)
        self.validation_focus_details.setPlaceholderText(
            self.tr("Здесь появятся findings проверки, когда в графе будут блокеры, предупреждения или заметки.")
        )
        analysis_layout.addWidget(self.validation_focus_details, 1)

        self.graph_search_title = QLabel(self.tr("Поиск по графу"), self)
        analysis_layout.addWidget(self.graph_search_title)

        graph_search_bar = QHBoxLayout()
        graph_search_bar.setSpacing(6)
        analysis_layout.addLayout(graph_search_bar)

        self.graph_search_input = QLineEdit(self)
        self.graph_search_input.setClearButtonEnabled(True)
        self.graph_search_input.setPlaceholderText(
            self.tr("Поиск узлов. Примеры: ocr kind:mask state:error severity:blocker warning:fallback")
        )
        self.graph_search_prev_btn = QPushButton(self.tr("Предыдущее совпадение"), self)
        self.graph_search_next_btn = QPushButton(self.tr("Следующее совпадение"), self)
        self.graph_search_count_label = QLabel(self.tr("Поиск не выполнен"), self)
        self.graph_search_count_label.setWordWrap(True)
        graph_search_bar.addWidget(self.graph_search_input, 1)
        graph_search_bar.addWidget(self.graph_search_prev_btn)
        graph_search_bar.addWidget(self.graph_search_next_btn)
        graph_search_bar.addWidget(self.graph_search_count_label)

        self.graph_search_details = QPlainTextEdit(self)
        self.graph_search_details.setReadOnly(True)
        self.graph_search_details.setPlaceholderText(
            self.tr("Здесь появятся совпадения и причины поиска по графу.")
        )
        analysis_layout.addWidget(self.graph_search_details, 1)

        self.recommended_actions_title = QLabel(self.tr("Рекомендуемые действия"), self)
        analysis_layout.addWidget(self.recommended_actions_title)

        self.recommended_actions_hint = QLabel(self)
        self.recommended_actions_hint.setWordWrap(True)
        analysis_layout.addWidget(self.recommended_actions_hint)

        self.recommended_action_buttons: list[QPushButton] = []
        for index in range(5):
            button = QPushButton(self)
            button.setVisible(False)
            button.clicked.connect(
                lambda _checked=False, action_index=index: self._trigger_recommended_action(action_index)
            )
            analysis_layout.addWidget(button)
            self.recommended_action_buttons.append(button)

        self.summary_title = QLabel(self.tr("Сводка графа обработки"), self)
        analysis_layout.addWidget(self.summary_title)

        self.summary = QPlainTextEdit(self)
        self.summary.setReadOnly(True)
        self.summary.setPlaceholderText(self.tr("Сводка проверки графа обработки"))
        analysis_layout.addWidget(self.summary, 1)

        self.resync_btn.clicked.connect(self.resyncRequested.emit)
        self.quick_add_btn.clicked.connect(self._open_quick_add_dialog)
        self.snippets_btn.clicked.connect(self._open_snippet_dialog)
        self.add_node_btn.clicked.connect(self._on_add_node_clicked)
        self.add_group_btn.clicked.connect(self._open_add_comment_frame_dialog)
        self.delete_node_btn.clicked.connect(self._delete_selected_items)
        self.apply_suggested_fix_btn.clicked.connect(self._apply_selected_node_suggested_fix)
        self.pin_current_btn.clicked.connect(self._pin_current_selection)
        self.swap_pin_btn.clicked.connect(self._swap_pinned_selection)
        self.clear_pin_btn.clicked.connect(self._clear_pinned_selection)
        self.open_runtime_btn.clicked.connect(self.reveal_runtime_dock)
        self.open_run_inspection_action.triggered.connect(
            self._open_run_inspection
        )
        self.result_previews.stage_selected.connect(self._on_result_preview_stage_selected)
        self.changed.connect(lambda: self._mark_result_previews_stale(True))
        self.runtime_step_first_btn.clicked.connect(self._runtime_step_to_first)
        self.runtime_step_prev_btn.clicked.connect(self._runtime_step_previous)
        self.runtime_step_next_btn.clicked.connect(self._runtime_step_next)
        self.runtime_step_method_btn.clicked.connect(self._runtime_step_next_method)
        self.runtime_step_control_btn.clicked.connect(self._runtime_step_next_control)
        self.runtime_step_warn_btn.clicked.connect(self._runtime_step_next_warning)
        self.runtime_step_error_btn.clicked.connect(self._runtime_step_next_error)
        self.runtime_step_full_btn.clicked.connect(self._runtime_step_full)
        self.runtime_step_pin_btn.clicked.connect(self._pin_current_runtime_step)
        self.runtime_step_jump_btn.clicked.connect(self._jump_to_pinned_runtime_step)
        self.runtime_step_clear_pin_btn.clicked.connect(self._clear_pinned_runtime_step)
        self.runtime_step_scrubber.valueChanged.connect(self._on_runtime_scrubber_changed)
        self.connect_nodes_btn.clicked.connect(self._on_connect_nodes_clicked)
        self.disconnect_edge_btn.clicked.connect(self._on_disconnect_edge_clicked)
        self.undo_btn.clicked.connect(self._undo_history)
        self.redo_btn.clicked.connect(self._redo_history)
        self.zoom_fit_btn.clicked.connect(self._on_zoom_fit_clicked)
        self.workspace_settings_btn.clicked.connect(self._open_workspace_settings_dialog)
        self.auto_layout_btn.clicked.connect(self._on_auto_layout_clicked)
        self.repair_btn.clicked.connect(self._open_repair_menu)
        self.exportability_btn.clicked.connect(self._show_linear_export_status)
        self.apply_to_linear_btn.clicked.connect(self.applyLinearRequested.emit)
        self._advanced_actions_btn.toggled.connect(self._set_advanced_actions_visible)
        self.validation_next_blocker_btn.clicked.connect(lambda: self._jump_to_next_validation_finding("blocker"))
        self.validation_next_warning_btn.clicked.connect(lambda: self._jump_to_next_validation_finding("warning"))
        self.validation_next_note_btn.clicked.connect(lambda: self._jump_to_next_validation_finding("note"))
        self.graph_search_input.textChanged.connect(self._on_graph_search_changed)
        self.graph_search_input.returnPressed.connect(self._focus_next_graph_search_match)
        self.graph_search_prev_btn.clicked.connect(self._focus_previous_graph_search_match)
        self.graph_search_next_btn.clicked.connect(self._focus_next_graph_search_match)
        self.graph_view.changed.connect(self._on_graph_view_changed)
        self.execution_family_box.currentIndexChanged.connect(
            self._on_execution_family_changed
        )
        self.graph_view.selectionChanged.connect(self._on_graph_view_selection_changed)
        self.graph_view.selectionChanged.connect(
            lambda _node_id: self._sync_result_preview_selection()
        )
        self.graph_view.nodeMoveCommitted.connect(self._on_graph_view_nodes_moved)
        self.graph_view.nodeResizeCommitted.connect(self._on_graph_view_nodes_resized)
        self.graph_view.nodeSettingsRequested.connect(self._open_node_settings_dialog)
        self.graph_view.connectionRequested.connect(self._on_graph_view_connection_requested)
        self.graph_view.connectionDetachRequested.connect(self._on_graph_view_connection_detach_requested)
        self.graph_view.connectionReconnectRequested.connect(self._on_graph_view_connection_reconnect_requested)
        self.graph_view.nodeContextMenuRequested.connect(self._on_graph_view_node_context_menu)
        self.graph_view.edgeContextMenuRequested.connect(self._on_graph_view_edge_context_menu)
        self.graph_view.commentFrameContextMenuRequested.connect(self._on_graph_view_comment_frame_context_menu)
        self.graph_view.canvasContextMenuRequested.connect(self._on_graph_view_canvas_context_menu)
        self.graph_view.canvasQuickAddRequested.connect(self._on_graph_view_quick_add_requested)
        self.graph_view.commentFrameMoveCommitted.connect(self._on_graph_view_comment_frames_moved)
        self.graph_view.commentFrameResizeCommitted.connect(self._on_graph_view_comment_frames_resized)
        if self._panel is not None:
            try:
                getattr(self._panel, "result_ready").connect(self._on_panel_result_ready)
            except Exception as exc:
                logger.debug("Method-flow host widget: failed to connect panel.result_ready", exc_info=exc)
            try:
                getattr(self._panel, "result_ready").connect(
                    self._mark_graph_result_refresh_pending
                )
            except Exception as exc:
                logger.debug(
                    "Method-flow host widget: failed to track panel.result_ready",
                    exc_info=exc,
                )

        registrar = getattr(
            getattr(self._panel, "mw", None),
            "_register_method_flow_history",
            None,
        )
        if callable(registrar):
            registrar(self)
        self._configure_accessibility()
        self._install_shortcuts()
        # Initial editor creation is an explicit graph-authoring boundary.
        # Ordinary refresh_view() must remain read-only for the authored spec.
        self._ensure_required_nodes()
        self._apply_node_layout_defaults_to_graph()
        self._committed_graph_spec = clone_graph_spec(self._graph_spec)
        self._history.reset(
            self._committed_graph_spec,
            message=self.tr("Текущий граф"),
            origin="system",
            operation="initialize_graph",
        )
        self.graph_view.set_graph_spec(self._graph_spec)
        self._refresh_info_label()
        self.refresh_view()
        self._refresh_result_previews_from_snapshot(force=True)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        # A result can arrive via MCP while another tab owns the visible area.
        # Consume the pending trace before the first paint of the graph.
        self._flush_runtime_ui_refresh()

    def set_graph_spec(
        self,
        spec: GraphSpec,
        *,
        record_history: bool = False,
        history_origin: str = "system",
        history_operation: str = "replace_graph",
        history_message: str = "",
    ) -> None:
        """Compatibility facade; new callers should choose an explicit API."""

        if not record_history:
            self.import_graph_spec(
                spec,
                mutation_origin=history_origin,
                mutation_operation=history_operation,
            )
            return
        identity_policy = (
            GraphIdentityPolicy.REPLACE
            if str(getattr(spec, "spec_id", "") or "")
            != str(self._committed_graph_spec.spec_id or "")
            else GraphIdentityPolicy.PRESERVE
        )
        prepared = self._commit_graph_candidate(
            spec or GraphSpec(),
            base_spec=self._committed_graph_spec,
            message=history_message or (
                self.tr("Изменение графа")
                if record_history
                else self.tr("Текущий граф")
            ),
            origin=history_origin,
            operation=history_operation,
            identity_policy=identity_policy,
            record_history=record_history,
            reset_history=False,
            reconcile_contracts=True,
            apply_layout_defaults=True,
            ensure_required_nodes=True,
            post_commit=self._refresh_graph_commit_ui,
        )
        if prepared.changed:
            self.changed.emit()

    def _refresh_graph_commit_ui(self) -> None:
        """Refresh graph UI inside the authority commit rollback boundary."""

        self._refresh_info_label()
        self.refresh_view()

    def hydrate_graph_spec(
        self,
        spec: GraphSpec,
        *,
        mutation_origin: str = "persistence",
        mutation_operation: str = "hydrate_graph",
    ) -> None:
        """Hydrate an exact authored snapshot and reset local history."""

        candidate = spec or GraphSpec()
        policy = (
            GraphIdentityPolicy.REPLACE
            if str(candidate.spec_id or "")
            != str(self._committed_graph_spec.spec_id or "")
            else GraphIdentityPolicy.PRESERVE
        )
        prepared = self._commit_graph_candidate(
            candidate,
            message=self.tr("Текущий граф"),
            origin=mutation_origin,
            operation=mutation_operation,
            identity_policy=policy,
            record_history=False,
            reset_history=True,
            post_commit=self._refresh_graph_commit_ui,
        )
        if prepared.changed:
            self.changed.emit()

    def restore_authoring_snapshot(self, spec: GraphSpec) -> None:
        """Rebind an exact ordinary draft, invalidating temporary dialog bases."""
        from ..authoring_scope import active_authoring_scope
        scope = active_authoring_scope(self._panel)
        if scope is None or not scope.binding:
            raise RuntimeError("Exact draft restoration requires a binding authoring scope.")
        snapshot = clone_graph_spec(spec)
        previous = (clone_graph_spec(self._committed_graph_spec), clone_graph_spec(self._graph_spec),
                    self._graph_authority_generation, self._connection_impact_cache)
        try:
            self._committed_graph_spec = clone_graph_spec(snapshot)
            self._graph_spec = clone_graph_spec(snapshot)
            self._graph_authority_generation += 1
            self._connection_impact_cache = {}
            self.graph_view.set_graph_spec(self._graph_spec)
            self._refresh_graph_commit_ui()
        except Exception:
            (self._committed_graph_spec, self._graph_spec, self._graph_authority_generation,
             self._connection_impact_cache) = previous
            self.graph_view.set_graph_spec(self._graph_spec)
            self._refresh_graph_commit_ui()
            raise
        self.changed.emit()

    def import_graph_spec(
        self,
        spec: GraphSpec,
        *,
        mutation_origin: str = "import",
        mutation_operation: str = "import_graph",
    ) -> None:
        """Import/migrate a graph through explicit catalog/UI normalization."""

        candidate = spec or GraphSpec()
        policy = (
            GraphIdentityPolicy.REPLACE
            if str(candidate.spec_id or "")
            != str(self._committed_graph_spec.spec_id or "")
            else GraphIdentityPolicy.PRESERVE
        )
        prepared = self._commit_graph_candidate(
            candidate,
            message=self.tr("Текущий граф"),
            origin=mutation_origin,
            operation=mutation_operation,
            identity_policy=policy,
            record_history=False,
            reset_history=True,
            reconcile_contracts=True,
            apply_layout_defaults=True,
            ensure_required_nodes=True,
            post_commit=self._refresh_graph_commit_ui,
        )
        if prepared.changed:
            self.changed.emit()

    def apply_graph_spec_transition(
        self,
        spec: GraphSpec,
        *,
        expected_spec_id: str,
        expected_revision,
        expected_semantic_digest: str,
        mutation_origin: str = "agent",
        mutation_operation: str = "apply_graph_spec_transition",
        mutation_message: str = "",
        mutation_identity_policy: GraphIdentityPolicy | str | None = None,
        expected_authority_generation: int | None = None,
    ) -> None:
        identity_policy = mutation_identity_policy
        if identity_policy is None:
            normalized_operation = str(mutation_operation or "").strip()
            identity_policy = (
                GraphIdentityPolicy.REPLACE
                if normalized_operation in {
                    "cv.create_graph_draft",
                    "revert:cv.create_graph_draft",
                }
                else GraphIdentityPolicy.PRESERVE
            )
        expectation = GraphMutationExpectation(
            spec_id=str(expected_spec_id or ""),
            revision=(
                expected_revision.to_dict()
                if hasattr(expected_revision, "to_dict")
                else dict(expected_revision or {})
            ),
            semantic_digest=str(expected_semantic_digest or ""),
            authority_generation=expected_authority_generation,
        )
        prepared = self._commit_graph_candidate(
            spec or GraphSpec(),
            base_spec=self._committed_graph_spec,
            message=mutation_message or self.tr("Изменение графа"),
            origin=mutation_origin,
            operation=mutation_operation,
            identity_policy=identity_policy,
            expectation=expectation,
            record_history=True,
            post_commit=self._refresh_graph_commit_ui,
        )
        if prepared.changed:
            self.changed.emit()

    def mutate_graph_spec(
        self,
        mutator: Callable[[GraphSpec], object],
        *,
        mutation_origin: str = "ui",
        mutation_operation: str = "mutate_graph_spec",
        mutation_message: str = "",
    ):
        """Apply one identity-preserving mutation to an isolated candidate."""

        if not callable(mutator):
            raise TypeError("Graph mutator must be callable.")
        isolated = self._graph_mutation_service.mutate(
            self._committed_graph_spec,
            mutator,
            request=GraphMutationRequest(
                origin=mutation_origin,
                operation=mutation_operation,
                identity_policy=GraphIdentityPolicy.PRESERVE,
            ),
            authority_generation=self._graph_authority_generation,
        )
        prepared = self._commit_graph_candidate(
            isolated.result_spec,
            base_spec=self._committed_graph_spec,
            message=mutation_message or self.tr("Изменение графа"),
            origin=mutation_origin,
            operation=mutation_operation,
            identity_policy=GraphIdentityPolicy.PRESERVE,
            record_history=True,
            prepared_mutation=isolated,
            post_commit=self._refresh_graph_commit_ui,
        )
        if prepared.changed:
            self.changed.emit()
        return prepared

    def _refresh_execution_family_banner(self) -> None:
        family = str(self._graph_spec.execution_family or "frame").strip().lower()
        family_index = self.execution_family_box.findData(family)
        if family_index >= 0 and self.execution_family_box.currentIndex() != family_index:
            self._changing_execution_family = True
            try:
                self.execution_family_box.setCurrentIndex(family_index)
            finally:
                self._changing_execution_family = False
        if family == "frame":
            self.execution_family_label.setText(
                self.tr(
                    "Семейство выполнения: покадровое. Граф совместим с обработкой "
                    "текущего кадра и последовательного диапазона."
                )
            )
            self.execution_family_label.setStyleSheet(
                "QLabel { padding: 5px 8px; border: 1px solid #52606d; border-radius: 4px; }"
            )
            return

        stateful_count = 0
        temporal_kinds = {"frame_stream", "window", "series", "event_stream"}
        for node in self._graph_spec.nodes or []:
            metadata = dict(getattr(node, "metadata", {}) or {})
            ports = tuple(getattr(node, "inputs", ()) or ()) + tuple(
                getattr(node, "outputs", ()) or ()
            )
            if bool(metadata.get("temporal_stateful") or metadata.get("stateful")) or any(
                str(getattr(port, "kind", "") or "").strip().lower() in temporal_kinds
                for port in ports
            ):
                stateful_count += 1
        self.execution_family_label.setText(
            self.tr(
                "Семейство выполнения: temporal/video. Состояние сохраняется между кадрами; "
                "линейный экспорт недоступен. Stateful-узлов: {count}."
            ).format(count=stateful_count)
        )
        self.execution_family_label.setStyleSheet(
            "QLabel { padding: 5px 8px; border: 1px solid #b7791f; "
            "border-radius: 4px; background: #3b2f16; color: #ffe6a7; }"
        )

    @Slot()
    def _on_execution_family_changed(self) -> None:
        if self._changing_execution_family:
            return
        family = str(self.execution_family_box.currentData() or "frame")
        if family == self._graph_spec.execution_family:
            return
        candidate = clone_graph_spec(self._committed_graph_spec)
        candidate.execution_family = family
        self._commit_graph_candidate(
            candidate,
            base_spec=self._committed_graph_spec,
            message="Change execution family",
            origin="ui",
            operation="change_execution_family",
            identity_policy=GraphIdentityPolicy.PRESERVE,
            record_history=True,
            apply_layout_defaults=True,
            ensure_required_nodes=True,
        )
        self.set_status_message(
            self.tr("Семейство выполнения изменено: {family}").format(family=family)
        )
        self.refresh_view()
        self.changed.emit()

    def feedback_authoring_metadata(self, kind, identifier, direction, port_key, source):
        from screen_selector.cv.context_feedback.snapshot import authoring_metadata

        return authoring_metadata(self._committed_graph_spec, kind, identifier, direction, port_key, source)

    @property
    def committed_spec(self) -> GraphSpec:
        """The scheme itself, for reading only."""
        return self._committed_graph_spec

    def get_graph_spec(self) -> GraphSpec:
        return clone_graph_spec(self._committed_graph_spec)

    def get_graph_authority_generation(self) -> int:
        return int(self._graph_authority_generation)

    def bind_pipeline_spec(self, spec: PipelineSpec) -> None:
        self._pending_pipeline_spec = spec or PipelineSpec()

    def import_pipeline_spec(self, spec: PipelineSpec) -> None:
        self.import_graph_spec(
            pipeline_spec_to_graph_spec(spec or PipelineSpec()),
            mutation_operation="import_linear_pipeline",
        )

    def export_graph_to_pipeline(self) -> GraphToPipelineConversion:
        return graph_spec_to_pipeline_spec(self._committed_graph_spec)

    def set_status_message(self, message: str) -> None:
        self._status_message = str(message or "").strip()
        self._refresh_state_label()

    def reveal_results_dock(self) -> None:
        """Reveal the embedded graph results and keep the graph in view."""

        self.preview_dock.show()
        self.preview_dock.raise_()
        if not self.graph_view.get_selected_node_id() and self.result_previews.stages:
            self.result_previews.select_stage(
                self.result_previews.stages[0].stage_id,
                emit=False,
            )
        result_width = max(
            self.preview_dock.minimumWidth(),
            int(self._dock_host.width() * 0.35),
        )
        self._dock_host.resizeDocks(
            [self.preview_dock],
            [result_width],
            Qt.Orientation.Horizontal,
        )

    def reveal_runtime_dock(self) -> None:
        """Open the detailed runtime inspector without replacing graph results."""

        self.runtime_dock.show()
        self.runtime_dock.raise_()

    def _open_run_inspection(self) -> None:
        from ..stage_gallery_launcher import open_stage_run_inspection

        open_stage_run_inspection(
            panel=self._panel,
            parent=self,
            source="graph",
        )

    def _sync_result_preview_selection(self) -> None:
        select_stage = getattr(self.result_previews, "select_stage", None)
        if not callable(select_stage):
            return
        select_stage(self.graph_view.get_selected_node_id(), emit=False)

    def _on_result_preview_stage_selected(self, stage_id: str) -> None:
        self.graph_view.select_node(str(stage_id or ""))

    def _mark_graph_result_refresh_pending(self, *_args) -> None:
        self._runtime_result_refresh_pending = True

    def panel_toggle_actions(self) -> tuple:
        return tuple(dock.toggleViewAction() for dock in self._dock_panels)

    def set_panel_header_visible(self, visible: bool) -> None:
        self._dock_toolbar.setVisible(bool(visible))

    def withhold_advanced_actions(self, *buttons) -> None:
        """Drop actions the embedding editor does not offer; toggling never reveals them."""
        self._advanced_action_buttons = tuple(
            button for button in self._advanced_action_buttons if button not in buttons
        )
        for button in buttons:
            button.hide()

    def _set_advanced_actions_visible(self, visible: bool) -> None:
        restore_focus = not visible and any(button.hasFocus() for button in self._advanced_action_buttons)
        for button in self._advanced_action_buttons:
            button.setVisible(bool(visible))
        self._actions_scroll.setVisible(bool(visible))
        actions_panel = self._actions_scroll.widget()
        actions_panel.setMinimumWidth(0)
        refresh_scroll_area_content_size(actions_panel, preserve_vertical=False, preserve_horizontal=True)
        label = self.tr("Скрыть дополнительные действия") if visible else self.tr("Дополнительные действия")
        self._advanced_actions_btn.setText(label)
        self._advanced_actions_btn.setAccessibleName(label)
        if restore_focus:
            self._advanced_actions_btn.setFocus(Qt.FocusReason.TabFocusReason)

    def retranslate_ui(self) -> None:
        self._status_message = ""
        self.controls_dock.setWindowTitle(self.tr("Управление"))
        self.inspectors_dock.setWindowTitle(self.tr("Инспекторы"))
        self.preview_dock.setWindowTitle(self.tr("Результаты"))
        self.runtime_dock.setWindowTitle(self.tr("Трасса выполнения"))
        self.analysis_dock.setWindowTitle(self.tr("Проверка и поиск"))
        info_text = self.tr(
            "Соедините выход шага со входом следующего узла и с выбранным результатом. "
            "Ветви вне результата и предпросмотра не выполняются."
        )
        self._info_base_text = str(info_text or "")
        self.info_label.setText(info_text)
        self._refresh_execution_family_banner()

        self.title_label.setText(self.tr("Граф обработки (экспериментальный)"))
        self.execution_family_title.setText(self.tr("Выполнение"))
        frame_index = self.execution_family_box.findData("frame")
        temporal_index = self.execution_family_box.findData("temporal")
        if frame_index >= 0:
            self.execution_family_box.setItemText(frame_index, self.tr("Покадровое"))
        if temporal_index >= 0:
            self.execution_family_box.setItemText(temporal_index, self.tr("Temporal / Video"))
        self.resync_btn.setText(self.tr("Перестроить из линейного"))
        self.quick_add_btn.setText(self.tr("Добавить операцию"))
        self.inspect_output_btn.setText(self.tr("Проверить выход…"))
        self.quick_add_btn.setToolTip(self.tr("Найти операцию или узел · Ctrl+Пробел"))
        self.zoom_fit_btn.setToolTip(self.tr("Показать весь граф · Ctrl+0"))
        self.navigation_hint.setText(self.tr("Ctrl + колесо: масштаб · Пробел + перетаскивание: перемещение · Ctrl+Пробел: добавить шаг"))
        self.snippets_btn.setText(self.tr("Фрагменты"))
        self.add_node_btn.setText(self.tr("Добавить узел"))
        self.add_group_btn.setText(self.tr("Добавить группу"))
        self.delete_node_btn.setText(self.tr("Удалить выбранное"))
        self.connect_nodes_btn.setText(self.tr("Соединить"))
        self.disconnect_edge_btn.setText(self.tr("Разъединить"))
        self.undo_btn.setText(self.tr("Отменить"))
        self.redo_btn.setText(self.tr("Повторить"))
        self.zoom_fit_btn.setText(self.tr("Уместить"))
        self.workspace_settings_btn.setText(self.tr("Настройки модуля"))
        self.auto_layout_btn.setText(self.tr("Автораскладка"))
        self.repair_btn.setText(self.tr("Починить граф"))
        self.exportability_btn.setText(self.tr("Проверить экспорт в линейный"))
        self.apply_to_linear_btn.setText(self.tr("Применить к линейному"))
        self._set_advanced_actions_visible(self._advanced_actions_btn.isChecked())

        self.runtime_legend.setText(build_runtime_legend_html())
        self.selection_title.setText(self.tr("Инспекторы"))
        self.pin_current_btn.setText(self.tr("Закрепить текущее"))
        self.swap_pin_btn.setText(self.tr("Поменять"))
        self.clear_pin_btn.setText(self.tr("Снять закрепление"))

        self.current_title.setText(self.tr("Выбранный элемент"))
        self.apply_suggested_fix_btn.setText(self.tr("Применить предложенное исправление"))
        self.node_details.setPlaceholderText(self.tr("Выберите узел или соединение в графе обработки"))
        self.payload_title.setText(self.tr("Данные payload выбранного элемента"))
        self.payload_details.setPlaceholderText(self.tr("Структурированные данные payload для текущего выбора"))
        self.payload_tabs.setTabText(0, self.tr("Сводка"))
        self.payload_tabs.setTabText(1, self.tr("Таблица"))

        self.pinned_title.setText(self.tr("Закреплённый элемент"))
        self.pinned_details.setPlaceholderText(self.tr("Закрепите узел, связь или frame комментария, чтобы сравнить его здесь"))
        self.pinned_payload_title.setText(self.tr("Данные payload закреплённого элемента"))
        self.pinned_payload_details.setPlaceholderText(self.tr("Структурированные данные payload для закреплённого элемента"))
        self.pinned_payload_tabs.setTabText(0, self.tr("Сводка"))
        self.pinned_payload_tabs.setTabText(1, self.tr("Таблица"))
        self.inspectors_tabs.setTabText(0, self.tr("Текущее"))
        self.inspectors_tabs.setTabText(1, self.tr("Закреплённое"))

        self.selection_preview_title.setText(self.tr("Разделённый предпросмотр"))
        self.current_preview_title.setText(self.tr("Текущее"))
        self.pinned_preview_title.setText(self.tr("Закреплённое"))
        self.results_title.setText(self.tr("Результаты графа"))
        self.open_runtime_btn.setText(self.tr("Подробнее…"))
        self.open_runtime_btn.setToolTip(self.tr("Подробности запуска"))
        self.open_run_inspection_action.setText(
            self.tr("Открыть «Запуск и проверка»")
        )
        self.runtime_title.setText(self.tr("Последняя трасса выполнения"))
        self.runtime_step_first_btn.setText(self.tr("В начало"))
        self.runtime_step_prev_btn.setText(self.tr("Назад"))
        self.runtime_step_next_btn.setText(self.tr("Вперёд"))
        self.runtime_step_method_btn.setText(self.tr("Следующий шаг"))
        self.runtime_step_control_btn.setText(self.tr("Следующий контроль"))
        self.runtime_step_warn_btn.setText(self.tr("Следующее предупреждение"))
        self.runtime_step_error_btn.setText(self.tr("Следующая ошибка"))
        self.runtime_step_full_btn.setText(self.tr("Полностью"))
        self.runtime_step_pin_btn.setText(self.tr("Закрепить шаг"))
        self.runtime_step_jump_btn.setText(self.tr("Перейти к закреплённому"))
        self.runtime_step_clear_pin_btn.setText(self.tr("Снять закрепление шага"))
        self.runtime_scrubber_title.setText(self.tr("Прокрутка трассы"))
        self.runtime_step_scrubber.setToolTip(
            self.tr("Прокручивайте трассу. Позиция 0 показывает полную трассу выполнения.")
        )
        self.runtime_debug.setPlaceholderText(self.tr("Примените граф обработки, чтобы просмотреть решения по шагам"))
        self.runtime_diff_title.setText(self.tr("Разница шага / пояснение"))
        self.runtime_diff.setPlaceholderText(self.tr("Выберите шаг выполнения, чтобы посмотреть изменения данных и пояснение ветвлений"))
        self.runtime_pinned_title.setText(self.tr("Закреплённый шаг / сравнение"))
        self.runtime_pinned_details.setPlaceholderText(
            self.tr("Закрепите шаг выполнения, чтобы сравнить его с выбранным шагом трассы.")
        )
        self.runtime_point_prompt_title.setText(self.tr("Контекст point-prompt при выполнении"))
        self.runtime_point_prompt_details.setPlaceholderText(
            self.tr("Контекст point-prompt для текущего шага трассы появится здесь.")
        )
        self.runtime_preview_title.setText(self.tr("История предпросмотра шагов выполнения"))

        self.validation_nav_title.setText(self.tr("Навигатор проверки"))
        self.validation_next_blocker_btn.setText(self.tr("Следующий блокер"))
        self.validation_next_warning_btn.setText(self.tr("Следующее предупреждение"))
        self.validation_next_note_btn.setText(self.tr("Следующая заметка"))
        self.validation_focus_details.setPlaceholderText(
            self.tr("Здесь появятся findings проверки, когда в графе будут блокеры, предупреждения или заметки.")
        )
        self.graph_search_title.setText(self.tr("Поиск по графу"))
        self.graph_search_input.setPlaceholderText(
            self.tr("Поиск узлов. Примеры: ocr kind:mask state:error severity:blocker warning:fallback")
        )
        self.graph_search_prev_btn.setText(self.tr("Предыдущее совпадение"))
        self.graph_search_next_btn.setText(self.tr("Следующее совпадение"))
        self.graph_search_details.setPlaceholderText(
            self.tr("Здесь появятся совпадения и причины поиска по графу.")
        )
        self.recommended_actions_title.setText(self.tr("Рекомендуемые действия"))
        self.summary_title.setText(self.tr("Сводка графа обработки"))
        self.summary.setPlaceholderText(self.tr("Сводка проверки графа обработки"))

        for browser in (self.payload_browser, self.pinned_payload_browser):
            if hasattr(browser, "retranslate_ui"):
                browser.retranslate_ui()

        self._configure_accessibility()
        self._retranslate_dynamic_texts()

    def _configure_accessibility(self) -> None:
        self.setAccessibleName(self.tr("Processing graph editor"))
        self.setAccessibleDescription(
            self.tr("Create, inspect, validate, and run a processing graph.")
        )
        self.execution_family_box.setAccessibleName(self.tr("Execution family"))
        self.execution_family_box.setAccessibleDescription(
            self.tr("Choose frame or temporal/video graph execution.")
        )
        self.execution_family_title.setBuddy(self.execution_family_box)
        self.state_label.setAccessibleName(self.tr("Processing graph status"))
        self.state_label.setAccessibleDescription(
            self.tr("Reports graph size, validation, execution readiness, exportability, and recent actions.")
        )
        self._actions_scroll.setAccessibleName(self.tr("Processing graph actions"))
        self._actions_scroll.setAccessibleDescription(
            self.tr("Scrollable row of graph editing, recovery, and linear export actions.")
        )
        self._advanced_actions_btn.setAccessibleDescription(
            self.tr("Show or hide secondary graph editing, recovery, and diagnostic actions.")
        )
        self.graph_view.view.setAccessibleName(self.tr("Processing graph canvas"))
        self.graph_view.view.setAccessibleDescription(
            self.tr("Select and arrange processing steps. Ctrl+Space adds operations; hold Space to pan; A applies auto layout.")
        )
        self.graph_view.minimap.setAccessibleName(self.tr("Processing graph minimap"))
        self.graph_view.minimap.setAccessibleDescription(
            self.tr("Non-focusable overview of the graph canvas and current viewport.")
        )
        self._secondary_scroll.setAccessibleName(self.tr("Processing graph details"))
        self._secondary_scroll.setAccessibleDescription(
            self.tr("Scrollable inspectors, execution diagnostics, validation, search, and summary.")
        )
        self.inspectors_tabs.setAccessibleName(self.tr("Selection inspectors"))
        self.inspectors_tabs.setAccessibleDescription(
            self.tr("Inspect the current and pinned graph selections.")
        )
        self.selection_title.setBuddy(self.inspectors_tabs)
        self.result_previews.setAccessibleName(self.tr("Processing graph results"))
        self.result_previews.setAccessibleDescription(
            self.tr("Frozen output images for graph stages. Choosing a stage selects its graph node.")
        )
        self.results_title.setBuddy(self.result_previews)
        self.open_runtime_btn.setAccessibleName(self.tr("Подробности запуска"))
        self.open_runtime_btn.setToolTip(
            self.tr("Открыть подробности выбранного запуска")
        )
        self.runtime_step_scrubber.setAccessibleName(self.tr("Execution trace position"))
        self.runtime_step_scrubber.setAccessibleDescription(
            self.tr("Position 0 shows the complete execution trace.")
        )
        self.runtime_scrubber_title.setBuddy(self.runtime_step_scrubber)
        self.runtime_debug.setAccessibleName(self.tr("Execution trace details"))
        self.runtime_debug.setAccessibleDescription(
            self.tr("Read-only execution decisions for the current trace position.")
        )
        self.runtime_title.setBuddy(self.runtime_debug)
        self.runtime_diff.setAccessibleName(self.tr("Execution step difference"))
        self.runtime_diff.setAccessibleDescription(
            self.tr("Read-only payload changes and branch explanation for the current step.")
        )
        self.runtime_diff_title.setBuddy(self.runtime_diff)
        self.runtime_pinned_details.setAccessibleName(self.tr("Pinned execution step comparison"))
        self.runtime_pinned_details.setAccessibleDescription(
            self.tr("Read-only comparison between the pinned and current execution steps.")
        )
        self.runtime_pinned_title.setBuddy(self.runtime_pinned_details)
        self.runtime_point_prompt_details.setAccessibleName(self.tr("Execution point-prompt context"))
        self.runtime_point_prompt_details.setAccessibleDescription(
            self.tr("Read-only point-prompt context for the current trace view.")
        )
        self.runtime_point_prompt_title.setBuddy(self.runtime_point_prompt_details)
        self.validation_focus_details.setAccessibleName(self.tr("Focused validation finding"))
        self.validation_focus_details.setAccessibleDescription(
            self.tr("Shows the blocker, warning, or note selected by validation navigation.")
        )
        self.validation_focus_label.setBuddy(self.validation_focus_details)
        self.graph_search_input.setAccessibleName(self.tr("Search processing graph"))
        self.graph_search_input.setAccessibleDescription(
            self.tr("Search by node text or filters such as kind, state, severity, and warning.")
        )
        self.graph_search_title.setBuddy(self.graph_search_input)
        self.graph_search_details.setAccessibleName(self.tr("Graph search match details"))
        self.graph_search_details.setAccessibleDescription(
            self.tr("Read-only details and matching reasons for the selected search result.")
        )
        self.summary.setAccessibleName(self.tr("Processing graph validation summary"))
        self.summary.setAccessibleDescription(
            self.tr("Read-only summary of validation, execution readiness, and linear exportability.")
        )
        self.summary_title.setBuddy(self.summary)

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def _install_shortcuts(self) -> None:
        canvas_shortcuts = [
            (QKeySequence.StandardKey.SelectAll, self._select_all_graph_items),
            (QKeySequence.StandardKey.Copy, self._copy_selected_items),
            (QKeySequence.StandardKey.Paste, self._paste_clipboard_items),
            (QKeySequence.StandardKey.Delete, self._delete_selected_items),
            (QKeySequence("Ctrl+D"), self._duplicate_selected_nodes),
            (QKeySequence("F2"), self._rename_selected_node),
            (QKeySequence("Ctrl+0"), self._on_zoom_fit_clicked),
            (QKeySequence("A"), self._on_auto_layout_clicked),
            (QKeySequence("Ctrl+Space"), self._open_quick_add_dialog),
        ]
        shortcuts = [
            (QKeySequence("Alt+Home"), self._runtime_step_to_first),
            (QKeySequence("Alt+Left"), self._runtime_step_previous),
            (QKeySequence("Alt+Right"), self._runtime_step_next),
            (QKeySequence("Alt+Shift+M"), self._runtime_step_next_method),
            (QKeySequence("Alt+Shift+C"), self._runtime_step_next_control),
            (QKeySequence("Alt+Shift+W"), self._runtime_step_next_warning),
            (QKeySequence("Alt+Shift+E"), self._runtime_step_next_error),
            (QKeySequence("Alt+Shift+P"), self._pin_current_runtime_step),
            (QKeySequence("Alt+Shift+J"), self._jump_to_pinned_runtime_step),
            (QKeySequence("Ctrl+Alt+B"), lambda: self._jump_to_next_validation_finding("blocker")),
            (QKeySequence("Ctrl+Alt+W"), lambda: self._jump_to_next_validation_finding("warning")),
            (QKeySequence("Ctrl+Alt+N"), lambda: self._jump_to_next_validation_finding("note")),
            (QKeySequence.StandardKey.Find, self._focus_graph_search_input),
            (QKeySequence.StandardKey.FindNext, self._focus_next_graph_search_match),
            (QKeySequence.StandardKey.FindPrevious, self._focus_previous_graph_search_match),
            (QKeySequence("Alt+End"), self._runtime_step_full),
        ]
        if getattr(self, "_unified_history_adapter", None) is None:
            canvas_shortcuts.extend(
                (
                    (QKeySequence.StandardKey.Undo, self._undo_history),
                    (QKeySequence.StandardKey.Redo, self._redo_history),
                )
            )
        self._shortcuts = []
        for sequence, callback in shortcuts:
            shortcut = QShortcut(sequence, self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(callback)
            self._shortcuts.append(shortcut)
        for sequence, callback in canvas_shortcuts:
            shortcut = QShortcut(sequence, self.graph_view.view)
            shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
            shortcut.activated.connect(callback)
            self._shortcuts.append(shortcut)

AdvancedGraphEditorHost = AdvancedCVMethodFlowHost
