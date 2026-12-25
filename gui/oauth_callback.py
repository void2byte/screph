"""Terminal coordination for a command-line OAuth callback process."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer


class OAuthCallbackStatus(str, Enum):
    SUCCEEDED = "succeeded"
    REJECTED = "rejected"
    UNAVAILABLE = "unavailable"
    FAILED = "failed"
    TIMED_OUT = "timed_out"


@dataclass(frozen=True)
class OAuthCallbackResult:
    status: OAuthCallbackStatus
    message: str = ""

    @property
    def succeeded(self) -> bool:
        return self.status is OAuthCallbackStatus.SUCCEEDED

    @property
    def exit_code(self) -> int:
        return 0 if self.succeeded else 1


class OAuthCallbackCoordinator:
    def __init__(self, *, timeout_ms: int = 30_000):
        self._timeout_ms = max(1, int(timeout_ms))

    def run(self, auth_manager, callback_uri: str) -> OAuthCallbackResult:
        starter = getattr(
            auth_manager,
            "handle_secure_oauth_callback_async",
            None,
        )
        terminal_signal = getattr(auth_manager, "oauth_callback_terminal", None)
        if not callable(starter) or terminal_signal is None:
            return OAuthCallbackResult(
                OAuthCallbackStatus.UNAVAILABLE,
                "OAuth callback capability is unavailable",
            )

        loop = QEventLoop()
        timer = QTimer()
        timer.setSingleShot(True)
        terminal_result: OAuthCallbackResult | None = None

        def complete(result: OAuthCallbackResult) -> None:
            nonlocal terminal_result
            if terminal_result is not None:
                return
            terminal_result = result
            loop.quit()

        def on_terminal(succeeded: bool, message: object) -> None:
            status = (
                OAuthCallbackStatus.SUCCEEDED
                if succeeded
                else OAuthCallbackStatus.FAILED
            )
            complete(
                OAuthCallbackResult(
                    status,
                    str(message or ""),
                )
            )

        def on_timeout() -> None:
            complete(
                OAuthCallbackResult(
                    OAuthCallbackStatus.TIMED_OUT,
                    "OAuth callback timed out",
                )
            )

        terminal_signal.connect(on_terminal)
        timer.timeout.connect(on_timeout)
        try:
            try:
                accepted = bool(
                    starter(
                        callback_uri,
                        refresh_profile_after_success=False,
                    )
                )
            except Exception:
                return OAuthCallbackResult(
                    OAuthCallbackStatus.FAILED,
                    "OAuth callback could not start",
                )
            if not accepted and terminal_result is None:
                return OAuthCallbackResult(
                    OAuthCallbackStatus.REJECTED,
                    "OAuth callback was rejected before token exchange",
                )
            if terminal_result is None:
                timer.start(self._timeout_ms)
                loop.exec()
            worker = getattr(auth_manager, "_oauth_callback_worker", None)
            if worker is not None and worker.isRunning():
                worker.wait(1_000)
            QCoreApplication.processEvents()
            return terminal_result or OAuthCallbackResult(
                OAuthCallbackStatus.FAILED,
                "OAuth callback ended without a terminal result",
            )
        finally:
            timer.stop()
            try:
                terminal_signal.disconnect(on_terminal)
            except (RuntimeError, TypeError):
                pass
