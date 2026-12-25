"""Send selected element payloads into the configured Trae target window."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

from .trae_main import TraeInteraction


class SaveAreaToTrae:
    def __init__(self, settings_manager: Any = None):
        self._interaction = TraeInteraction(settings_manager=settings_manager)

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
        return (
            self._interaction.send_selection_request_v2(
                workspace=workspace,
                project_json_path=canonical_project_path,
                task_context=task_context,
                delivery_resources=tuple(delivery_resources),
            project_file_policy=project_file_policy,
            )
            is not None
        )
