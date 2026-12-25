from __future__ import annotations

from typing import Any, Callable, Protocol

from .contracts import CodegenChatRequest


CodegenChatProgressCallback = Callable[[str], None]
CodegenChatTokenCallback = Callable[[str], None]
CodegenChatShouldStopCallback = Callable[[], bool]


class CodegenChatBackend(Protocol):
    backend_name: str

    def execute_chat(
        self,
        *,
        request: CodegenChatRequest,
        on_progress: CodegenChatProgressCallback | None = None,
        on_token: CodegenChatTokenCallback | None = None,
        should_stop: CodegenChatShouldStopCallback | None = None,
    ) -> dict[str, Any]:
        """Run a chat request and return a Codegen-compatible result payload."""
