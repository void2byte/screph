"""Typed failures raised while resolving a requested voice runtime."""

from __future__ import annotations


class RecognizerCapabilityUnavailableError(RuntimeError):
    """The user requested a recognizer capability that is not installed."""

    code = "voice.recognizer_capability_unavailable"

    def __init__(
        self,
        *,
        recognizer: str,
        capability: str,
        detail: str = "",
    ) -> None:
        self.recognizer = str(recognizer or "unknown")
        self.capability = str(capability or "unknown")
        self.detail = str(detail or "")
        message = (
            f"{self.code}: recognizer={self.recognizer}; "
            f"capability={self.capability}"
        )
        if self.detail:
            message = f"{message}; detail={self.detail}"
        super().__init__(message)
