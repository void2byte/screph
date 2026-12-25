"""
Base class for Yandex SpeechKit recognizers.
Contains the common logic of initialization and configuration validation.
"""

import logging
from typing import Dict, Any, Optional

from .base_recognizer import BaseRecognizer

logger = logging.getLogger(__name__)


class BaseYandexRecognizer(BaseRecognizer):
    def __init__(self, config: Dict[str, Any]):
        """
        Initialization of the base Yandex recognizer.

        Args:
            config: Configuration dictionary.
                    Required keys: 'api_key' or 'iam_token'.
                    Optional keys: 'language_code', 'model', 'sample_rate_hertz', 'folder_id'.
        """
        # BaseStreamingRecognizer is also in the Yandex streaming MRO and expects
        # self.config to exist while BaseYandexRecognizer delegates to super().
        self.config = config
        super().__init__(config)
        self.logger = logger

        # Credentials
        self.api_key: Optional[str] = self.config.get("api_key")
        self.iam_token: Optional[str] = self.config.get("iam_token")
        self.folder_id: Optional[str] = self.config.get("folder_id")

        # Recognition parameters
        self.language_code: str = self.config.get("language_code", "ru-RU")
        # Support for short codes (ru, en) and full ones (ru-RU, en-US)
        self.language_short = self.language_code.split("-")[0]

        self.model: str = self.config.get("model", "general")
        self.sample_rate: int = int(
            self.config.get("sample_rate_hertz", 16000) or 16000
        )
        self.sample_rate_hertz: int = int(self.sample_rate)

        # Validation
        if not self.api_key and not self.iam_token:
            self.logger.warning(
                "Yandex Recognizer: Neither an API key nor an IAM token is specified."
            )

        if self.api_key:
            masked_key = (
                "*" * (len(self.api_key) - 4) + self.api_key[-4:]
                if len(self.api_key) > 4
                else "****"
            )
            self.logger.info(
                f"Initializing Yandex Recognizer with an API key: {masked_key}"
            )
        elif self.iam_token:
            self.logger.info("Initializing Yandex Recognizer with an IAM token")
