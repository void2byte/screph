"""Background workers used by the LLM settings GUI."""

from __future__ import annotations

import json
import logging

from PySide6.QtCore import QThread, Signal

from .key_checks import ProviderKeyCheckResult, run_provider_key_check


logger = logging.getLogger(__name__)


class OllamaChecker(QThread):
    """Checks whether the configured Ollama server is reachable."""

    finished = Signal(bool, str)

    def __init__(self, url: str, parent=None):
        super().__init__(parent)
        self.url = url

    def run(self):
        try:
            import requests

            base_url = self.url.replace("/v1", "")
            response = requests.get(f"{base_url}/api/tags", timeout=5.0)
            if response.status_code == 200:
                data = response.json()
                models = data.get("models", [])
                self.finished.emit(True, f"Ollama is reachable. Models: {len(models)}")
            else:
                self.finished.emit(False, f"Error: status {response.status_code}")
        except Exception as e:
            self.finished.emit(False, f"Ollama is unavailable: {e}")


class OllamaModelPuller(QThread):
    """Downloads an Ollama model and streams progress updates."""

    progress = Signal(int, str)
    finished_signal = Signal(bool, str)

    def __init__(self, model_name: str, ollama_url: str, parent=None):
        super().__init__(parent)
        self.model_name = model_name
        self.ollama_url = ollama_url

    def run(self):
        try:
            import requests

            base_url = self.ollama_url.replace("/v1", "")
            response = requests.post(
                f"{base_url}/api/pull",
                json={"name": self.model_name},
                stream=True,
                timeout=(5.0, 300.0),
            )

            for line in response.iter_lines():
                if not line:
                    continue
                try:
                    data = json.loads(line.decode("utf-8"))
                    status = data.get("status", "")

                    if "completed" in data and "total" in data:
                        completed = data["completed"]
                        total = data["total"]
                        if total > 0:
                            percent = int(completed / total * 100)
                            self.progress.emit(percent, status)
                    else:
                        self.progress.emit(0, status)

                    if status == "success":
                        self.finished_signal.emit(
                            True, f"Model {self.model_name} downloaded successfully"
                        )
                        return
                except json.JSONDecodeError:
                    continue

            self.finished_signal.emit(True, f"Model {self.model_name} downloaded")
        except Exception as e:
            logger.error("Ollama model download failed: %s", e)
            self.finished_signal.emit(False, f"Error: {e}")


class APIKeyValidator(QThread):
    """Validates provider API keys in the background."""

    finished = Signal(object)

    def __init__(
        self,
        provider: str,
        api_key: str,
        check_mode: str = "quick",
        parent=None,
    ):
        super().__init__(parent)
        self.provider = provider
        self.api_key = api_key
        self.check_mode = check_mode

    def run(self):
        try:
            result = run_provider_key_check(
                self.provider,
                self.api_key,
                mode=self.check_mode,
            )
            self.finished.emit(result)
        except Exception as e:
            self.finished.emit(
                ProviderKeyCheckResult(
                    ok=False,
                    level="error",
                    summary="API-key check failed.",
                    details=str(e),
                )
            )
