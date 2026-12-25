"""Processing Agent entry and options; execution and chat remain domain-owned."""

from PySide6.QtCore import QEvent, QObject, QSignalBlocker, Qt
import logging

from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel,
    QPlainTextEdit, QPushButton, QToolButton, QVBoxLayout, QWidget,
)

from ui_common.agent_ui_hooks import agent_ui_hooks
from ui_common.assets import load_icon

logger = logging.getLogger(__name__)


class ProcessingAgentControls(QObject):
    def __init__(self, panel, root):
        super().__init__(panel)
        self.panel = panel
        panel.processing_agent_controls = self
        self.bar = QWidget(panel)
        self.bar.setObjectName("CVAgentToolbar")
        self.bar_layout = QVBoxLayout(self.bar)
        self.bar_layout.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        self.bar_layout.addLayout(row)
        self.launcher = QPushButton(self.bar)
        self.launcher.setObjectName("CVAgentOpen")
        self.launcher.clicked.connect(lambda: agent_ui_hooks().open_cv_workspace(panel))
        row.addWidget(self.launcher)
        self._quick_busy = False
        self.quick_button = QToolButton(self.bar)
        self.quick_button.setObjectName("CVAgentQuick")
        self.quick_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.quick_button.setIcon(load_icon("play.svg"))
        self.quick_button.clicked.connect(self._quick_requested)
        row.addWidget(self.quick_button)
        self.options_button = QToolButton(self.bar)
        self.options_button.setObjectName("CVAutoTuneOptions")
        self.options_button.setIcon(load_icon("settings.svg"))
        self.options_button.clicked.connect(self.open_options)
        row.addWidget(self.options_button)
        row.addStretch(1)
        self.quick_status = QLabel(self.bar)
        self.quick_status.setObjectName("CVAgentQuickStatus")
        self.quick_status.setWordWrap(True)
        self.quick_status.setTextFormat(Qt.TextFormat.PlainText)
        self.quick_status.hide()
        self.bar_layout.addWidget(self.quick_status)
        root.insertWidget(0, self.bar)

        self.dialog = QDialog(panel)
        self.dialog.setObjectName("CVAutoTuneOptionsDialog")
        self.dialog.setWindowModality(Qt.WindowModality.NonModal)
        layout = QVBoxLayout(self.dialog)
        self.model_label = QLabel(self.dialog)
        self.model_label.setWordWrap(True)
        layout.addWidget(self.model_label)
        self.include_project_context = QCheckBox(self.dialog)
        self.include_project_context.setObjectName("CVAgentQuickProjectContext")
        self.include_project_context.toggled.connect(self._project_context_changed)
        layout.addWidget(self.include_project_context)
        self.option_widgets = []
        for name in ("auto_apply_future_chk", "auto_tune_new_regions_chk"):
            widget = getattr(panel, name, None)
            if widget is not None:
                layout.addWidget(widget)
                self.option_widgets.append(widget)
        self.ask = QCheckBox(self.dialog)
        self.ask.setObjectName("CVAutoTuneAskMessage")
        self.ask.toggled.connect(self._ask_changed)
        layout.addWidget(self.ask)
        self.repeat = QCheckBox(self.dialog)
        self.repeat.setObjectName("CVAutoTuneRepeatMessage")
        self.repeat.toggled.connect(self._repeat_changed)
        layout.addWidget(self.repeat)
        self.message_label = QLabel(self.dialog)
        layout.addWidget(self.message_label)
        self.message = QPlainTextEdit(self.dialog)
        self.message.setObjectName("CVAutoTuneReusableMessage")
        self.message.setMinimumHeight(self.message.fontMetrics().lineSpacing() * 4)
        self.message.textChanged.connect(self._message_changed)
        layout.addWidget(self.message)
        self.error = QLabel(self.dialog)
        self.error.setObjectName("CVAutoTuneReusableMessageError")
        self.error.setWordWrap(True)
        self.error.hide()
        layout.addWidget(self.error)
        self.explanation = QLabel(self.dialog)
        self.explanation.setWordWrap(True)
        layout.addWidget(self.explanation)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self.dialog)
        self.buttons.rejected.connect(self.dialog.close)
        layout.addWidget(self.buttons)
        panel.installEventFilter(self)
        self.refresh()

    def _settings(self):
        from screen_selector.cv.auto_tune.ui import _settings_manager_for_panel
        return _settings_manager_for_panel(self.panel)

    def _ask_changed(self, checked):
        self._settings().set_setting("cv.autotune.new_regions.ask_prompt", checked)

    def _project_context_changed(self, checked):
        self._settings().set_setting("cv.agent.quick_project_context", checked)

    def _quick_requested(self):
        agent_ui_hooks().open_cv_workspace(self.panel, quick=True)

    def set_quick_status(self, text, *, busy=False):
        """Project the quick-request owner's status without opening its chat."""
        self._quick_busy = bool(busy)
        self.quick_status.setText(text)
        self.quick_status.setVisible(bool(text))
        self.quick_button.setEnabled(self.launcher.isEnabled() and not self._quick_busy)

    def sync_agent(self):
        """Whether the agent can be opened now, by the settings."""
        try:
            refusal = agent_ui_hooks().cv_agent_refusal(self.panel)
        except RuntimeError:
            logger.exception("CV Agent UI composition is unavailable")
            refusal = self.tr("Компонент агента не подключён к приложению.")
        self.launcher.setEnabled(not refusal)
        self.launcher.setToolTip(refusal or self.tr(
            "Открыть чат выбранной рамки. Открытие окна не отправляет запрос."))
        self.quick_button.setEnabled(not refusal and not self._quick_busy)

    def _repeated_message(self):
        from screen_selector.cv.auto_tune.new_region_workflow import repeated_message
        return repeated_message(self.panel)

    def _repeat_changed(self, checked):
        self._repeated_message().enabled = checked
        self.ask.setEnabled(not checked)

    def _message_changed(self):
        from screen_selector.cv.auto_tune.ui import _normalize_auto_tune_prompt_text
        text = _normalize_auto_tune_prompt_text(self.message.toPlainText())
        valid = len(text) <= 4000
        self.error.setVisible(not valid)
        # Do not let an invalid editor silently preserve another executable goal.
        self.repeat.setEnabled(valid)
        if not valid:
            self.repeat.setChecked(False)
            return
        self._repeated_message().text = text

    def open_options(self):
        self.refresh()
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()

    def refresh(self):
        self.sync_agent()
        # The legacy one-shot controls remain available to their internal callers,
        # but the processing panel has one user entry into the standard Agent.
        for name in ("auto_tune_btn", "auto_tune_mode_combo",
                     "auto_tune_prompt_mode_btn", "auto_tune_prompt_edit_btn",
                     "auto_tune_prompt_mic_btn", "auto_tune_status_card",
                     "delegate_algo_chk", "auto_tune_model_combo",
                     "llm_debug_toggle_chk", "llm_settings_btn"):
            widget = getattr(self.panel, name, None)
            if widget is not None:
                widget.hide()
        for widget in self.option_widgets:
            widget.show()
        from .constants import get_current_algo_ui_mode, UI_MODE_NO_PROCESSING, UI_MODE_INVALID
        future = getattr(self.panel, "auto_apply_future_chk", None)
        if future is not None:
            future.setEnabled(get_current_algo_ui_mode(self.panel) not in {
                UI_MODE_NO_PROCESSING, UI_MODE_INVALID,
            })
        with QSignalBlocker(self.repeat):
            self.repeat.setChecked(self._repeated_message().enabled)
        with QSignalBlocker(self.ask):
            self.ask.setChecked(bool(self._settings().get_setting(
                "cv.autotune.new_regions.ask_prompt", True)))
        with QSignalBlocker(self.include_project_context):
            self.include_project_context.setChecked(bool(self._settings().get_setting("cv.agent.quick_project_context")))
        self.ask.setEnabled(not self.repeat.isChecked())
        if not self.message.hasFocus() and self.error.isHidden():
            with QSignalBlocker(self.message):
                self.message.setPlainText(self._repeated_message().text)
        self.retranslate_ui()

    def retranslate_ui(self):
        self.launcher.setText(self.tr("Агент обработки"))
        self.launcher.setAccessibleName(self.tr("Агент обработки исходной рамки"))
        self.quick_button.setText(self.tr("Подобрать обработку"))
        self.quick_button.setAccessibleName(self.tr("Быстрый подбор обработки агентом"))
        self.quick_button.setToolTip(self.tr("Отправить изображение выбранной рамки без сообщения, с полезной историей и обработкой текущего проекта. Результат появится в панели компьютерного зрения; чат можно открыть отдельно."))
        self.include_project_context.setText(self.tr("Добавлять описания всех рамок проекта"))
        self.include_project_context.setToolTip(self.tr("Для следующего быстрого подбора добавить описания других рамок и доступные сведения проекта. Полезная история и сохранённые схемы обработки этого проекта используются и без этой настройки."))
        self.options_button.setAccessibleName(self.tr("Настройки агента обработки"))
        self.options_button.setToolTip(self.tr("Настройки агента обработки"))
        self.dialog.setWindowTitle(self.tr("Настройки агента обработки"))
        self.model_label.setText(self.tr("Модель и исполнитель выбираются в чате агента."))
        self.ask.setText(self.tr("Запрашивать сообщение для новой рамки"))
        self.ask.setToolTip(self.tr("При автоматическом делегировании открывает чат. Если отключено и повторение сообщения выключено, отправляется только изображение новой рамки."))
        self.repeat.setText(self.tr("Повторять сообщение для новых рамок"))
        self.repeat.setToolTip(self.tr("Использовать последнее отправленное или указанное ниже сообщение при автоматическом делегировании новой рамки. Открытие чата само по себе ничего не отправляет."))
        self.message_label.setText(self.tr("Сообщение для повторения"))
        self.message.setAccessibleName(self.message_label.text())
        self.message.setPlaceholderText(self.tr("Необязательно. Пустое сообщение: обработать изображение без дополнительного описания."))
        self.error.setText(self.tr("Сократите сообщение до 4000 символов. Повторение отключено."))
        self.explanation.setText(self.tr("Новый текст вводится в обычном чате агента. Автоматическая отправка применяется только к новым рамкам при включённом делегировании."))
        future = getattr(self.panel, "auto_apply_future_chk", None)
        if future is not None:
            future.setText(self.tr("Использовать текущую схему для новых рамок"))
        self.buttons.button(QDialogButtonBox.StandardButton.Close).setText(self.tr("Закрыть"))

    def eventFilter(self, watched, event):
        if watched is self.panel and event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
            self.sync_agent()
        if watched is self.panel and event.type() in (QEvent.Type.Hide, QEvent.Type.Close):
            self.dialog.hide()
        return super().eventFilter(watched, event)
