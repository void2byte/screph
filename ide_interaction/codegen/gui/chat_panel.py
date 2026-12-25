"""Screph Code chat layout, using the same presentation widgets as Assistant."""
from __future__ import annotations

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel,
    QProgressBar, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from ui_common.agent_chat.composer import ChatComposer, ChatComposerFrame, ChatSubmitButton
from ui_common.agent_chat.controls import ChatChoiceCombo, ChatIconButton, ChatMenuButton, ChatOptionsMenu
from ui_common.agent_chat.footer import ChatFooterLayout
from ui_common.agent_chat.transcript_view import ChatTranscriptView
from ui_common.agents_stop import AgentsStoppedRow, StopAllAgentsButton
from ui_common.scroll_area import install_scroll_area_content_guard
from ui_common.icons import themed_icon



class ModelComboBox(ChatChoiceCombo):
    def __init__(self, refresh, parent=None):
        super().__init__(parent, compact_model=True)
        self._refresh = refresh

    def showPopup(self):
        self._refresh()
        super().showPopup()


def setup_chat_panel(widget, parent):
    widget._handoff_access_restricted = False
    widget._handoff_forced_access = False
    widget._handoff_previous_approval = False
    panel = QWidget(parent)
    panel.setObjectName("codegenAgentPanel")
    widget.agent_panel = panel
    layout = QVBoxLayout(panel)
    layout.setContentsMargins(8, 4, 8, 6)
    layout.setSpacing(6)

    header = QHBoxLayout()
    header.setProperty("screph_keep_spread_row", True)
    widget.agent_title_label = QLabel(panel)
    widget.agent_title_label.setStyleSheet("font-weight:600; color:palette(window-text);")
    header.addWidget(widget.agent_title_label, 1)
    from .chat_history_popup import CodegenChatHistoryPopup
    widget.chat_history_btn = ChatMenuButton(panel, glyph="log")
    widget.chat_history_btn.setObjectName("codegenChatHistory")
    widget.chat_history_popup = CodegenChatHistoryPopup(widget.chat_history_btn)
    widget.chat_history_btn.setMenu(widget.chat_history_popup)
    widget.chat_history_panel = widget.chat_history_popup.panel
    header.addWidget(widget.chat_history_btn)
    widget.chat_search_btn = ChatIconButton("magnifier", panel)
    widget.chat_search_btn.setObjectName("codegenChatSearch")
    header.addWidget(widget.chat_search_btn)
    widget.open_codex_desktop_btn = ChatIconButton("external", panel)
    widget.open_codex_desktop_btn.setObjectName("codegenOpenCodexDesktop")
    widget.open_codex_desktop_btn.clicked.connect(widget._open_codex_desktop)
    header.addWidget(widget.open_codex_desktop_btn)
    widget.chat_options_btn = ChatMenuButton(panel, glyph="more")
    widget.chat_options_btn.setObjectName("codegenChatOptions")
    widget.chat_options_menu = widget.chat_options_btn.menu()
    header.addWidget(widget.chat_options_btn)
    layout.addLayout(header)

    # File/session/connection information remains available without four persistent rows.
    widget.chat_details_panel = QWidget(panel)
    details_layout = QVBoxLayout(widget.chat_details_panel)
    details_layout.setContentsMargins(0, 0, 0, 0)
    for name in ("current_file_label", "conversation_identity_label", "llm_status_label"):
        label = QLabel(widget.chat_details_panel)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        details_layout.addWidget(label)
        setattr(widget, name, label)
    widget.chat_details_panel.hide()
    widget.chat_details_action = widget.chat_options_menu.addAction("")
    widget.chat_details_action.setIcon(themed_icon("information"))
    widget.chat_details_action.setCheckable(True)
    widget.chat_details_action.toggled.connect(widget.chat_details_panel.setVisible)
    widget.chat_menu_actions = []
    from .workspace_chrome import CommandAction
    for name, text, glyph, handler in (
        ("conversation_resume_btn", QT_TRANSLATE_NOOP('CodegenChatPanel', "Продолжить диалог"), "play", widget._resume_agent_conversation),
        ("conversation_replay_btn", QT_TRANSLATE_NOOP('CodegenChatPanel', "Журнал диалога"), "log", widget._replay_agent_conversation),
        ("check_llm_btn", QT_TRANSLATE_NOOP('CodegenChatPanel', "Проверить подключение"), "link", widget._check_llm_status),
        ("settings_btn", QT_TRANSLATE_NOOP('CodegenChatPanel', "Подключения и модели…"), "llm_settings", widget._open_llm_settings),
        ("builder_settings_btn", QT_TRANSLATE_NOOP('CodegenChatPanel', "Настройки Screph Code…"), "sliders", widget._open_codegen_settings_dialog),
    ):
        button = QPushButton(panel)
        button.clicked.connect(handler)
        button.hide()
        setattr(widget, name, button)
        action = CommandAction(button, text, widget.chat_options_menu)
        action.setIcon(themed_icon(glyph))
        widget.chat_options_menu.addAction(action)
        widget.chat_menu_actions.append((action, text))
    layout.addWidget(widget.chat_details_panel)

    widget.chat_view = ChatTranscriptView(panel)
    widget.chat_view.setObjectName("codegenChatTranscript")
    widget.chat_search_btn.clicked.connect(widget.chat_view.open_search)
    widget.chat_view.content_link_activated.connect(QDesktopServices.openUrl)
    layout.addWidget(widget.chat_view, 1)
    layout.addWidget(AgentsStoppedRow(panel))

    widget.chat_composer_card = ChatComposerFrame(panel)
    widget.chat_composer_card.setObjectName("codegenChatComposer")
    composer = widget.chat_composer_card.content_layout
    widget.chat_input = ChatComposer(widget.chat_composer_card)
    widget.chat_view.bind_search_shortcut(widget.chat_input)
    widget.chat_input.setObjectName("codegenChatInput")
    widget.chat_input.set_file_drop_enabled(True)
    widget.chat_input.files_dropped.connect(lambda paths: widget.chat_attachment_controller.add_paths(paths))
    composer.addWidget(widget.chat_input)

    widget.chat_attachments_bar = QScrollArea(widget.chat_composer_card)
    widget.chat_attachments_bar.setWidgetResizable(True)
    widget.chat_attachments_bar.setFrameShape(QFrame.Shape.NoFrame)
    widget.chat_attachments_bar.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    widget.chat_attachments_bar.setMaximumHeight(widget.fontMetrics().lineSpacing() * 3)
    widget.chat_attachments_bar.hide()
    widget.chat_attachments_container = QWidget(widget.chat_attachments_bar)
    widget.chat_attachments_layout = QHBoxLayout(widget.chat_attachments_container)
    widget.chat_attachments_layout.setContentsMargins(0, 0, 0, 0)
    widget.chat_attachments_layout.setSpacing(6)
    widget.chat_attachments_layout.addStretch(1)
    widget.chat_attachments_bar.setWidget(widget.chat_attachments_container)
    install_scroll_area_content_guard(widget.chat_attachments_bar, widget.chat_attachments_container,
                                      preserve_vertical=False, preserve_horizontal=True)
    composer.addWidget(widget.chat_attachments_bar)

    widget.codegen_chat_model_combo = ModelComboBox(
        lambda: widget._refresh_codegen_chat_model_picker(reload_models=True), widget.chat_composer_card)
    widget.codegen_chat_model_combo.setObjectName("codegenChatModel")
    widget.codegen_chat_model_combo.addItem(QCoreApplication.translate('CodegenChatPanel', "Модель не выбрана"), {"profile_id": "", "model_id": ""})
    widget.codegen_chat_model_combo.currentIndexChanged.connect(lambda _: widget._on_codegen_chat_model_changed())
    widget.chat_settings_menu = ChatOptionsMenu(widget.chat_composer_card)
    widget.chat_settings_menu.setObjectName("codegenChatSettings")
    widget.chat_settings_menu.setIcon(themed_icon("sliders"))
    widget.chat_agent_settings = widget.chat_settings_menu.body
    settings_layout = widget.chat_settings_menu.content_layout
    engine_row = QHBoxLayout()
    widget.codegen_chat_engine_label = QLabel(widget.chat_agent_settings)
    engine_row.addWidget(widget.codegen_chat_engine_label)
    widget.codegen_chat_backend_combo = QComboBox(widget.chat_agent_settings)
    widget.codegen_chat_backend_combo.setObjectName("codegenChatEngine")
    for text, value in ((QT_TRANSLATE_NOOP('CodegenChatPanel', "По подключению"), "auto"), ("Codex", "codex"), ("OpenHands", "openhands")):
        widget.codegen_chat_backend_combo.addItem(QCoreApplication.translate('CodegenChatPanel', text), value)
    settings = getattr(widget, "settings_manager", None)
    value = settings.get_setting("codegen.agent_backend", "auto") if settings is not None else "auto"
    widget.codegen_chat_backend_combo.setCurrentIndex(max(0, widget.codegen_chat_backend_combo.findData(value)))
    widget.codegen_chat_backend_combo.currentIndexChanged.connect(lambda _: widget._on_codegen_chat_backend_changed())
    engine_row.addWidget(widget.codegen_chat_backend_combo, 1)
    settings_layout.addLayout(engine_row)
    widget.agent_terminal_approval_checkbox = QCheckBox(widget.chat_agent_settings)
    settings_layout.addWidget(widget.agent_terminal_approval_checkbox)
    footer = ChatFooterLayout()
    widget.chat_footer = footer
    actions = footer.leading
    widget.chat_attach_btn = ChatMenuButton(widget.chat_composer_card)
    widget.chat_attach_btn.setObjectName("codegenAttachFiles")
    def attach_files():
        paths, _ = QFileDialog.getOpenFileNames(panel, QCoreApplication.translate('CodegenChatPanel', "Прикрепить файлы"))
        if paths:
            widget.chat_attachment_controller.add_paths(paths)
    widget.chat_attach_action = widget.chat_attach_btn.menu().addAction("")
    widget.chat_attach_action.setIcon(themed_icon("attach"))
    widget.chat_attach_action.triggered.connect(attach_files)
    actions.addWidget(widget.chat_attach_btn)
    from settings_modules.skills_browser_ports import skills_browser_ports
    from ui_common.agent_skills_controller import SkillChatController
    from llm.core.codegen_selection import resolve_codegen_backend
    widget.chat_skills_controller = SkillChatController(
        parent=panel, composer=widget.chat_input,
        settings_manager=widget.settings_manager,
        project_path_getter=lambda: str(
            getattr(widget, "_output_dir", None)
            or getattr(widget, "_project_json", None) or ""
        ),
        backend_getter=lambda: resolve_codegen_backend(
            widget.settings_manager, widget.codegen_chat_backend_combo.currentData()
        ),
        browser_ports=skills_browser_ports(),
        agent="code",
    )
    widget.chat_skills_controller.button.hide()
    widget.chat_skills_action = CommandAction(
        widget.chat_skills_controller.button, "", widget.chat_attach_btn.menu())
    widget.chat_skills_action.setIcon(themed_icon("book"))
    widget.chat_attach_btn.menu().addAction(widget.chat_skills_action)
    widget.chat_attach_btn.menu().addSeparator()
    widget.chat_attach_btn.menu().addMenu(widget.chat_settings_menu)
    widget.agent_tool_policy_combo = ChatChoiceCombo(widget.chat_composer_card)
    widget.agent_tool_policy_combo.setObjectName("codegenAgentAccess")
    for text, value, glyph in ((QT_TRANSLATE_NOOP('CodegenChatPanel', "Только чтение"), "read_only", "eye"),
                               (QT_TRANSLATE_NOOP('CodegenChatPanel', "Редактирование"), "edit", "edit"),
                               (QT_TRANSLATE_NOOP('CodegenChatPanel', "Агент"), "full", "shield")):
        widget.agent_tool_policy_combo.addItem(themed_icon(glyph), QCoreApplication.translate('CodegenChatPanel', text), value)
    widget.agent_tool_policy_combo.setCurrentIndex(widget.agent_tool_policy_combo.findData("full"))
    widget.agent_terminal_approval_checkbox.setChecked(True)
    actions.addWidget(widget.agent_tool_policy_combo)
    def sync_options(*_args):
        full = widget.agent_tool_policy_combo.currentData() == "full"
        widget.agent_terminal_approval_checkbox.setVisible(full)
        if not full:
            widget.agent_terminal_approval_checkbox.setChecked(False)
        if full and not widget.agent_terminal_approval_checkbox.isChecked():
            widget.agent_permission_hint.setText(QCoreApplication.translate('CodegenChatPanel', "Для команд агента включите «Разрешить команды агента»."))
        elif full:
            hint = QCoreApplication.translate('CodegenChatPanel', "Команды могут менять файлы вне журнала отката.")
            if getattr(widget, "_handoff_access_restricted", False):
                hint += " " + QCoreApplication.translate('CodegenChatPanel', "Перед завершением проверяется целостность переданного проекта.")
            widget.agent_permission_hint.setText(hint)
        elif widget.agent_tool_policy_combo.currentData() == "edit":
            widget.agent_permission_hint.setText(QCoreApplication.translate('CodegenChatPanel', "Агент может менять файлы без команд. Для команд выберите «Агент»."))
        else:
            widget.agent_permission_hint.setText(QCoreApplication.translate('CodegenChatPanel', "Агент только читает файлы. Для команд выберите «Агент»."))
        widget.agent_tool_policy_combo.setToolTip(widget.agent_permission_hint.text())
    widget.agent_permission_hint = QLabel(widget.chat_agent_settings)
    widget.agent_permission_hint.setObjectName("codegenAgentPermissionHint")
    widget.agent_permission_hint.setWordWrap(True)
    widget.agent_permission_hint.setMaximumWidth(widget.fontMetrics().horizontalAdvance("M" * 36))
    settings_layout.addWidget(widget.agent_permission_hint)
    widget.agent_tool_policy_combo.currentIndexChanged.connect(sync_options)
    widget.agent_terminal_approval_checkbox.toggled.connect(sync_options)
    widget._sync_agent_access_hint = sync_options
    sync_options()
    footer.trailing.addWidget(widget.codegen_chat_model_combo)
    widget.chat_voice_btn = ChatIconButton("mic", widget.chat_composer_card)
    widget.chat_voice_btn.setObjectName("codegenVoiceInput")
    widget.chat_voice_btn.clicked.connect(lambda: widget.chat_voice_controller.start())
    footer.trailing.addWidget(widget.chat_voice_btn)
    widget.chat_send_btn = ChatSubmitButton(widget.chat_composer_card)
    widget.chat_send_btn.bind_composer(widget.chat_input)
    widget.chat_send_btn.setObjectName("codegenChatSend")
    widget.chat_send_btn.send_requested.connect(widget._send_chat_message)
    widget.chat_send_btn.stop_requested.connect(widget._stop_current_tasks)
    footer.trailing.addWidget(widget.chat_send_btn)
    composer.addLayout(footer)
    layout.addWidget(widget.chat_composer_card)
    widget.progress_bar = QProgressBar(panel)
    widget.progress_bar.hide()
    widget.progress_bar.setMaximumHeight(widget.fontMetrics().lineSpacing())
    layout.addWidget(widget.progress_bar)
    widget.status_label = QLabel(panel)
    widget.status_label.setTextFormat(Qt.TextFormat.PlainText)
    widget.status_label.setWordWrap(True)
    status_row = QHBoxLayout()
    status_row.addWidget(widget.status_label, 1)
    status_row.addWidget(StopAllAgentsButton(panel))
    layout.addLayout(status_row)
    retranslate_chat_panel(widget)
    return panel


def retranslate_chat_panel(widget):
    widget.chat_history_panel.retranslate_ui()
    widget.agent_title_label.setText(QCoreApplication.translate('CodegenChatPanel', "Чат"))
    widget.codegen_chat_engine_label.setText(QCoreApplication.translate('CodegenChatPanel', "Движок"))
    for name, text in (("open_codex_desktop_btn", QT_TRANSLATE_NOOP('CodegenChatPanel', "Открыть рабочую папку и черновик в Codex Desktop")),
                       ("chat_search_btn", QT_TRANSLATE_NOOP('CodegenChatPanel', "Найти в диалоге")),
                       ("chat_history_btn", QT_TRANSLATE_NOOP('CodegenChatPanel', "История диалогов")),
                       ("chat_options_btn", QT_TRANSLATE_NOOP('CodegenChatPanel', "Действия диалога")),
                       ("chat_attach_btn", QT_TRANSLATE_NOOP('CodegenChatPanel', "Вложения и инструменты")), ("chat_voice_btn", QT_TRANSLATE_NOOP('CodegenChatPanel', "Голосовой ввод")),
                       ("agent_tool_policy_combo", QT_TRANSLATE_NOOP('CodegenChatPanel', "Доступ агента")),
                       ("codegen_chat_model_combo", QT_TRANSLATE_NOOP('CodegenChatPanel', "Модель этого диалога"))):
        control = getattr(widget, name)
        control.setToolTip(QCoreApplication.translate('CodegenChatPanel', text))
        control.setAccessibleName(QCoreApplication.translate('CodegenChatPanel', text))
        if isinstance(control, ChatIconButton):
            control.set_label(QCoreApplication.translate('CodegenChatPanel', text))
    widget.chat_details_action.setText(QCoreApplication.translate('CodegenChatPanel', "Сведения о диалоге"))
    widget.chat_attach_action.setText(QCoreApplication.translate('CodegenChatPanel', "Прикрепить файлы…"))
    widget.chat_settings_menu.setTitle(QCoreApplication.translate('CodegenChatPanel', "Параметры агента"))
    for action, text in widget.chat_menu_actions:
        action.setText(QCoreApplication.translate('CodegenChatPanel', text))
    widget.agent_terminal_approval_checkbox.setText(QCoreApplication.translate('CodegenChatPanel', "Разрешить команды агента"))
    widget.agent_terminal_approval_checkbox.setToolTip(QCoreApplication.translate('CodegenChatPanel', "Агент сможет выполнять команды. Команды могут изменять файлы вне журнала отката."))
    widget.agent_tool_policy_combo.setItemData(
        widget.agent_tool_policy_combo.findData("full"),
        QCoreApplication.translate('CodegenChatPanel', "Доступ к файлам и командам после разрешения ниже."),
        Qt.ItemDataRole.ToolTipRole,
    )
    widget.chat_input.retranslate_ui()
    widget.chat_skills_controller.retranslate_ui()
    widget.chat_skills_action.setText(widget.chat_skills_controller.button.text())
    widget.chat_send_btn.retranslate_ui()
    for combo, rows in ((widget.codegen_chat_backend_combo, (("auto", QT_TRANSLATE_NOOP('CodegenChatPanel', "По подключению")), ("codex", "Codex"), ("openhands", "OpenHands"))),
                        (widget.agent_tool_policy_combo, (("read_only", QT_TRANSLATE_NOOP('CodegenChatPanel', "Только чтение")),
                                                          ("edit", QT_TRANSLATE_NOOP('CodegenChatPanel', "Редактирование")),
                                                          ("full", QT_TRANSLATE_NOOP('CodegenChatPanel', "Агент"))))):
        for value, text in rows:
            combo.setItemText(combo.findData(value), QCoreApplication.translate('CodegenChatPanel', text))
    widget._sync_agent_access_hint()


def sync_handoff_access(widget, restricted: bool) -> None:
    """A Handoff never grants, revokes or changes the user's selected access."""
    widget._handoff_access_restricted = bool(restricted)
    widget._sync_agent_access_hint()
