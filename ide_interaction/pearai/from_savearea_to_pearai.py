"""Typed selection handoff boundary for PearAI."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

from .pearai_launcher import PearAIInteraction


class SaveAreaToPearAI:
    def __init__(self, settings_manager: Any = None):
        self._interaction = PearAIInteraction(settings_manager=settings_manager)
        self.last_request_path: Path | None = None
        self.last_error_code = ""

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
        self.last_request_path = self._interaction.send_selection_request_v2(
            workspace=workspace,
            project_json_path=canonical_project_path,
            task_context=task_context,
            delivery_resources=tuple(delivery_resources),
            project_file_policy=project_file_policy,
        )
        if self.last_request_path is None:
            self.last_error_code = "adapter_unavailable"
            return False
        return True


__all__ = ["SaveAreaToPearAI"]
