"""
Information tab for the speech recognition graphical interface.
"""

import logging
import html
from typing import Any, Optional

from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QPushButton,
    QLabel,
    QTextEdit,
    QGroupBox,
    QSizePolicy,
)
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices

logger = logging.getLogger(__name__)


_SENSITIVE_CONFIG_KEY_PARTS = (
    "api_key",
    "provider_api_key",
    "iam_token",
    "token",
    "secret",
    "password",
    "service_account_json",
    "voice_api_key_override",
)

_DOC_URLS = {
    "vosk": "https://alphacephei.com/vosk/",
}


def _mask_secret(value: Any) -> str:
    secret = str(value or "")
    if not secret:
        return ""
    if len(secret) <= 4:
        return "*" * max(4, len(secret))
    return "*" * (len(secret) - 4) + secret[-4:]


class InfoTab(QWidget):
    """Information tab for speech recognition."""

    def __init__(self, parent=None):
        """
        Initialization of the information tab.

        Args:
            parent: Parent widget
        """
        super().__init__(parent)

        self.recognizer = None
        # Component initialization
        self.init_ui()

    def retranslate_ui(self):
        self.info_group.setTitle(self.tr("О технологиях распознавания"))
        self.info_text.setHtml(self.tr("""
        <h2>Технологии распознавания речи</h2>
        <p>В текущем production-runtime доступно локальное офлайн-распознавание Vosk. Облачные поставщики распознавания не публикуются до полной квалификации их lifecycle и поставки.</p>

        <h3>Vosk</h3>
        <ul>
            <li><b>Описание:</b> Офлайн-библиотека для распознавания речи.</li>
            <li><b>Требования:</b> Предварительно загруженная модель для нужного языка.</li>
            <li><b>Особенности:</b> Работает без подключения к интернету, что обеспечивает приватность данных.</li>
        </ul>

        <h3>Рекомендации по качеству аудио</h3>
        <ul>
            <li>Используйте качественный микрофон.</li>
            <li>Минимизируйте фоновый шум.</li>
            <li>Говорите четко и не слишком быстро.</li>
            <li>Для лучшего результата используйте частоту дискретизации 16000 Гц.</li>
        </ul>
        """))
        self.docs_caption_label.setText(self.tr("Документация поставщика распознавания:"))
        self.docs_buttons["vosk"].setText(self.tr("Vosk"))
        self.docs_buttons["vosk"].setToolTip(self.tr("Открыть документацию Vosk"))
        self.recognizer_info_group.setTitle(self.tr("Текущий распознаватель"))
        self.update_recognizer_info(
            self.recognizer
        )  # Update the information with the new translation

    def init_ui(self):
        """Initialization of the user interface."""
        # Tab layout
        layout = QVBoxLayout(self)

        # Technology information group
        self.info_group = QGroupBox()
        info_layout = QVBoxLayout(self.info_group)

        # Information text
        self.info_text = QTextEdit()
        self.info_text.setReadOnly(True)

        info_layout.addWidget(self.info_text)

        docs_row = QHBoxLayout()
        self.docs_caption_label = QLabel()
        self.docs_caption_label.setTextFormat(Qt.TextFormat.PlainText)
        docs_row.addWidget(self.docs_caption_label)
        self.docs_buttons = {}
        for provider_id in ("vosk",):
            button = QPushButton()
            button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            button.clicked.connect(
                lambda _checked=False, item=provider_id: self._open_docs(item)
            )
            self.docs_buttons[provider_id] = button
            docs_row.addWidget(button)
        docs_row.addStretch()

        info_layout.addLayout(docs_row)

        layout.addWidget(self.info_group)

        # Current recognizer information group
        self.recognizer_info_group = QGroupBox()
        recognizer_info_layout = QVBoxLayout(self.recognizer_info_group)
        self.recognizer_info_text = QTextEdit()
        self.recognizer_info_text.setReadOnly(True)
        recognizer_info_layout.addWidget(self.recognizer_info_text)
        layout.addWidget(self.recognizer_info_group)

        self.retranslate_ui()
        # Initialize the text with an empty value when the tab is created
        self.update_recognizer_info(None)

    def update_recognizer_info(self, recognizer: Optional[Any]):
        """
        Updates the information about the current recognizer.

        Args:
            recognizer: Current recognizer object or None.
        """
        self.recognizer = recognizer  # Save the recognizer
        if not hasattr(
            self, "recognizer_info_text"
        ):  # Check that the UI is initialized
            logger.warning(
                "InfoTab: Attempt to update recognizer information before the UI is initialized."
            )
            return

        if recognizer:
            recognizer_name = recognizer.__class__.__name__
            config = getattr(recognizer, "config", {})
            if not isinstance(config, dict):
                config = {}
            type_label = self.tr("Тип")
            config_label = self.tr("Конфигурация")
            model_path_label = self.tr("Путь к модели (Vosk)")
            api_key_label = self.tr("API ключ (Yandex/Google)")
            json_key_label = self.tr("JSON ключ (Google)")
            specified_label = self.tr("Указан")

            config_details = "<br>".join(
                [
                    f"&nbsp;&nbsp;{html.escape(str(k))}: "
                    f"{self._format_config_value(str(k), v, specified_label)}"
                    for k, v in config.items()
                ]
            )
            info_str = (
                f"<b>{html.escape(type_label)}:</b> "
                f"{html.escape(recognizer_name)}<br>"
            )
            info_str += f"<b>{html.escape(config_label)}:</b><br>{config_details}"

            if hasattr(recognizer, "model_path") and getattr(
                recognizer, "model_path", None
            ):
                info_str += (
                    f"<br><b>{html.escape(model_path_label)}:</b> "
                    f"{html.escape(str(recognizer.model_path))}"
                )

            api_key = getattr(recognizer, "api_key", None)
            if api_key:
                info_str += (
                    f"<br><b>{html.escape(api_key_label)}:</b> "
                    f"{html.escape(_mask_secret(api_key))}"
                )
            elif hasattr(recognizer, "service_account_json") and getattr(
                recognizer, "service_account_json", None
            ):
                info_str += (
                    f"<br><b>{html.escape(json_key_label)}:</b> "
                    f"{html.escape(specified_label)}"
                )

            self.recognizer_info_text.setHtml(info_str.replace("\n", "<br>"))
            logger.info(
                f"InfoTab: Recognizer information updated: {recognizer_name}"
            )
        else:
            self.recognizer_info_text.setPlainText(
                self.tr("Распознаватель не выбран или не инициализирован.")
            )
            logger.info("InfoTab: Recognizer is not determined.")

    def _format_config_value(
        self,
        key: str,
        value: Any,
        specified_label: str,
    ) -> str:
        key_lower = str(key or "").lower()
        if any(part in key_lower for part in _SENSITIVE_CONFIG_KEY_PARTS):
            return html.escape(specified_label if value else "—")
        return html.escape(str(value))

    def _open_docs(self, provider_id: str) -> None:
        url = _DOC_URLS.get(str(provider_id or "").strip())
        if not url:
            return
        QDesktopServices.openUrl(QUrl(url))
