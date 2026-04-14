from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QHBoxLayout,
    QFrame,
    QLabel,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QSlider,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..models import PipelineSpec
from .adapters import GraphToPipelineConversion, graph_spec_to_pipeline_spec, pipeline_spec_to_graph_spec
from .connection_impact import (
    GraphConnectionImpact,
)
from .graph_search import GraphSearchMatch
from .history import MethodFlowHistory
from .method_graph_view import CVMethodGraphViewWidget
from .payload_browser import StructuredPayloadBrowser
from .models import GraphSpec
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

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _RecommendedAction:
    action_id: str
    title: str
    description: str = ""
    kind: str = ""
    priority: int = 0
    metadata: dict | None = None


class AdvancedCVMethodFlowHost(QWidget):
    """Advanced editor for CV-method flow graphs inside the pipeline layer.

    This host is intentionally limited to CV methods and their dataflow. It is
    not related to the higher-level selector canvas/element graph.
    """

    changed = Signal()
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

    def __init__(self, panel=None, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._panel = panel
        self._graph_spec = GraphSpec()
        self._status_message = ""
        self._history = MethodFlowHistory()
        self._pinned_selection: dict[str, str] | None = None
        self._runtime_step_index: int | None = None
        self._pinned_runtime_step: dict[str, object] | None = None
        self._repair_suggestions: list[GraphRepairSuggestion] = []
        self._validation_findings: list[GraphValidationFinding] = []
        self._validation_focus_key: str | None = None
        self._graph_search_matches: list[GraphSearchMatch] = []
        self._graph_search_index: int | None = None
        self._last_validation_report = None
        self._connection_impact_cache: dict[tuple[str, str, str, str, str, str], GraphConnectionImpact] = {}
        self._recommended_actions: list[_RecommendedAction] = []
        self._runtime_refresh_pending = False
        self._favorite_node_types = set(load_method_flow_favorite_node_types(panel))
        self._recent_node_types = list(load_method_flow_recent_node_types(panel))
        self._recent_snippet_ids = list(load_method_flow_recent_snippet_ids(panel))
        self._node_layout_defaults = dict(load_method_flow_node_layout_defaults(panel))
        self._runtime_ui_refresh_timer = QTimer(self)
        self._runtime_ui_refresh_timer.setSingleShot(True)
        self._runtime_ui_refresh_timer.setInterval(120)
        self._runtime_ui_refresh_timer.timeout.connect(self._flush_runtime_ui_refresh)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        header = QHBoxLayout()
        header.setSpacing(6)
        root.addLayout(header)

        self.title_label = QLabel(self.tr("Расширенный поток CV-методов (экспериментальный)"), self)
        self.state_label = QLabel("", self)
        self.state_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        header.addWidget(self.title_label)
        header.addStretch()
        header.addWidget(self.state_label)

        actions = QHBoxLayout()
        actions.setSpacing(6)
        root.addLayout(actions)

        self.resync_btn = QPushButton(self.tr("Перестроить из линейного"), self)
        self.quick_add_btn = QPushButton(self.tr("Быстро добавить"), self)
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
        actions.addWidget(self.resync_btn)
        actions.addWidget(self.quick_add_btn)
        actions.addWidget(self.snippets_btn)
        actions.addWidget(self.add_node_btn)
        actions.addWidget(self.add_group_btn)
        actions.addWidget(self.delete_node_btn)
        actions.addWidget(self.connect_nodes_btn)
        actions.addWidget(self.disconnect_edge_btn)
        actions.addWidget(self.undo_btn)
        actions.addWidget(self.redo_btn)
        actions.addWidget(self.zoom_fit_btn)
        actions.addWidget(self.workspace_settings_btn)
        actions.addWidget(self.auto_layout_btn)
        actions.addWidget(self.repair_btn)
        actions.addWidget(self.exportability_btn)
        actions.addWidget(self.apply_to_linear_btn)
        actions.addStretch()

        self.selection_menu = QMenu(self)
        self.selection_menu.setToolTipsVisible(True)

        self.info_label = QLabel(
            self.tr(
                "Расширенный режим редактирует только поток CV-методов внутри пайплайна. "
                "Он не описывает верхнеуровневый граф канвы селектора. "
                "Изменения остаются в памяти и могут быть возвращены в старый линейный "
                "пайплайн только если поток методов остаётся экспортируемым в линейный формат. "
                "Связи можно создавать кнопками ниже или перетаскиванием маленьких входных и выходных точек на блоках."
            ),
            self,
        )
        self.info_label.setWordWrap(True)
        self._info_base_text = str(self.info_label.text() or "")
        root.addWidget(self.info_label)

        self.runtime_legend = QLabel(self)
        self.runtime_legend.setWordWrap(True)
        self.runtime_legend.setTextFormat(Qt.TextFormat.RichText)
        self.runtime_legend.setText(build_runtime_legend_html())
        root.addWidget(self.runtime_legend)
        self._refresh_snippet_actions()

        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        root.addWidget(splitter, 1)

        self.graph_view = CVMethodGraphViewWidget(self)
        module_settings = load_method_flow_module_settings(self._panel)
        self._protect_required_nodes = bool(getattr(module_settings, "protect_required_nodes", True))
        self.graph_view.apply_module_settings(module_settings)
        splitter.addWidget(self.graph_view)

        side = QWidget(self)
        side_layout = QVBoxLayout(side)
        side_layout.setContentsMargins(0, 0, 0, 0)
        side_layout.setSpacing(6)
        splitter.addWidget(side)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)

        inspectors_header = QHBoxLayout()
        inspectors_header.setSpacing(6)
        side_layout.addLayout(inspectors_header)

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
        side_layout.addWidget(self.inspectors_tabs, 2)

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
        self.node_details.setPlaceholderText(self.tr("Выберите узел или связь в потоке CV-методов"))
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

        self.selection_preview_title = QLabel(self.tr("Разделённый предпросмотр"), self)
        side_layout.addWidget(self.selection_preview_title)

        preview_row = QHBoxLayout()
        preview_row.setSpacing(6)
        side_layout.addLayout(preview_row)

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

        self.runtime_title = QLabel(self.tr("Последний runtime-debug"), self)
        side_layout.addWidget(self.runtime_title)

        runtime_nav = QHBoxLayout()
        runtime_nav.setSpacing(6)
        side_layout.addLayout(runtime_nav)

        self.runtime_step_first_btn = QPushButton(self.tr("В начало"), self)
        self.runtime_step_prev_btn = QPushButton(self.tr("Назад"), self)
        self.runtime_step_next_btn = QPushButton(self.tr("Вперёд"), self)
        self.runtime_step_method_btn = QPushButton(self.tr("Следующий метод"), self)
        self.runtime_step_control_btn = QPushButton(self.tr("Следующий контроль"), self)
        self.runtime_step_warn_btn = QPushButton(self.tr("Следующее предупреждение"), self)
        self.runtime_step_error_btn = QPushButton(self.tr("Следующая ошибка"), self)
        self.runtime_step_full_btn = QPushButton(self.tr("Полностью"), self)
        self.runtime_step_label = QLabel(self.tr("Полный runtime-вид"), self)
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
        side_layout.addLayout(runtime_pin_bar)

        self.runtime_step_pin_btn = QPushButton(self.tr("Закрепить шаг"), self)
        self.runtime_step_jump_btn = QPushButton(self.tr("Перейти к закреплённому"), self)
        self.runtime_step_clear_pin_btn = QPushButton(self.tr("Снять закрепление шага"), self)
        self.runtime_pinned_step_label = QLabel(self.tr("Закреплённый runtime-шаг отсутствует"), self)
        self.runtime_pinned_step_label.setWordWrap(True)
        runtime_pin_bar.addWidget(self.runtime_step_pin_btn)
        runtime_pin_bar.addWidget(self.runtime_step_jump_btn)
        runtime_pin_bar.addWidget(self.runtime_step_clear_pin_btn)
        runtime_pin_bar.addWidget(self.runtime_pinned_step_label, 1)

        runtime_scrub_bar = QHBoxLayout()
        runtime_scrub_bar.setSpacing(6)
        side_layout.addLayout(runtime_scrub_bar)

        self.runtime_scrubber_title = QLabel(self.tr("Прокрутка трассы"), self)
        self.runtime_step_scrubber = QSlider(Qt.Orientation.Horizontal, self)
        self.runtime_step_scrubber.setEnabled(False)
        self.runtime_step_scrubber.setSingleStep(1)
        self.runtime_step_scrubber.setPageStep(1)
        self.runtime_step_scrubber.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.runtime_step_scrubber.setTickInterval(1)
        self.runtime_step_scrubber.setToolTip(
            self.tr("Прокручивайте runtime-трассу. Позиция 0 показывает полный runtime-вид.")
        )
        self.runtime_scrubber_value = QLabel(self.tr("Полностью"), self)
        self.runtime_scrubber_value.setMinimumWidth(80)
        runtime_scrub_bar.addWidget(self.runtime_scrubber_title)
        runtime_scrub_bar.addWidget(self.runtime_step_scrubber, 1)
        runtime_scrub_bar.addWidget(self.runtime_scrubber_value)

        self.runtime_debug = QPlainTextEdit(self)
        self.runtime_debug.setReadOnly(True)
        self.runtime_debug.setPlaceholderText(self.tr("Примените расширенный поток методов, чтобы просматривать runtime-решения"))
        side_layout.addWidget(self.runtime_debug, 1)

        self.runtime_diff_title = QLabel(self.tr("Разница шага / пояснение"), self)
        side_layout.addWidget(self.runtime_diff_title)

        self.runtime_diff = QPlainTextEdit(self)
        self.runtime_diff.setReadOnly(True)
        self.runtime_diff.setPlaceholderText(self.tr("Выберите конкретный runtime-шаг, чтобы посмотреть изменения payload и пояснение ветвлений"))
        side_layout.addWidget(self.runtime_diff, 1)

        self.runtime_pinned_title = QLabel(self.tr("Закреплённый runtime-шаг / сравнение"), self)
        side_layout.addWidget(self.runtime_pinned_title)

        self.runtime_pinned_details = QPlainTextEdit(self)
        self.runtime_pinned_details.setReadOnly(True)
        self.runtime_pinned_details.setPlaceholderText(
            self.tr("Закрепите конкретный runtime-шаг, чтобы сравнить его с текущим выбранным шагом трассы.")
        )
        side_layout.addWidget(self.runtime_pinned_details, 1)

        self.runtime_point_prompt_title = QLabel(self.tr("Контекст point-prompt runtime"), self)
        side_layout.addWidget(self.runtime_point_prompt_title)

        self.runtime_point_prompt_details = QPlainTextEdit(self)
        self.runtime_point_prompt_details.setReadOnly(True)
        self.runtime_point_prompt_details.setPlaceholderText(
            self.tr("Контекст point-prompt для текущего runtime-вида появится здесь.")
        )
        side_layout.addWidget(self.runtime_point_prompt_details, 1)

        self.runtime_preview_title = QLabel(self.tr("История предпросмотра runtime-шагов"), self)
        side_layout.addWidget(self.runtime_preview_title)

        runtime_preview_row = QHBoxLayout()
        runtime_preview_row.setSpacing(6)
        side_layout.addLayout(runtime_preview_row)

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
        side_layout.addWidget(self.validation_nav_title)

        validation_nav_bar = QHBoxLayout()
        validation_nav_bar.setSpacing(6)
        side_layout.addLayout(validation_nav_bar)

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
        side_layout.addWidget(self.validation_focus_details, 1)

        self.graph_search_title = QLabel(self.tr("Поиск по графу"), self)
        side_layout.addWidget(self.graph_search_title)

        graph_search_bar = QHBoxLayout()
        graph_search_bar.setSpacing(6)
        side_layout.addLayout(graph_search_bar)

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
        side_layout.addWidget(self.graph_search_details, 1)

        self.recommended_actions_title = QLabel(self.tr("Рекомендуемые действия"), self)
        side_layout.addWidget(self.recommended_actions_title)

        self.recommended_actions_hint = QLabel(self)
        self.recommended_actions_hint.setWordWrap(True)
        side_layout.addWidget(self.recommended_actions_hint)

        self.recommended_action_buttons: list[QPushButton] = []
        for index in range(5):
            button = QPushButton(self)
            button.setVisible(False)
            button.clicked.connect(
                lambda _checked=False, action_index=index: self._trigger_recommended_action(action_index)
            )
            side_layout.addWidget(button)
            self.recommended_action_buttons.append(button)

        self.summary_title = QLabel(self.tr("Сводка потока методов"), self)
        side_layout.addWidget(self.summary_title)

        self.summary = QPlainTextEdit(self)
        self.summary.setReadOnly(True)
        self.summary.setPlaceholderText(self.tr("Сводка проверки потока CV-методов"))
        side_layout.addWidget(self.summary, 1)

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
        self.validation_next_blocker_btn.clicked.connect(lambda: self._jump_to_next_validation_finding("blocker"))
        self.validation_next_warning_btn.clicked.connect(lambda: self._jump_to_next_validation_finding("warning"))
        self.validation_next_note_btn.clicked.connect(lambda: self._jump_to_next_validation_finding("note"))
        self.graph_search_input.textChanged.connect(self._on_graph_search_changed)
        self.graph_search_input.returnPressed.connect(self._focus_next_graph_search_match)
        self.graph_search_prev_btn.clicked.connect(self._focus_previous_graph_search_match)
        self.graph_search_next_btn.clicked.connect(self._focus_next_graph_search_match)
        self.graph_view.changed.connect(self._on_graph_view_changed)
        self.graph_view.selectionChanged.connect(self._on_graph_view_selection_changed)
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

        self._install_shortcuts()
        self._refresh_info_label()
        self.refresh_view()

    def set_graph_spec(self, spec: GraphSpec) -> None:
        self._graph_spec = spec or GraphSpec()
        self._connection_impact_cache = {}
        self._apply_node_layout_defaults_to_graph()
        self._ensure_required_nodes()
        self.graph_view.set_graph_spec(self._graph_spec)
        self._refresh_info_label()
        self._history.reset(self._graph_spec, message=self.tr("Текущий граф"))
        self.refresh_view()
        self.changed.emit()

    def get_graph_spec(self) -> GraphSpec:
        return self._graph_spec

    def bind_pipeline_spec(self, spec: PipelineSpec) -> None:
        self._pending_pipeline_spec = spec or PipelineSpec()

    def import_pipeline_spec(self, spec: PipelineSpec) -> None:
        self.set_graph_spec(pipeline_spec_to_graph_spec(spec or PipelineSpec()))

    def export_graph_to_pipeline(self) -> GraphToPipelineConversion:
        return graph_spec_to_pipeline_spec(self._graph_spec)

    def set_status_message(self, message: str) -> None:
        self._status_message = str(message or "").strip()
        self._refresh_state_label()

    def _install_shortcuts(self) -> None:
        shortcuts = [
            (QKeySequence.StandardKey.Copy, self._copy_selected_items),
            (QKeySequence.StandardKey.Paste, self._paste_clipboard_items),
            (QKeySequence.StandardKey.Delete, self._delete_selected_items),
            (QKeySequence("Ctrl+D"), self._duplicate_selected_nodes),
            (QKeySequence("F2"), self._rename_selected_node),
            (QKeySequence("Ctrl+0"), self._on_zoom_fit_clicked),
            (QKeySequence("A"), self._on_auto_layout_clicked),
            (QKeySequence("Tab"), self._open_quick_add_dialog),
            (QKeySequence("Space"), self._open_quick_add_dialog),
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
            (QKeySequence.StandardKey.Undo, self._undo_history),
            (QKeySequence.StandardKey.Redo, self._redo_history),
        ]
        self._shortcuts = []
        for sequence, callback in shortcuts:
            shortcut = QShortcut(sequence, self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(callback)
            self._shortcuts.append(shortcut)

from .host_widget_parts import (
    bind_action_methods,
    bind_connection_methods,
    bind_event_methods,
    bind_graph_edit_methods,
    bind_inspector_methods,
    bind_navigation_methods,
    bind_recommendation_methods,
    bind_runtime_methods,
    bind_selection_methods,
    bind_state_methods,
    bind_view_methods,
)

bind_action_methods(AdvancedCVMethodFlowHost)
bind_connection_methods(AdvancedCVMethodFlowHost)
bind_event_methods(AdvancedCVMethodFlowHost)
bind_graph_edit_methods(AdvancedCVMethodFlowHost)
bind_state_methods(AdvancedCVMethodFlowHost)
bind_recommendation_methods(AdvancedCVMethodFlowHost)
bind_selection_methods(AdvancedCVMethodFlowHost)
bind_inspector_methods(AdvancedCVMethodFlowHost)
bind_navigation_methods(AdvancedCVMethodFlowHost)
bind_runtime_methods(AdvancedCVMethodFlowHost)
bind_view_methods(AdvancedCVMethodFlowHost)


AdvancedGraphEditorHost = AdvancedCVMethodFlowHost
