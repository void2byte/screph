from __future__ import annotations

from ui_common.compact_icons import set_compact_icon

import logging
import math
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QSize, Qt
from PySide6.QtGui import QTextOption
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QMainWindow,
    QSizePolicy,
    QSplitter,
    QTabBar,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .action_requests_panel import AgentIdeActionRequestsPanel

BTN_STYLE_SMALL = "padding: 3px 8px; font-size: 11px; border-radius: 4px;"
DEFAULT_WORKSPACE_PANEL_SIZES = (220, 660, 540)
logger = logging.getLogger(__name__)


def retranslate_generation_tab(widget) -> None:
    from .workspace_chrome import retranslate_workspace_chrome
    if hasattr(widget, "workspace_menus"):
        retranslate_workspace_chrome(widget)
    if hasattr(widget, "open_file_btn"):
        set_compact_icon(widget.open_file_btn, QCoreApplication.translate("UIGenerationTab", "Открыть файл (Ctrl+O)"), glyph="folder-open")
    if hasattr(widget, "save_file_btn"):
        set_compact_icon(widget.save_file_btn, QCoreApplication.translate("UIGenerationTab", "Сохранить файл (Ctrl+S)"), glyph="save")
    if hasattr(widget, "save_as_btn"):
        widget.save_as_btn.setText(
            QCoreApplication.translate("UIGenerationTab", "Сохранить как")
        )
        widget.save_as_btn.setToolTip(
            QCoreApplication.translate("UIGenerationTab", "Сохранить как...")
        )
        widget.save_as_btn.setAccessibleName(
            QCoreApplication.translate("UIGenerationTab", "Сохранить как...")
        )
    if hasattr(widget, "reload_file_btn"):
        widget.reload_file_btn.setText(
            QCoreApplication.translate("UIGenerationTab", "Перезагрузить")
        )
        widget.reload_file_btn.setToolTip(
            QCoreApplication.translate(
                "UIGenerationTab",
                "Перечитать активный файл с диска",
            )
        )
        widget.reload_file_btn.setAccessibleName(widget.reload_file_btn.toolTip())
    if hasattr(widget, "run_btn"):
        set_compact_icon(widget.run_btn, QCoreApplication.translate("UIGenerationTab", "Выполнить файл (F5)"), glyph="play")
    if hasattr(widget, 'debug_btn'):
        set_compact_icon(widget.debug_btn, QCoreApplication.translate('UIGenerationTab', 'Отладка Python (F6)'), glyph='search')
    if hasattr(widget, "stop_run_btn"):
        set_compact_icon(widget.stop_run_btn, QCoreApplication.translate("UIGenerationTab", "Остановить выполнение (Shift+F5)"), glyph="stop")
    if hasattr(widget, "restart_run_btn"):
        set_compact_icon(widget.restart_run_btn, QCoreApplication.translate("UIGenerationTab", "Перезапустить выполнение (Ctrl+Shift+F5)"), glyph="refresh")
    if hasattr(widget, "open_runtime_log_btn"):
        widget.open_runtime_log_btn.setText(
            QCoreApplication.translate("UIGenerationTab", "Лог")
        )
        widget.open_runtime_log_btn.setToolTip(QCoreApplication.translate("UIGenerationTab", "Открыть лог запуска"))
        widget.open_runtime_log_btn.setAccessibleName(
            QCoreApplication.translate("UIGenerationTab", "Открыть лог запуска")
        )
    if hasattr(widget, "open_runtime_dir_btn"):
        widget.open_runtime_dir_btn.setText(
            QCoreApplication.translate("UIGenerationTab", "Папка")
        )
        widget.open_runtime_dir_btn.setToolTip(QCoreApplication.translate("UIGenerationTab", "Открыть папку запуска"))
        widget.open_runtime_dir_btn.setAccessibleName(
            QCoreApplication.translate("UIGenerationTab", "Открыть папку запуска")
        )
    if hasattr(widget, "fix_runtime_btn"):
        widget.fix_runtime_btn.setText(
            QCoreApplication.translate("UIGenerationTab", "Исправить")
        )
        widget.fix_runtime_btn.setToolTip(QCoreApplication.translate("UIGenerationTab", "Исправить код по логу запуска"))
        widget.fix_runtime_btn.setAccessibleName(
            QCoreApplication.translate("UIGenerationTab", "Исправить код по логу запуска")
        )
    if hasattr(widget, "runtime_history_btn"):
        widget.runtime_history_btn.setText(
            QCoreApplication.translate("UIGenerationTab", "История")
        )
        widget.runtime_history_btn.setToolTip(QCoreApplication.translate("UIGenerationTab", "Показать историю запусков"))
        widget.runtime_history_btn.setAccessibleName(
            QCoreApplication.translate("UIGenerationTab", "Показать историю запусков")
        )
    if hasattr(widget, "runtime_export_btn"):
        widget.runtime_export_btn.setText(
            QCoreApplication.translate("UIGenerationTab", "Экспорт")
        )
        widget.runtime_export_btn.setToolTip(
            QCoreApplication.translate("UIGenerationTab", "Экспортировать диагностику запуска")
        )
        widget.runtime_export_btn.setAccessibleName(
            QCoreApplication.translate("UIGenerationTab", "Экспортировать диагностику запуска")
        )
    if hasattr(widget, "runtime_view_btn"):
        widget.runtime_view_btn.setText(
            QCoreApplication.translate("UIGenerationTab", "Диагностика")
        )
        widget.runtime_view_btn.setToolTip(QCoreApplication.translate("UIGenerationTab", "Открыть панель диагностики"))
        widget.runtime_view_btn.setAccessibleName(
            QCoreApplication.translate("UIGenerationTab", "Открыть панель диагностики")
        )
    if hasattr(widget, "runtime_more_btn"):
        widget.runtime_more_btn.setText(
            QCoreApplication.translate("UIGenerationTab", "Ещё")
        )
    if hasattr(widget, "runtime_dir_action"):
        widget.runtime_dir_action.setText(
            QCoreApplication.translate("UIGenerationTab", "Открыть папку")
        )
    if hasattr(widget, "runtime_history_action"):
        widget.runtime_history_action.setText(
            QCoreApplication.translate("UIGenerationTab", "История запусков")
        )
    if hasattr(widget, "check_llm_btn"):
        widget.check_llm_btn.setText(
            QCoreApplication.translate("UIGenerationTab", "Статус")
        )
        widget.check_llm_btn.setToolTip(QCoreApplication.translate("UIGenerationTab", "Проверить статус LLM"))
        widget.check_llm_btn.setAccessibleName(
            QCoreApplication.translate("UIGenerationTab", "Проверить статус LLM")
        )
    if hasattr(widget, "settings_btn"):
        widget.settings_btn.setText(
            QCoreApplication.translate("UIGenerationTab", "LLM")
        )
        widget.settings_btn.setToolTip(QCoreApplication.translate("UIGenerationTab", "Подключения к моделям"))
        widget.settings_btn.setAccessibleName(
            QCoreApplication.translate("UIGenerationTab", "Подключения к моделям")
        )
    if hasattr(widget, "builder_settings_btn"):
        widget.builder_settings_btn.setText(
            QCoreApplication.translate("UIGenerationTab", "Настройки Screph Code")
        )
        widget.builder_settings_btn.setToolTip(
            QCoreApplication.translate("UIGenerationTab", "Открыть настройки Screph Code")
        )
        widget.builder_settings_btn.setAccessibleName(
            QCoreApplication.translate("UIGenerationTab", "Открыть настройки Screph Code")
        )

    if hasattr(widget, "workspace_tools_tabs"):
        for name, title in (("runtime", "Вывод"), ("terminal", "Терминал"), ("plan", "План"),
                            ("tasks", "Шаги плана"), ("requests", "Запросы от агента"),
                            ("changes", "Изменения"), ("materials", "Материалы")):
            widget.workspace_tools_tabs.setTabText(
                getattr(widget, "_tools_" + name + "_index"),
                QCoreApplication.translate("UIGenerationTab", title),
            )
    if hasattr(widget, "terminal_panel"):
        widget.terminal_panel.retranslate_ui()
    if hasattr(widget, "action_requests_panel"):
        widget.action_requests_panel.retranslate_ui()
    if hasattr(widget, "plan_summary_label") and not str(
        widget.plan_summary_label.text() or ""
    ).strip():
        widget.plan_summary_label.setText(
            QCoreApplication.translate(
                "UIGenerationTab",
                "Пока нет плана.",
            )
        )
    if hasattr(widget, "change_open_in_code_btn"):
        widget.change_open_in_code_btn.setText(
            QCoreApplication.translate("UIGenerationTab", "Открыть в Код")
        )
    if hasattr(widget, "change_copy_diff_btn"):
        set_compact_icon(widget.change_copy_diff_btn, QCoreApplication.translate("UIGenerationTab", "Копировать изменения"), glyph="copy")
    if hasattr(widget, "changes_summary") and not str(
        widget.changes_summary.toPlainText() or ""
    ).strip():
            widget.changes_summary.setPlainText(
                QCoreApplication.translate(
                    "UIGenerationTab",
                    "Выберите изменение для просмотра.",
                )
            )
    if hasattr(widget, "tasks_summary_label") and not str(
        widget.tasks_summary_label.text() or ""
    ).strip():
        widget.tasks_summary_label.setText(
            QCoreApplication.translate(
                "UIGenerationTab",
                "Пока нет шагов плана.",
            )
        )
    if hasattr(widget, "material_open_in_code_btn"):
        widget.material_open_in_code_btn.setText(QCoreApplication.translate("UIGenerationTab", "Открыть в Код"))
    if hasattr(widget, "material_delete_btn"):
        widget.material_delete_btn.setText(QCoreApplication.translate("UIGenerationTab", "Удалить"))
    if hasattr(widget, "materials_summary_label") and not str(
        widget.materials_summary_label.text() or ""
    ).strip():
        widget.materials_summary_label.setText(
            QCoreApplication.translate(
                "UIGenerationTab",
                "Выберите материал для просмотра.",
            )
        )

    if hasattr(widget, "current_file_label") and not getattr(
        widget, "_current_code_file", None
    ):
        widget.current_file_label.setText(QCoreApplication.translate("UIGenerationTab", "Файл не открыт"))
    if hasattr(widget, "code_tab_file_label") and not getattr(
        widget, "_current_code_file", None
    ):
        widget.code_tab_file_label.setText(QCoreApplication.translate("UIGenerationTab", "Файл не открыт"))
    if hasattr(widget, "llm_status_label"):
        current = str(widget.llm_status_label.text() or "").strip()
        if not current or current == "LLM: ?":
            widget.llm_status_label.setText(QCoreApplication.translate("UIGenerationTab", "LLM: ?"))
    runtime_diagnostics = getattr(widget, "runtime_diagnostics_controller", None)
    runtime_summary = (
        runtime_diagnostics.state.last_summary
        if runtime_diagnostics is not None
        else None
    )
    if hasattr(widget, "runtime_summary_label") and not runtime_summary:
        widget.runtime_summary_label.setText(QCoreApplication.translate("UIGenerationTab", "Консоль запуска: ожидание"))

    if hasattr(widget, "json_label"):
        widget.json_label.setText(QCoreApplication.translate("UIGenerationTab", "JSON:"))
    if hasattr(widget, "output_label"):
        widget.output_label.setText(QCoreApplication.translate("UIGenerationTab", "Выход:"))
    if hasattr(widget, "undo_btn"):
        widget.undo_btn.setText(QCoreApplication.translate("UIGenerationTab", "Откат"))
        widget.undo_btn.setToolTip(QCoreApplication.translate("UIGenerationTab", "Откатить последнюю правку"))
    if hasattr(widget, "history_btn"):
        widget.history_btn.setText(QCoreApplication.translate("UIGenerationTab", "Чекпоинты"))
        widget.history_btn.setToolTip(QCoreApplication.translate("UIGenerationTab", "История правок / откат к выбранной точке"))
    if getattr(widget, "builder_settings_dialog", None) is not None:
        widget.builder_settings_dialog.setWindowTitle(
            QCoreApplication.translate("UIGenerationTab", "Настройки Screph Code")
        )
    from .chat_panel import retranslate_chat_panel
    retranslate_chat_panel(widget)

    if hasattr(widget, "_refresh_project_path_labels"):
        widget._refresh_project_path_labels()
    if hasattr(widget, "llm_group"):
        from .ui_settings_tab import retranslate_settings_tab

        retranslate_settings_tab(widget)


def _configure_text_view_scroll_behavior(view) -> None:
    try:
        view.setLineWrapMode(view.LineWrapMode.NoWrap)
    except Exception:
        pass
    try:
        view.setWordWrapMode(QTextOption.WrapMode.NoWrap)
    except Exception:
        pass
    try:
        view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    except Exception:
        pass
    try:
        view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    except Exception:
        pass
    try:
        view.setMinimumWidth(0)
    except Exception:
        pass
    try:
        view.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding
        )
    except Exception:
        pass
    try:
        view.setSizeAdjustPolicy(view.SizeAdjustPolicy.AdjustIgnored)
    except Exception:
        pass


def _create_context_path_row(
    parent: QWidget, text: str
) -> tuple[QHBoxLayout, QLabel, QLabel, QPushButton]:
    row = QHBoxLayout()
    row.setSpacing(8)
    label = QLabel(text, parent)
    label.setStyleSheet(" font-size: 11px; font-weight: 600;")
    label.setMinimumWidth(50)
    path_label = QLabel(parent)
    path_label.setTextFormat(Qt.TextFormat.PlainText)
    path_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
    path_label.setStyleSheet("")
    button = QPushButton("…", parent)
    button.setFixedWidth(28)
    button.setStyleSheet(BTN_STYLE_SMALL)
    row.addWidget(label)
    row.addWidget(path_label, 1)
    row.addWidget(button)
    return row, label, path_label, button


def _create_tab_summary_label(parent: QWidget, text: str) -> QLabel:
    label = QLabel(text, parent)
    label.setWordWrap(True)
    label.setStyleSheet(
        " font-size: 11px; padding: 2px 2px 6px 2px;"
    )
    return label


class _ChangesSummaryView(QTextEdit):
    """Native wrapping header, independent of the horizontally scrollable diff."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("codegenChangesSummary")
        self.setReadOnly(True)
        self.setAcceptRichText(False)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.document().documentLayout().documentSizeChanged.connect(self._document_size_changed)

    def _document_size_changed(self, _size):
        self.updateGeometry()

    def sizeHint(self) -> QSize:
        size = super().sizeHint()
        size.setHeight(math.ceil(self.document().size().height()) + self.frameWidth() * 2)
        return size

    def minimumSizeHint(self) -> QSize:
        # A legible text line, not a width derived from an unbroken absolute path.
        metrics = self.fontMetrics()
        margin = math.ceil(self.document().documentMargin()) * 2 + self.frameWidth() * 2
        return QSize(metrics.averageCharWidth() * 10 + margin, metrics.lineSpacing() + margin)


def _create_change_recovery_label(parent: QWidget) -> QLabel:
    # Independent native layout: an unwrapped diff cannot widen this explanation.
    label = QLabel(parent)
    label.setObjectName("codegenChangeRecoveryLabel")
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
    label.setTextInteractionFlags(
        Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard
    )
    label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
    label.hide()
    return label


def _create_tab_actions_row() -> QHBoxLayout:
    row = QHBoxLayout()
    row.setSpacing(6)
    row.setContentsMargins(0, 0, 0, 2)
    return row


def _secondary_tab_action_style() -> str:
    return (
        f"{BTN_STYLE_SMALL} "
        "border: 1px solid palette(mid);"
    )


def create_text_display(parent=None):
    from PySide6.QtGui import QFont, QFontMetrics

    view = QTextEdit(parent)
    try:
        view.setAcceptRichText(False)
    except Exception:
        pass
    font = QFont("Consolas", 10)
    font.setFixedPitch(True)
    view.setFont(font)
    view.setStyleSheet(
        """
        QTextEdit {
            border: none;
            background-color: palette(base);
            color: palette(text);
            selection-background-color: palette(highlight);
            selection-color: palette(highlighted-text);
        }
        """
    )
    metrics = QFontMetrics(font)
    view.setTabStopDistance(4 * metrics.horizontalAdvance(" "))
    _configure_text_view_scroll_behavior(view)
    return view


def _create_primary_monaco_editor(parent=None):
    from ..editor_host.monaco_widget import MonacoEditorWidget

    return MonacoEditorWidget(parent)


def create_primary_code_editor(parent=None):
    try:
        return _create_primary_monaco_editor(parent)
    except Exception:
        logger.exception("Failed to create mandatory Monaco code editor")
        raise


def editor_widget_for_layout(editor):
    widget_getter = getattr(editor, "widget", None)
    if callable(widget_getter):
        return widget_getter()
    return editor


def setup_generation_tab(
    widget,
    parent: QWidget,
    workspace_root: Path,
) -> None:
    layout = QVBoxLayout(parent)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0)

    splitter = QSplitter(Qt.Orientation.Horizontal, parent)
    splitter.setChildrenCollapsible(False)
    try:
        splitter.setOpaqueResize(True)
    except Exception:
        pass
    layout.addWidget(splitter, 1)
    widget._main_splitter = splitter

    from .workspace_chrome import build_project_panel, install_workspace_menus
    left_panel = build_project_panel(
        widget, parent, layout, str(workspace_root), _create_context_path_row
    )

    center_panel = QWidget(parent)
    center_panel.setMinimumWidth(0)
    center_panel.setSizePolicy(
        QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding
    )
    center_layout = QVBoxLayout(center_panel)
    center_layout.setContentsMargins(4, 4, 4, 4)
    center_layout.setSpacing(4)

    widget.workspace_center_host = QMainWindow(center_panel)
    widget.workspace_center_host.setObjectName("codegenEditorDockHost")
    widget.workspace_center_host.setWindowFlags(Qt.WindowType.Widget)
    center_layout.addWidget(widget.workspace_center_host, 1)





    from .workspace_tabs import CodeWorkspaceTabs
    widget.workspace_tools_tabs = CodeWorkspaceTabs(parent)
    widget.workspace_tools_tabs.setObjectName("codegenWorkspaceTools")
    widget.workspace_tools_tabs.setDocumentMode(True)
    code_tab = QWidget(center_panel)
    widget.code_panel = code_tab
    code_tab_layout = QVBoxLayout(code_tab)
    code_tab_layout.setContentsMargins(8, 8, 8, 8)
    code_tab_layout.setSpacing(8)
    code_context_row = QHBoxLayout()
    code_context_row.setSpacing(8)
    widget.code_tab_file_prefix = QLabel(
        QCoreApplication.translate("UIGenerationTab", "Файл")
    )
    widget.code_tab_file_prefix.setStyleSheet(
        " font-size: 11px; font-weight: 600;"
    )
    code_context_row.addWidget(widget.code_tab_file_prefix)
    widget.code_tab_file_label = QLabel(
        QCoreApplication.translate("UIGenerationTab", "Файл не открыт")
    )
    widget.code_tab_file_label.setTextFormat(Qt.TextFormat.PlainText)
    widget.code_tab_file_label.setStyleSheet(" font-size: 11px;")
    widget.code_tab_file_label.setWordWrap(True)
    code_context_row.addWidget(widget.code_tab_file_label, 1)
    code_tab_layout.addLayout(code_context_row)

    widget.document_tabs = QTabBar(code_tab)
    widget.document_tabs.setDocumentMode(True)
    widget.document_tabs.setTabsClosable(True)
    widget.document_tabs.setExpanding(False)
    widget.document_tabs.setMovable(False)
    widget.document_tabs.setElideMode(Qt.TextElideMode.ElideMiddle)
    widget.document_tabs.setAccessibleName(
        QCoreApplication.translate("UIGenerationTab", "Открытые документы")
    )
    widget.document_tabs.currentChanged.connect(widget._on_document_tab_changed)
    widget.document_tabs.tabCloseRequested.connect(
        widget._on_document_tab_close_requested
    )
    code_tab_layout.addWidget(widget.document_tabs)

    widget.result_text = create_primary_code_editor(code_tab)
    code_tab_layout.addWidget(editor_widget_for_layout(widget.result_text), 1)
    widget.workspace_center_host.setCentralWidget(code_tab)

    plan_tab = QWidget(widget.workspace_tools_tabs)
    plan_tab.setMinimumWidth(0)
    plan_layout = QVBoxLayout(plan_tab)
    plan_layout.setContentsMargins(8, 8, 8, 8)
    plan_layout.setSpacing(8)

    widget.plan_summary_label = _create_tab_summary_label(
        plan_tab,
        QCoreApplication.translate("UIGenerationTab", "Пока нет плана.")
    )
    plan_layout.addWidget(widget.plan_summary_label)

    plan_splitter = QSplitter(Qt.Orientation.Horizontal, plan_tab)
    plan_splitter.setChildrenCollapsible(False)
    plan_splitter.setMinimumWidth(0)

    widget.plan_list = QListWidget(plan_splitter)
    widget.plan_list.setMinimumWidth(220)
    plan_splitter.addWidget(widget.plan_list)

    widget.plan_preview = create_text_display(plan_tab)
    try:
        widget.plan_preview.setReadOnly(True)
    except Exception:
        pass
    plan_splitter.addWidget(widget.plan_preview)

    plan_splitter.setStretchFactor(0, 0)
    plan_splitter.setStretchFactor(1, 1)
    plan_splitter.setSizes([260, 960])
    plan_layout.addWidget(plan_splitter, 1)

    widget._tools_plan_index = widget.workspace_tools_tabs.addTab(
        plan_tab,
        QCoreApplication.translate("UIGenerationTab", "План"),
    )

    changes_tab = QWidget(widget.workspace_tools_tabs)
    changes_tab.setMinimumWidth(0)
    changes_layout = QVBoxLayout(changes_tab)
    changes_layout.setContentsMargins(8, 8, 8, 8)
    changes_layout.setSpacing(8)

    changes_actions = _create_tab_actions_row()
    widget.changes_actions_row = changes_actions

    widget.change_open_in_code_btn = QPushButton(
        QCoreApplication.translate("UIGenerationTab", "Открыть в Код")
    )
    widget.change_open_in_code_btn.setStyleSheet(BTN_STYLE_SMALL)
    widget.change_open_in_code_btn.clicked.connect(widget._open_selected_change_in_code)
    changes_actions.addWidget(widget.change_open_in_code_btn)

    widget.change_copy_diff_btn = QPushButton(
        QCoreApplication.translate("UIGenerationTab", "Копировать изменения")
    )
    set_compact_icon(widget.change_copy_diff_btn, QCoreApplication.translate("UIGenerationTab", "Копировать изменения"), glyph="copy")
    widget.change_copy_diff_btn.setStyleSheet(BTN_STYLE_SMALL)
    widget.change_copy_diff_btn.clicked.connect(widget._copy_selected_change_diff)
    changes_actions.addWidget(widget.change_copy_diff_btn)

    changes_actions.addStretch(1)
    changes_layout.addLayout(changes_actions)

    widget.changes_summary = _ChangesSummaryView(changes_tab)
    widget.changes_summary.setPlainText(
        QCoreApplication.translate("UIGenerationTab", "Выберите изменение для просмотра.")
    )
    widget.change_recovery_label = _create_change_recovery_label(changes_tab)
    changes_layout.addWidget(widget.change_recovery_label)
    changes_layout.addWidget(widget.changes_summary)

    changes_splitter = QSplitter(Qt.Orientation.Horizontal, changes_tab)
    changes_splitter.setChildrenCollapsible(False)
    changes_splitter.setMinimumWidth(0)

    widget.changes_list = QListWidget(changes_splitter)
    widget.changes_list.setMinimumWidth(220)
    changes_splitter.addWidget(widget.changes_list)

    widget.change_preview = create_text_display(changes_tab)
    try:
        widget.change_preview.setReadOnly(True)
    except Exception:
        pass
    changes_splitter.addWidget(widget.change_preview)

    changes_splitter.setStretchFactor(0, 0)
    changes_splitter.setStretchFactor(1, 1)
    changes_splitter.setSizes([240, 980])
    changes_layout.addWidget(changes_splitter, 1)

    widget._tools_changes_index = widget.workspace_tools_tabs.addTab(
        changes_tab,
        QCoreApplication.translate("UIGenerationTab", "Изменения"),
    )

    tasks_tab = QWidget(widget.workspace_tools_tabs)
    tasks_tab.setMinimumWidth(0)
    tasks_layout = QVBoxLayout(tasks_tab)
    tasks_layout.setContentsMargins(8, 8, 8, 8)
    tasks_layout.setSpacing(8)

    widget.tasks_summary_label = _create_tab_summary_label(
        tasks_tab,
        QCoreApplication.translate("UIGenerationTab", "Пока нет шагов плана.")
    )
    tasks_layout.addWidget(widget.tasks_summary_label)

    tasks_splitter = QSplitter(Qt.Orientation.Horizontal, tasks_tab)
    tasks_splitter.setChildrenCollapsible(False)
    tasks_splitter.setMinimumWidth(0)

    widget.tasks_list = QListWidget(tasks_splitter)
    widget.tasks_list.setMinimumWidth(220)
    tasks_splitter.addWidget(widget.tasks_list)

    widget.task_preview = create_text_display(tasks_tab)
    try:
        widget.task_preview.setReadOnly(True)
    except Exception:
        pass
    tasks_splitter.addWidget(widget.task_preview)

    tasks_splitter.setStretchFactor(0, 0)
    tasks_splitter.setStretchFactor(1, 1)
    tasks_splitter.setSizes([260, 960])
    tasks_layout.addWidget(tasks_splitter, 1)

    widget._tools_tasks_index = widget.workspace_tools_tabs.addTab(
        tasks_tab,
        QCoreApplication.translate("UIGenerationTab", "Шаги плана"),
    )

    widget.action_requests_panel = AgentIdeActionRequestsPanel(widget.workspace_tools_tabs)
    widget.action_requests_panel.request_resolved.connect(
        widget._on_action_request_resolved
    )
    widget.action_requests_panel.attention_requested.connect(
        lambda: widget._show_workspace_tool("requests")
    )
    widget._tools_requests_index = widget.workspace_tools_tabs.addTab(
        widget.action_requests_panel,
        QCoreApplication.translate("UIGenerationTab", "Запросы от агента"),
    )

    widget.runtime_console_panel = QWidget(parent)
    widget.runtime_console_panel.setObjectName("codegenRuntimeConsolePanel")
    widget.runtime_console_panel.setMinimumWidth(0)
    runtime_tab_layout = QVBoxLayout(widget.runtime_console_panel)
    runtime_tab_layout.setContentsMargins(8, 8, 8, 8)
    runtime_tab_layout.setSpacing(6)
    widget.runtime_summary_label = _create_tab_summary_label(
        widget.runtime_console_panel,
        QCoreApplication.translate("UIGenerationTab", "Консоль запуска: ожидание")
    )
    runtime_tab_layout.addWidget(widget.runtime_summary_label)
    widget.runtime_log_text = create_text_display(widget.runtime_console_panel)
    try:
        widget.runtime_log_text.setReadOnly(True)
    except Exception:
        pass
    runtime_tab_layout.addWidget(widget.runtime_log_text, 1)

    materials_tab = QWidget(widget.workspace_tools_tabs)
    materials_tab.setMinimumWidth(0)
    materials_layout = QVBoxLayout(materials_tab)
    materials_layout.setContentsMargins(8, 8, 8, 8)
    materials_layout.setSpacing(8)

    widget.materials_summary_label = _create_tab_summary_label(
        materials_tab,
        QCoreApplication.translate("UIGenerationTab", "Выберите материал для просмотра."),
    )
    materials_layout.addWidget(widget.materials_summary_label)

    materials_actions = _create_tab_actions_row()
    widget.materials_actions_row = materials_actions

    widget.material_open_in_code_btn = QPushButton(
        QCoreApplication.translate("UIGenerationTab", "Открыть в Код")
    )
    widget.material_open_in_code_btn.setStyleSheet(_secondary_tab_action_style())
    widget.material_open_in_code_btn.clicked.connect(widget._open_selected_material_in_code)
    materials_actions.addWidget(widget.material_open_in_code_btn)

    widget.material_delete_btn = QPushButton(
        QCoreApplication.translate("UIGenerationTab", "Удалить")
    )
    widget.material_delete_btn.setStyleSheet(_secondary_tab_action_style())
    widget.material_delete_btn.clicked.connect(widget._delete_selected_material)
    materials_actions.addWidget(widget.material_delete_btn)

    materials_actions.addStretch(1)
    materials_layout.addLayout(materials_actions)

    materials_splitter = QSplitter(Qt.Orientation.Horizontal, materials_tab)
    materials_splitter.setChildrenCollapsible(False)
    materials_splitter.setMinimumWidth(0)

    widget.materials_list = QListWidget(materials_splitter)
    widget.materials_list.setMinimumWidth(220)
    materials_splitter.addWidget(widget.materials_list)

    widget.material_preview = create_text_display(materials_tab)
    try:
        widget.material_preview.setReadOnly(True)
    except Exception:
        pass
    materials_splitter.addWidget(widget.material_preview)

    materials_splitter.setStretchFactor(0, 0)
    materials_splitter.setStretchFactor(1, 1)
    materials_splitter.setSizes([240, 980])
    materials_layout.addWidget(materials_splitter, 1)

    widget._tools_materials_index = widget.workspace_tools_tabs.addTab(
        materials_tab,
        QCoreApplication.translate("UIGenerationTab", "Материалы"),
    )
    widget._tools_runtime_index = widget.workspace_tools_tabs.insertTab(
        0, widget.runtime_console_panel,
        QCoreApplication.translate("UIGenerationTab", "Вывод"),
    )
    from ide_interaction.codegen.terminal.panel import TerminalPanel
    widget.terminal_panel = TerminalPanel(workspace_root, widget.workspace_tools_tabs)
    widget._tools_terminal_index = widget.workspace_tools_tabs.insertTab(
        1, widget.terminal_panel,
        QCoreApplication.translate("UIGenerationTab", "Терминал"),
    )
    for name, panel in (("plan", plan_tab), ("tasks", tasks_tab),
                        ("requests", widget.action_requests_panel),
                        ("changes", changes_tab), ("materials", materials_tab)):
        setattr(widget, "_tools_" + name + "_index", widget.workspace_tools_tabs.indexOf(panel))
    widget.workspace_tools_tabs.setCurrentIndex(0)

    from .chat_panel import setup_chat_panel
    right_panel = setup_chat_panel(widget, parent)

    widget._current_code_file = None

    widget.builder_settings_dialog = None

    refresh_codegen_chat_picker = getattr(
        widget, "_refresh_codegen_chat_model_picker", None
    )
    if callable(refresh_codegen_chat_picker):
        try:
            refresh_codegen_chat_picker(reload_models=False)
        except Exception:
            pass

    splitter.addWidget(left_panel)
    splitter.addWidget(center_panel)
    splitter.addWidget(right_panel)

    splitter.setStretchFactor(0, 0)
    splitter.setStretchFactor(1, 1)
    splitter.setStretchFactor(2, 0)
    center_panel.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
    center_panel.setMinimumWidth(center_panel.fontMetrics().horizontalAdvance("0" * 36))
    right_panel.setMinimumWidth(right_panel.fontMetrics().horizontalAdvance("0" * 38))
    splitter.setSizes(list(DEFAULT_WORKSPACE_PANEL_SIZES))
    install_workspace_menus(widget, parent, layout)

