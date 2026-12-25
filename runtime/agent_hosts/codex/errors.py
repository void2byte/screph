"""Codex boundary errors contain safe descriptions, never remote payloads."""


class CodexError(RuntimeError):
    def __init__(self, message: str, *, code: str = "codex_error", dispatched: bool = True) -> None:
        super().__init__(message)
        self.code = code
        self.dispatched = dispatched


class CodexCancelledError(CodexError):
    def __init__(self, message: str = "Codex operation cancelled") -> None:
        super().__init__(message, code="cancelled")


class CodexTimeoutError(CodexError):
    def __init__(self, message: str = "Codex operation timed out") -> None:
        super().__init__(message, code="timeout")
