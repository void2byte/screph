"""Explicit experimental account voice selection; shared LLM login card."""
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, QSpinBox, QFormLayout, QSizePolicy, QScrollArea
from PySide6.QtCore import Qt, Signal

from ui_common.information_popover import InformationButton


class ChatGPTVoiceSettingsTab(QWidget):
    connection_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('chatgptVoiceSettings')
        self._card = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea(self)
        self.scroll.setObjectName('chatgptVoiceSettingsScroll')
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        content = QWidget()
        self._layout = QVBoxLayout(content)
        self._layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.scroll.setWidget(content)
        outer.addWidget(self.scroll)
        self.dictation_label = QLabel(self)
        self.dictation_label.setTextFormat(Qt.TextFormat.PlainText)
        # One line: wrapped next to the trailing stretch of its row, the
        # label took the narrow width Qt guesses for wrapped text and broke
        # this short caption into two lines with the button beside them.
        self.dictation_info = InformationButton(self)
        self.dictation_info.setObjectName("chatgptVoiceDictationInfo")
        dictation_row = QHBoxLayout()
        dictation_row.addWidget(self.dictation_label)
        dictation_row.addWidget(self.dictation_info)
        dictation_row.addStretch()
        self._layout.addLayout(dictation_row)
        self.model_info = QLabel(self)
        self.model_info.setObjectName("chatgptVoiceModelInfo")
        self.model_info.setAccessibleName(self.tr("Модель распознавания ChatGPT"))
        self.model_info.setTextFormat(Qt.TextFormat.PlainText)
        self.model_info_button = InformationButton(self)
        self.model_info_button.setObjectName("chatgptVoiceModelHelp")
        model_row = QHBoxLayout()
        model_row.addWidget(self.model_info)
        model_row.addWidget(self.model_info_button)
        model_row.addStretch()
        self._layout.addLayout(model_row)
        self.duration_label = QLabel(self)
        self.duration = QSpinBox(self)
        self.duration.setObjectName('chatgptVoiceMaxDuration')
        self.duration.setRange(1, 3600)
        self.duration.setValue(300)
        self.duration.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.addRow(self.duration_label, self.duration)
        self.duration_label.setBuddy(self.duration)
        self._layout.addLayout(form)
        self.retranslate_ui()

    def retranslate_ui(self):
        self.dictation_label.setText(self.tr('Диктовка ChatGPT / Codex · экспериментально'))
        self.dictation_info.set_content(self.tr('О диктовке ChatGPT / Codex'), self.tr(
            'Экспериментальная потоковая диктовка через ChatGPT / Codex. '
            'Аудио отправляется OpenAI через аккаунт, указанный ниже; API-ключ не нужен. '
            'Доступность и лимиты зависят от аккаунта. Ответы модели не включаются в аннотацию. '
            'После диктовки проверьте последние слова: протокол не подтверждает полноту финального текста.'
        ))
        self.model_info.setText(self.tr('Модель распознавания: ChatGPT / Codex'))
        self.model_info_button.set_content(self.tr('Модель распознавания ChatGPT'), self.tr(
            "Модель распознавания: управляется ChatGPT / Codex. Выбор текстовой "
            "модели LLM не меняет распознавание; ручной выбор модели распознавания "
            "доступен в настройках OpenAI API."
        ))
        self.model_info.setAccessibleName(self.tr("Модель распознавания ChatGPT"))
        self.duration_label.setText(self.tr('Максимальная длительность, с:'))
        if self._card is not None:
            self._card.retranslate_ui()

    def load_specific_settings(self, settings_manager):
        from llm.ui.chatgpt_connection import ChatGPTConnectionCard
        from voice_control.screph_integration.settings_adapter import ensure_screph_voice_settings_adapter

        backend = ensure_screph_voice_settings_adapter(settings_manager).backend
        self.duration.setValue(int(settings_manager.get_setting('voice_recognition.chatgpt.max_duration', 300)))
        if self._card is None:
            self._card = ChatGPTConnectionCard(backend, self)
            self._card.connection_changed.connect(self.connection_changed.emit)
            # The account card's LLM-specific API parameter explanation does
            # not describe voice input; this page already explains its limits.
            self._card.info_button.hide()
            self._layout.addWidget(self._card)

    def save_specific_settings(self, settings_manager):
        if not settings_manager.set_setting('voice_recognition.chatgpt.max_duration', self.duration.value()):
            raise RuntimeError('ChatGPT voice duration could not be saved')

    def is_valid(self, **kwargs):
        return True

    def get_settings(self):
        return {'mode': 'streaming', 'max_duration': self.duration.value()}
