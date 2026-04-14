from .base_recognizer import BaseRecognizer
from typing import Dict, Any, Optional
import os

try:
    from google.cloud import speech
except Exception:
    speech = None


class BaseGoogleRecognizer(BaseRecognizer):
    def __init__(self, config: Dict[str, Any]):
        super().__init__(config)
        self.config = config
        self.language: str = self.config.get("language", "ru-RU")
        self.model: str = self.config.get("model", "default")
        self.sample_rate: int = int(self.config.get("sample_rate", 16000) or 16000)
        self.credentials_path: Optional[str] = self.config.get(
            "google_credentials_path"
        )
        if speech is None:
            raise RuntimeError("Google Cloud Speech library not installed")
        if not self.credentials_path:
            raise RuntimeError("Google credentials path not provided")
        os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = self.credentials_path
        self.client = speech.SpeechClient()
