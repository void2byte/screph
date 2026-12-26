"""Voice entry point settings project the common Agent preferences and role."""

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QVBoxLayout

from llm.ui.role_model_selector import RoleLlmModelSelector
from settings_modules.tabs.base_settings_tab import BaseSettingsTab

from ..settings_access import AIAgentSettingsAccess
from ..chat.roles import llm_feature_for_role, resolve_agent_role


class AgentVoiceSettingsTab(BaseSettingsTab):
    def __init__(self, settings_manager, parent=None):
        super().__init__(settings_manager, parent)
        self.setObjectName("agent_voice_settings")
        layout = QVBoxLayout(self)
        self.description = QLabel(self)
        self.description.setWordWrap(True)
        layout.addWidget(self.description)
        self.enabled_checkbox = QCheckBox(self)
        layout.addWidget(self.enabled_checkbox)
        # The themed combo has a maximum width; alone in a full-width row the
        # box layout centered it under a left-aligned caption.
        model_row = QHBoxLayout()
        layout.addLayout(model_row)
        self.model_label = QLabel(self)
        model_row.addWidget(self.model_label)
        self.model_selector = RoleLlmModelSelector(self, role="agent", settings_manager=settings_manager)
        self.model_label.setBuddy(self.model_selector.combo)
        model_row.addWidget(self.model_selector)
        model_row.addStretch(1)
        self.model_scope_hint = QLabel(self)
        self.model_scope_hint.setObjectName("agentVoiceModelScopeHint")
        self.model_scope_hint.setAccessibleName(
            self.tr("Область действия модели по умолчанию для агента")
        )
        self.model_scope_hint.setWordWrap(True)
        layout.addWidget(self.model_scope_hint)
        self.examples = QLabel(self)
        self.examples.setWordWrap(True)
        layout.addWidget(self.examples)
        layout.addStretch()
        self.enabled_checkbox.toggled.connect(self._on_settings_changed)
        self.retranslate_ui()
        self.load_config()

    def showEvent(self, event):
        self.load_config()
        super().showEvent(event)

    def load_config(self, _payload=None):
        settings = AIAgentSettingsAccess(self.settings_manager).load()
        with QSignalBlocker(self.enabled_checkbox):
            self.enabled_checkbox.setChecked(settings.enabled)
        role = resolve_agent_role({"competence": "canvas"}, settings=settings)
        self.model_selector.set_role(llm_feature_for_role(role.key, "canvas"))
        self.model_selector.refresh()

    def _on_settings_changed(self, *_args):
        self.settings_changed.emit(self.get_settings())

    def get_settings(self):
        return {"ai_agent": {"enabled": self.enabled_checkbox.isChecked()}}

    def retranslate_ui(self):
        self.description.setText(self.tr(
            "На плашке у курсора нажмите галочку, чтобы отправить сообщение агенту. "
            "Чтобы сначала проверить и исправить текст, нажмите «Стоп», затем галочку или Ctrl+Enter. "
            "При потоковом распознавании текст появляется во время записи. "
            "Распознаватель речи выбирается на соседней вкладке."))
        self.enabled_checkbox.setText(self.tr("Включить агента Screph для текста и голоса"))
        self.enabled_checkbox.setToolTip(self.tr(
            "Общий переключатель с разделом «Агенты». Доступ подключённых агентов настраивается отдельно."
        ))
        self.model_label.setText(
            self.tr("Модель по умолчанию для агента:")
        )
        self.model_scope_hint.setText(self.tr(
            "Эта модель используется в среде Screph и для начального выбора API- или "
            "локальной модели в новых диалогах OpenHands. Codex и уже открытые диалоги OpenHands используют "
            "модель этого диалога."
        ))
        self.model_scope_hint.setAccessibleName(
            self.tr("Область действия модели по умолчанию для агента")
        )
        self.examples.setText(self.tr(
            "Примеры: «Найди рамки с диагональю меньше 10 пикселей и удали их», "
            "«Скрой рамки шире 200 пикселей», «Добавь префикс Кнопка к именам выбранных рамок». "
            "В режиме «Спрашивать» агент покажет изменения для подтверждения. "
            "Поиск использует пиксели исходного изображения."))
        self.model_selector.refresh()
