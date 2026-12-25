"""Translate the neutral Codex boundary into the LLM account error contract."""

from runtime.agent_hosts.codex.errors import CodexError
from .errors import LLMCancelledError, LLMError, LLMTimeoutError


def llm_error(error: CodexError) -> LLMError:
    if error.code == "cancelled":
        return LLMCancelledError(str(error))
    if error.code == "timeout":
        return LLMTimeoutError(str(error))
    return LLMError(str(error), code=error.code)


class CodexAccountClient:
    def __init__(self, client):
        self._client = client

    @property
    def running(self):
        return self._client.running

    @property
    def in_use(self):
        return self._client.in_use

    @property
    def pid(self):
        return self._client.pid

    def request(self, method, params=None, **kwargs):
        try:
            return self._client.request(method, params, **kwargs)
        except CodexError as exc:
            raise llm_error(exc) from exc

    def observe(self, callback):
        self._client.observe(callback)

    def events(self):
        return self._client.events()

    def close(self):
        try:
            return self._client.close()
        except CodexError as exc:
            raise llm_error(exc) from exc
