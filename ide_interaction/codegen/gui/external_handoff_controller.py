from __future__ import annotations

import json
import logging
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QWidget

from ide_interaction.agent_handoff_v2.adapters import (
    load_and_validate_delivery_bundle,
)
from ide_interaction.agent_handoff_v2.contracts import AgentTask
from ide_interaction.agent_handoff_v2.control_store import ControlStore

from ..external_handoff_paths import (
    ExternalHandoffPathError,
    normalize_trusted_roots,
    resolve_file_within_roots,
    resolve_workspace_within_roots,
)
from ..session_runtime import (
    CODEGEN_TRUSTED_WORKSPACE_ENV_NAME,
    resolve_codegen_context_path,
)


logger = logging.getLogger(__name__)

_CONTEXT_FIELDS = {
    "$schema",
    "json_role",
    "schema_version",
    "project_json",
    "output_dir",
    "guide_paths",
    "attachment_paths",
    "project_handoff",
    "include_project_json",
    "include_guides",
    "auto_generate",
    "message",
    "mode",
    "context_path",
}
_HANDOFF_FIELDS = {
    "schema",
    "schema_version",
    "task",
    "transport",
    "transport_path",
}


@dataclass(frozen=True)
class ExternalHandoffState:
    schema: str = ""
    payload: dict = field(default_factory=dict)
    attachment_paths: tuple[Path, ...] = ()
    auto_pending: bool = False


class CodegenExternalHandoffController:
    """Validates and consumes the strict Agent Handoff v2 mailbox."""

    def __init__(
        self,
        *,
        parent: QWidget,
        get_project_json: Callable[[], Path | None],
        get_output_dir: Callable[[], Path | None],
        set_project: Callable[[Path, Path], None],
        set_guide_paths: Callable[[tuple[Path, ...]], None],
        set_include_options: Callable[[bool, bool], None],
        set_message: Callable[[str], None],
        dispatch: Callable[[], None],
        on_state_changed: Callable[[ExternalHandoffState], None] | None = None,
    ) -> None:
        self.parent = parent
        self.get_project_json = get_project_json
        self.get_output_dir = get_output_dir
        self.set_project = set_project
        self.set_guide_paths = set_guide_paths
        self.set_include_options = set_include_options
        self.set_message = set_message
        self.dispatch = dispatch
        self.on_state_changed = on_state_changed
        self.state = ExternalHandoffState()
        self._last_marker = ""
        self._timer: QTimer | None = None

    def clear(self) -> None:
        self.state = ExternalHandoffState()
        if self.on_state_changed is not None:
            self.on_state_changed(self.state)

    def start_polling(self) -> None:
        if self._timer is not None:
            return
        timer = QTimer(self.parent)
        timer.setInterval(500)
        timer.timeout.connect(self.poll)
        timer.start()
        self._timer = timer

    def poll(self) -> None:
        try:
            self.apply()
        except Exception:
            logger.exception("Failed to poll external context")

    @staticmethod
    def build_marker(context_path: Path) -> str:
        try:
            stat = context_path.stat()
        except Exception:
            return ""
        return f"{context_path}:{stat.st_mtime_ns}:{stat.st_size}"

    def trusted_roots(self) -> tuple[Path, ...]:
        """Read trust roots from host state, never from mailbox contents."""

        candidates: list[Path] = []
        raw_workspace = str(
            os.environ.get(CODEGEN_TRUSTED_WORKSPACE_ENV_NAME, "") or ""
        ).strip()
        if raw_workspace:
            candidates.append(Path(raw_workspace))
        output_dir = self.get_output_dir()
        if output_dir is not None:
            candidates.append(Path(output_dir))
        project_json = self.get_project_json()
        if project_json is not None:
            candidates.append(Path(project_json).parent)
        return normalize_trusted_roots(candidates)

    def apply(self) -> bool:
        try:
            context_path = resolve_codegen_context_path()
            if not context_path.exists():
                return False
            marker = self.build_marker(context_path)
            if marker and marker == self._last_marker:
                return False
            if marker:
                self._last_marker = marker
                self.clear()

            payload = json.loads(context_path.read_text(encoding="utf-8"))
            self._validate_mailbox_identity(payload)
            handoff = payload["project_handoff"]
            workspace = resolve_workspace_within_roots(
                payload["output_dir"],
                trusted_roots=self.trusted_roots(),
            )
            task = AgentTask.from_dict(handoff.get("task"))
            transport_path = resolve_file_within_roots(
                handoff["transport_path"],
                trusted_roots=(workspace,),
            )
            transport, validated_task, startup_paths = (
                load_and_validate_delivery_bundle(
                    transport_path=transport_path,
                    workspace=workspace,
                    expected_task=task,
                    expected_transport=handoff.get("transport"),
                )
            )
            if validated_task != task:
                return False
            if (
                ControlStore().task_for_delivery(
                    str(transport.get("delivery_id") or "")
                )
                != validated_task
            ):
                logger.warning("Rejecting handoff task not anchored in control store")
                return False

            # These exact paths have already passed the owner manifest and
            # current source checks. Compare every mailbox path back to them.
            attachment_roots = (workspace, *(path.parent for path in startup_paths))
            declared_attachments = tuple(
                resolve_file_within_roots(item, trusted_roots=attachment_roots)
                for item in payload.get("attachment_paths")
            )
            if declared_attachments != startup_paths:
                logger.warning("Rejecting mismatched startup attachments")
                return False
            bundle_root = transport_path.parent
            from ide_interaction.agent_handoff_v2.project_files import resolve_transport_project_ref
            canonical_path = resolve_transport_project_ref(transport_path, transport,
                transport["documents"]["canonical_ref"])
            declared_project = resolve_file_within_roots(
                payload["project_json"],
                trusted_roots=(workspace, canonical_path.parent),
            )
            if declared_project != canonical_path:
                logger.warning("Rejecting mismatched canonical project snapshot")
                return False
            guide_paths = tuple(
                resolve_file_within_roots(item, trusted_roots=attachment_roots)
                for item in payload.get("guide_paths")
            )
            if any(path not in startup_paths for path in guide_paths):
                logger.warning("Rejecting guide outside startup attachments")
                return False

            previous_project = self.get_project_json()
            previous_output = self.get_output_dir()
            try:
                self.set_project(canonical_path, workspace)
            except Exception:
                if previous_project is not None and previous_output is not None:
                    self.set_project(previous_project, previous_output)
                raise
            self.set_guide_paths(guide_paths)
            self.set_include_options(
                bool(payload.get("include_project_json")),
                bool(payload.get("include_guides")),
            )
            message = str(payload.get("message") or "").strip()
            if message:
                self.set_message(message)

            self.state = ExternalHandoffState(
                schema="screph.agent_handoff.v2",
                payload=dict(handoff),
                attachment_paths=tuple(startup_paths),
                auto_pending=bool(payload.get("auto_generate")),
            )
            if self.on_state_changed is not None:
                self.on_state_changed(self.state)
            try:
                context_path.unlink()
            except Exception:
                pass
            if self.state.auto_pending:
                QTimer.singleShot(0, self.dispatch)
            return True
        except (ExternalHandoffPathError, OSError, TypeError, ValueError):
            self.clear()
            logger.warning("Rejected invalid external Agent Handoff v2 mailbox")
            return False
        except Exception:
            self.clear()
            logger.exception("Failed to apply external context")
            return False

    @staticmethod
    def _validate_mailbox_identity(payload: object) -> None:
        if not isinstance(payload, dict) or set(payload) != _CONTEXT_FIELDS:
            raise ValueError("non-v2 or non-exact codegen mailbox")
        if (
            payload.get("$schema") != "screph.codegen_context.v2"
            or payload.get("json_role") != "codegen_agent_task"
            or payload.get("schema_version") != "2.0.0"
            or payload.get("mode") != "codegen"
        ):
            raise ValueError("unsupported codegen mailbox identity")
        if type(payload.get("auto_generate")) is not bool:
            raise ValueError("auto_generate must be a host-selected boolean")
        handoff = payload.get("project_handoff")
        if not isinstance(handoff, dict) or set(handoff) != _HANDOFF_FIELDS:
            raise ValueError("incomplete Agent Handoff v2 mailbox")
        if (
            handoff.get("schema") != "screph.agent_handoff.v2"
            or handoff.get("schema_version") != "2.0.0"
        ):
            raise ValueError("unsupported Agent Handoff contract")


__all__ = ["CodegenExternalHandoffController", "ExternalHandoffState"]
