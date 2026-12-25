"""Menus and compact toolbars for the code workspace, using existing commands."""
from __future__ import annotations

from ui_common.compact_icons import set_compact_icon

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication, QEvent, Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QFrame, QMenu, QMenuBar, QPushButton,
    QStyle, QToolBar, QToolButton, QVBoxLayout, QWidget,
)



class CommandAction(QAction):
    """A menu/keyboard entry sharing the controller-owned button's enabled state."""

    def __init__(self, button, source_text, parent, shortcut=None):
        super().__init__(QCoreApplication.translate('CodeWorkspaceChrome', source_text), parent)
        self.button = button
        self.source_text = source_text
        self.triggered.connect(button.click)
        button.installEventFilter(self)
        self.setEnabled(button.isEnabled())
        if shortcut:
            self.setShortcut(QKeySequence(shortcut))

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.EnabledChange:
            self.setEnabled(self.button.isEnabled())
        return False


def build_project_panel(widget, parent, layout, projects_dir, path_row):
    from pathlib import Path
    from .explorer import FileExplorerWidget
    from .navigation_widgets import ObjectsPanel

    panel = QFrame(parent)
    panel.setObjectName("codegenProjectPanel")
    column = QVBoxLayout(panel)
    column.setContentsMargins(6, 4, 6, 4)
    column.setSpacing(4)
    widget.project_panel = panel
    widget.project_details_toggle = QToolButton(panel)
    widget.project_details_toggle.setText(QCoreApplication.translate('CodeWorkspaceChrome', "Проект"))
    widget.project_details_toggle.setCheckable(True)
    widget.project_details_toggle.setArrowType(Qt.ArrowType.RightArrow)
    widget.project_details_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    widget.project_details_toggle.setObjectName("codegenProjectDetailsToggle")
    column.addWidget(widget.project_details_toggle)
    details = QWidget(panel)
    details_layout = QVBoxLayout(details)
    details_layout.setContentsMargins(0, 0, 0, 4)
    for attr, caption, handler in (
        ("json", "JSON:", widget._select_project_json),
        ("output", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Папка:"), widget._select_output_dir),
    ):
        row, label, path, button = path_row(details, QCoreApplication.translate('CodeWorkspaceChrome', caption))
        setattr(widget, attr + "_label", label)
        setattr(widget, attr + "_path_label", path)
        setattr(widget, "select_" + attr + "_btn", button)
        button.clicked.connect(handler)
        button.setAccessibleName(
            QCoreApplication.translate("CodeWorkspaceChrome", "Выбрать JSON проекта") if attr == "json"
            else QCoreApplication.translate("CodeWorkspaceChrome", "Выбрать рабочую папку")
        )
        details_layout.addLayout(row)
    details.hide()
    widget.project_details_toggle.toggled.connect(details.setVisible)
    widget.project_details_toggle.toggled.connect(
        lambda checked: widget.project_details_toggle.setArrowType(
            Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow
        )
    )
    column.addWidget(details)
    widget.file_explorer = FileExplorerWidget(panel)
    widget.file_explorer.file_open_requested.connect(widget._open_code_path)
    widget.file_explorer.set_root_path(Path(projects_dir))
    from .workspace_tabs import CodeWorkspaceTabs
    widget.project_tabs = CodeWorkspaceTabs(panel)
    widget.project_tabs.setObjectName("codegenProjectTabs")
    widget.project_tabs.addTab(widget.file_explorer, QCoreApplication.translate('CodeWorkspaceChrome', "Файлы"))
    widget.objects_panel = ObjectsPanel(widget.project_tabs)
    widget.project_tabs.addTab(widget.objects_panel, QCoreApplication.translate('CodeWorkspaceChrome', "Объекты"))
    column.addWidget(widget.project_tabs, 1)

    # These controls remain the single command endpoints used by controllers.
    commands = (
        ("open_file_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Открыть файл…"), "_open_code_file"),
        ("save_file_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Сохранить"), "_save_code_file"),
        ("save_as_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Сохранить как…"), "_save_code_file_as"),
        ("reload_file_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Перечитать с диска"), "_reload_active_code_file"),
        ("undo_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Откатить правку агента"), "_undo_last_edit"),
        ("history_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "История правок"), "_show_edit_history"),
        ("run_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Запуск"), "_run_code_file"),
        ("debug_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Отладка Python (F6)"), "_debug_code_file"),
        ("stop_run_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Остановить"), "_stop_code_run"),
        ("restart_run_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Перезапустить"), "_restart_code_run"),
        ("open_runtime_log_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Открыть лог"), "_open_runtime_log_file"),
        ("fix_runtime_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Исправить по логу"), "_start_runtime_fix_preview"),
        ("runtime_export_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Экспорт диагностики"), "_export_run_diagnostics"),
        ("runtime_view_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Диагностика"), "_show_runtime_diagnostics_dialog"),
        ("open_runtime_dir_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Папка запуска"), "_open_runtime_workdir"),
        ("runtime_history_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "История запусков"), "_show_run_history_dialog"),
    )
    for name, caption, method in commands:
        button = QPushButton(QCoreApplication.translate('CodeWorkspaceChrome', caption), parent)
        button.setObjectName("codegen_" + name)
        button.setToolTip(QCoreApplication.translate('CodeWorkspaceChrome', caption))
        button.setAccessibleName(QCoreApplication.translate('CodeWorkspaceChrome', caption))
        button.clicked.connect(getattr(widget, method))
        button.hide()
        setattr(widget, name, button)
    widget.undo_btn.setEnabled(False)
    widget.history_btn.setEnabled(False)
    widget.workspace_toolbar = QToolBar(parent)
    widget.workspace_toolbar.setObjectName("codegenWorkspaceToolbar")
    widget.workspace_toolbar.setMovable(False)
    for name, caption, icon in (
        ("navigation_back_action", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Предыдущий переход"), QStyle.StandardPixmap.SP_ArrowBack),
        ("navigation_forward_action", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Следующий переход"), QStyle.StandardPixmap.SP_ArrowForward),
    ):
        action = widget.workspace_toolbar.addAction(parent.style().standardIcon(icon), QCoreApplication.translate('CodeWorkspaceChrome', caption))
        action.setObjectName("codegen_" + name)
        action.setEnabled(False)
        setattr(widget, name, action)
    widget.workspace_toolbar.addSeparator()
    for name, icon in (
        ("open_file_btn", "folder-open"),
        ("save_file_btn", "save"),
        ("run_btn", "play"),
        ("debug_btn", "search"),
        ("stop_run_btn", "stop"),
        ("restart_run_btn", "refresh"),
    ):
        if name == "run_btn":
            widget.workspace_toolbar.addSeparator()
        button = getattr(widget, name)
        set_compact_icon(button, button.accessibleName(), glyph=icon)
        action = widget.workspace_toolbar.addWidget(button)
        action.setVisible(True)
        button.show()
    layout.insertWidget(0, widget.workspace_toolbar)
    return panel


def install_workspace_menus(widget, parent, layout):
    bar = QMenuBar(parent)
    bar.setObjectName("codegenWorkspaceMenuBar")
    widget.workspace_menu_bar = bar
    widget.workspace_commands = []
    widget.workspace_menus = []
    def menu(caption):
        item = bar.addMenu(QCoreApplication.translate('CodeWorkspaceChrome', caption))
        widget.workspace_menus.append((item, caption))
        return item
    def command(menu, attr, caption, shortcut=None):
        action = CommandAction(getattr(widget, attr), caption, bar, shortcut)
        menu.addAction(action)
        widget.workspace_commands.append(action)
        return action
    file = menu(QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Файл"))
    command(file, "open_file_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Открыть файл…"), "Ctrl+O")
    command(file, "save_file_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Сохранить"), "Ctrl+S")
    command(file, "save_as_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Сохранить как…"), "Ctrl+Shift+S")
    command(file, "reload_file_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Перечитать с диска"))
    file.addSeparator()
    command(file, "select_json_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Выбрать JSON проекта…"))
    command(file, "select_output_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Выбрать рабочую папку…"))
    edits = menu(QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Правки агента"))
    command(edits, "undo_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Откатить последнюю правку агента"))
    command(edits, "history_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "История правок"))
    view = menu(QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Вид"))
    widget.workspace_view_menu = view
    widget.workspace_panel_actions = {}
    for caption, panel, key in ((QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Проводник"), widget.project_panel, "Ctrl+B"),
                                (QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Чат агента"), widget.agent_panel, "Ctrl+Alt+B")):
        action = view.addAction(QCoreApplication.translate('CodeWorkspaceChrome', caption))
        action.setCheckable(True)
        action.setChecked(True)
        action.setShortcut(QKeySequence(key))
        action.toggled.connect(panel.setVisible)
        widget.workspace_panel_actions[panel.objectName()] = action
        widget.workspace_menus.append((action, caption))
    terminal_action = view.addAction(QCoreApplication.translate('CodeWorkspaceChrome', "Терминал"))
    terminal_action.setObjectName("codegenTerminalToggle")
    terminal_action.setShortcut(QKeySequence("Ctrl+`"))
    terminal_action.triggered.connect(widget.toggle_terminal_panel)
    widget.workspace_menus.append((terminal_action, QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Терминал")))
    widget.workspace_terminal_toggle = terminal_action
    new_terminal_action = view.addAction(QCoreApplication.translate('CodeWorkspaceChrome', "Новый терминал"))
    new_terminal_action.setObjectName("codegenNewTerminalAction")
    new_terminal_action.setShortcut(QKeySequence("Ctrl+Shift+`"))
    new_terminal_action.triggered.connect(widget.new_terminal)
    widget.workspace_menus.append((new_terminal_action, QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Новый терминал")))
    widget.workspace_new_terminal_action = new_terminal_action
    run = menu(QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Запуск"))
    command(run, "run_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Запустить файл"), "F5")
    command(run, "debug_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Отладка Python"))
    command(run, "stop_run_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Остановить выполнение"), "Shift+F5")
    command(run, "restart_run_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Перезапустить"), "Ctrl+Shift+F5")
    run.addSeparator()
    for attr, caption in (("open_runtime_log_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Открыть лог")),
                          ("runtime_view_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Диагностика")),
                          ("runtime_export_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Экспорт диагностики")),
                          ("runtime_history_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "История запусков")),
                          ("open_runtime_dir_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Папка запуска"))):
        action = command(run, attr, caption)
        if attr == "runtime_history_btn":
            widget.runtime_history_action = action
        elif attr == "open_runtime_dir_btn":
            widget.runtime_dir_action = action
    agent = menu(QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Агент"))
    command(agent, "open_codex_desktop_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Открыть в Codex Desktop"))
    for attr, caption in (("conversation_resume_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Продолжить диалог")),
                          ("conversation_replay_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Журнал диалога")),
                          ("check_llm_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Проверить подключение")),
                          ("settings_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Подключения и модели…")),
                          ("builder_settings_btn", QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Настройки Screph Code…"))):
        command(agent, attr, caption)
    extensions = menu(QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Расширения"))
    widget.workspace_extensions_menu = extensions
    action = extensions.addAction(QCoreApplication.translate('CodeWorkspaceChrome', "Расширения…"))
    action.setObjectName("codegenPluginManager")
    def show_plugins():
        from application_plugins.launcher import open_plugin_manager
        open_plugin_manager(widget.window(), settings_manager=widget.settings_manager)
    action.triggered.connect(show_plugins)
    widget.workspace_menus.append((action, QT_TRANSLATE_NOOP('CodeWorkspaceChrome', "Расширения…")))
    layout.insertWidget(0, bar)


def retranslate_workspace_chrome(widget):
    for item, text in widget.workspace_menus:
        if isinstance(item, QMenu):
            item.setTitle(QCoreApplication.translate('CodeWorkspaceChrome', text))
        else:
            item.setText(QCoreApplication.translate('CodeWorkspaceChrome', text))
    for action in widget.workspace_commands:
        action.setText(QCoreApplication.translate('CodeWorkspaceChrome', action.source_text))
    widget.project_details_toggle.setText(QCoreApplication.translate('CodeWorkspaceChrome', "Проект"))
    widget.project_tabs.setTabText(0, QCoreApplication.translate('CodeWorkspaceChrome', "Файлы"))
    widget.project_tabs.setTabText(1, QCoreApplication.translate('CodeWorkspaceChrome', "Объекты"))
    widget.navigation_back_action.setText(QCoreApplication.translate('CodeWorkspaceChrome', "Предыдущий переход"))
    widget.navigation_forward_action.setText(QCoreApplication.translate('CodeWorkspaceChrome', "Следующий переход"))
