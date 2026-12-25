"""Send selected element payloads into Codex VS Code via request artifacts."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

from .codex_vscode_launcher import CodexVSCodeInteraction


class SaveAreaToCodexVSCode:
    def __init__(self, settings_manager: Any = None):
        self._interaction = CodexVSCodeInteraction(settings_manager=settings_manager)
        self._last_request_path: Path | None = None

    @property
    def last_error_code(self) -> str:
        return str(self._interaction.last_request_error_code or "")

    @property
    def last_error_message(self) -> str:
        return str(self._interaction.last_request_error_message or "")

    @property
    def last_request_path(self) -> Path | None:
        return self._last_request_path

    def send_selection_v2(
        self,
        *,
        canonical_project_path: Path,
        workspace: Path,
        task_context: dict[str, Any],
        delivery_resources: Iterable[Any] = (),
        after_bridge_start: bool = False,
        project_file_policy: dict | None = None,
    ) -> bool:
        del after_bridge_start
        self._last_request_path = (
            self._interaction.send_selection_request_v2(
                workspace=workspace,
                project_json_path=canonical_project_path,
                task_context=task_context,
                delivery_resources=tuple(delivery_resources),
                project_file_policy=project_file_policy,
            )
        )
        return self._last_request_path is not None
