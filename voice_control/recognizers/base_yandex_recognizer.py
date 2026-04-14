"""
Базовый класс для распознавателей Yandex SpeechKit.
Содержит общую логику инициализации и валидации конфигурации.
"""

import logging
from typing import Dict, Any, Optional

from .base_recognizer import BaseRecognizer

logger = logging.getLogger(__name__)


class BaseYandexRecognizer(BaseRecognizer):
    def __init__(self, config: Dict[str, Any]):
        """
        Инициализация базового распознавателя Yandex.

        Args:
            config: Словарь с конфигурацией.
                    Обязательные ключи: 'api_key' или 'iam_token'.
                    Опциональные ключи: 'language_code', 'model', 'sample_rate_hertz', 'folder_id'.
        """
        super().__init__(config)
        self.config = config
        self.logger = logger

        # Учетные данные
        self.api_key: Optional[str] = self.config.get("api_key")
        self.iam_token: Optional[str] = self.config.get("iam_token")
        self.folder_id: Optional[str] = self.config.get("folder_id")

        # Параметры распознавания
        self.language_code: str = self.config.get("language_code", "ru-RU")
        # Поддержка коротких кодов (ru, en) и полных (ru-RU, en-US)
        self.language_short = self.language_code.split("-")[0]

        self.model: str = self.config.get("model", "general")
        self.sample_rate: int = int(
            self.config.get("sample_rate_hertz", 16000) or 16000
        )
        self.sample_rate_hertz: int = int(self.sample_rate)

        # Валидация
        if not self.api_key and not self.iam_token:
            self.logger.warning(
                "Yandex Recognizer: Не указан ни API-ключ, ни IAM-токен."
            )

        if self.api_key:
            masked_key = (
                "*" * (len(self.api_key) - 4) + self.api_key[-4:]
                if len(self.api_key) > 4
                else "****"
            )
            self.logger.info(
                f"Инициализация Yandex Recognizer с API-ключом: {masked_key}"
            )
        elif self.iam_token:
            self.logger.info("Инициализация Yandex Recognizer с IAM-токеном")
