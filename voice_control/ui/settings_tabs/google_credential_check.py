"""Bounded Google Speech credential check, isolated from the settings widget."""

from __future__ import annotations

import logging
import threading

from PySide6.QtCore import QObject, Signal, Slot


logger = logging.getLogger(__name__)
GOOGLE_CREDENTIAL_CHECK_TIMEOUT_SECONDS = 10.0


def _google_speech_modules():
    from google.cloud import speech
    from google.oauth2 import service_account

    return speech, service_account


def google_credential_error_kind(error: Exception) -> str:
    """Classify an SDK failure without marking RPC errors as success."""
    code = getattr(error, "code", None)
    try:
        status = str(code() if callable(code) else code or "").upper()
    except Exception:
        status = ""
    details = f"{status} {type(error).__name__} {error}".upper()
    if any(
        value in details
        for value in ("UNAUTHENTICATED", "PERMISSION_DENIED", "PERMISSION", "FORBIDDEN")
    ):
        return "access"
    if any(
        value in details
        for value in (
            "DEADLINE_EXCEEDED",
            "UNAVAILABLE",
            "SERVICE_UNAVAILABLE",
            "TIMEOUT",
            "TIMEDOUT",
            "CONNECTION",
            "DNS",
        )
    ):
        return "network"
    return "error"


class GoogleCredentialCheckWorker(QObject):
    """Run one Google SDK request off the GUI thread."""

    result = Signal(int, str, str)
    finished = Signal()

    def __init__(self, generation: int, credentials_path: str, language_code: str):
        super().__init__()
        self._generation = generation
        self._credentials_path = credentials_path
        self._language_code = language_code
        self._cancelled = threading.Event()

    def request_cancel(self) -> None:
        self._cancelled.set()

    @Slot()
    def run(self) -> None:
        try:
            if not self._cancelled.is_set():
                outcome, message = self._run_check()
                if not self._cancelled.is_set():
                    self.result.emit(self._generation, outcome, message)
        except Exception as error:
            if not self._cancelled.is_set():
                self.result.emit(self._generation, "error", type(error).__name__)
        finally:
            self.finished.emit()

    def _run_check(self) -> tuple[str, str]:
        speech, service_account = _google_speech_modules()
        credentials = service_account.Credentials.from_service_account_file(
            self._credentials_path
        )
        client = speech.SpeechClient(credentials=credentials)
        try:
            config = speech.RecognitionConfig(
                encoding=speech.RecognitionConfig.AudioEncoding.LINEAR16,
                sample_rate_hertz=16000,
                language_code=self._language_code,
            )
            audio = speech.RecognitionAudio(content=b"\x00" * 3200)
            client.recognize(
                config=config,
                audio=audio,
                timeout=GOOGLE_CREDENTIAL_CHECK_TIMEOUT_SECONDS,
            )
            return "success", ""
        except Exception as error:
            return google_credential_error_kind(error), type(error).__name__
        finally:
            close = getattr(client, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:
                    logger.debug("Could not close Google Speech client")
