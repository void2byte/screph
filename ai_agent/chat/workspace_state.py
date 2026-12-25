"""Persistent local state for the agent workspace."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from utils.app_paths import get_runtime_file
from screph_process.messages import translate

logger = logging.getLogger(__name__)

WORKSPACE_TAB_IDS = (
    "chat",
    "hints",
    "actions",
    "sessions",
    "timeline",
    "context",
    "artifacts",
    "settings",
)


class AgentWorkspaceStateError(RuntimeError):
    """Raised when persisted workspace state cannot be read or validated."""


@dataclass(frozen=True)
class AgentWorkspaceState:
    selected_session_id: str = ""
    active_tab: str = "chat"
    connected_session_id: str = ""  # the dialogue of a connected agent which was on the screen instead of it

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "selected_session_id": self.selected_session_id,
            "active_tab": self.active_tab,
            "connected_session_id": self.connected_session_id,
        }


def default_workspace_state_path() -> Path:
    return get_runtime_file("runtime", "ai_assistant", "workspace_state.json")


class AgentWorkspaceStateStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else default_workspace_state_path()

    def load(self) -> AgentWorkspaceState:
        if not self.path.exists():
            return AgentWorkspaceState()
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.exception("agent.workspace_state.read_failed path=%s", self.path)
            raise AgentWorkspaceStateError(
                translate(
                    "AgentMessages",
                    "Не удалось прочитать workspace state: {exc}",
                ).format(exc=exc)
            ) from exc
        if not isinstance(payload, Mapping):
            raise self._invalid("root must be an object")
        schema_version = payload.get("schema_version")
        if schema_version != 1:
            raise self._invalid(f"unsupported schema_version={schema_version!r}")
        active_tab = str(payload.get("active_tab") or "").strip()
        if active_tab not in WORKSPACE_TAB_IDS:
            raise self._invalid(f"unknown active_tab={active_tab!r}")
        return AgentWorkspaceState(
            selected_session_id=str(payload.get("selected_session_id") or "").strip(),
            active_tab=active_tab,
            connected_session_id=str(payload.get("connected_session_id") or "").strip(),
        )

    def save(self, state: AgentWorkspaceState) -> Path:
        if state.active_tab not in WORKSPACE_TAB_IDS:
            raise self._invalid(f"unknown active_tab={state.active_tab!r}")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.path.with_suffix(self.path.suffix + ".tmp")
        try:
            tmp_path.write_text(
                json.dumps(state.as_dict(), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            tmp_path.replace(self.path)
        except Exception as exc:
            logger.exception("agent.workspace_state.write_failed path=%s", self.path)
            try:
                tmp_path.unlink(missing_ok=True)
            except Exception:
                logger.exception(
                    "agent.workspace_state.temp_cleanup_failed path=%s", tmp_path
                )
            raise AgentWorkspaceStateError(
                translate(
                    "AgentMessages",
                    "Не удалось сохранить workspace state: {exc}",
                ).format(exc=exc)
            ) from exc
        return self.path

    def _invalid(self, reason: str) -> AgentWorkspaceStateError:
        logger.error(
            "agent.workspace_state.invalid path=%s reason=%s", self.path, reason
        )
        return AgentWorkspaceStateError(translate(
            "AgentMessages",
            "Некорректный workspace state: {reason}",
        ).format(reason=reason))
