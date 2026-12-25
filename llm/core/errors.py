from __future__ import annotations


class LLMError(RuntimeError):
    def __init__(self, message: str, *, code: str = "provider_error") -> None:
        super().__init__(message)
        self.code = code


class LLMNotConfiguredError(LLMError):
    def __init__(self, message: str = "LLM profile is not configured") -> None:
        super().__init__(message, code="not_configured")


class LLMAuthError(LLMError):
    def __init__(self, message: str = "LLM authentication failed") -> None:
        super().__init__(message, code="auth_failed")


class LLMRateLimitError(LLMError):
    def __init__(self, message: str = "LLM rate limit exceeded") -> None:
        super().__init__(message, code="rate_limited")


class LLMBudgetExceededError(LLMError):
    def __init__(self, message: str = "LLM budget exceeded") -> None:
        super().__init__(message, code="budget_exceeded")


class LLMModelNotAllowedError(LLMError):
    def __init__(self, message: str = "LLM model is not allowed") -> None:
        super().__init__(message, code="model_not_allowed")


class LLMTimeoutError(LLMError):
    def __init__(self, message: str = "LLM request timed out") -> None:
        super().__init__(message, code="timeout")


class LLMCancelledError(LLMError):
    def __init__(self, message: str = "LLM request cancelled") -> None:
        super().__init__(message, code="cancelled")


# Compatibility name for existing CV code paths during this refactor. It is a
# generic LiteLLM runtime error now, not a provider-interface base class.
LLMProviderError = LLMError
