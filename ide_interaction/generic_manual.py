"""Production v2 export for IDEs without a Screph-specific bridge."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Iterable, Optional

from ide_interaction.code_interaction import CodeInteractionBase


_MAX_MANUAL_REQUEST_BYTES = 128 * 1024


def _json_bytes(value: dict[str, Any]) -> bytes:
    return (
        json.dumps(
            value,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n"
    ).encode("utf-8")


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, raw_temporary = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=str(path.parent),
    )
    temporary = Path(raw_temporary)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _load_bounded_json(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise ValueError("generic manual request is not a regular file")
    size = path.stat().st_size
    if size < 0 or size > _MAX_MANUAL_REQUEST_BYTES:
        raise ValueError("generic manual request exceeds the byte limit")
    with path.open("rb") as stream:
        raw = stream.read(_MAX_MANUAL_REQUEST_BYTES + 1)
    if len(raw) != size or len(raw) > _MAX_MANUAL_REQUEST_BYTES:
        raise ValueError("generic manual request changed while reading")
    payload = json.loads(raw.decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("generic manual request must be an object")
    return payload


class GenericManualInteraction(CodeInteractionBase):
    mode = "generic_manual"
    display_name = "Generic manual bundle"

    def __init__(self, settings_manager: Optional[Any] = None):
        super().__init__(settings_manager=settings_manager)
        self.last_request_path: Path | None = None
        self.last_error_code = ""

    def open(self, workspace: Optional[Path] = None) -> bool:
        return workspace is not None and Path(workspace).is_dir()

    def _materialize(
        self,
        *,
        workspace: Path,
        project_json_path: Path,
        guide_path: Path | None,
        objective: str,
        task_context: dict[str, Any] | None = None,
        delivery_resources: Iterable[Any] = (),
        project_file_policy: dict | None = None,
    ) -> Path:
        from ide_interaction.agent_handoff_v2 import prepare_agent_handoff
        from ide_interaction.agent_handoff_v2.receipts import (
            export_delivery_receipt,
        )

        target_workspace = Path(workspace).resolve(strict=True)
        preparation = prepare_agent_handoff(
            workspace=target_workspace,
            canonical_project_path=Path(project_json_path),
            guide_paths=(None if guide_path is None else (guide_path,)),
            adapter_profile_id="generic_manual_bundle",
            objective=objective,
            settings_manager=self.settings_manager,
            task_context=task_context,
            delivery_resources=tuple(delivery_resources),
            project_file_policy=project_file_policy,
        )
        delivery_id = preparation.intent.delivery.delivery_id
        request_path = (
            target_workspace
            / "screph_agent_handoff"
            / "v2"
            / "manual_requests"
            / f"{delivery_id}.json"
        )
        request_payload = {
            "$schema": "https://screph.local/schemas/generic-manual-request-2.0.0",
            "json_role": "agent_manual_request",
            "schema_version": "2.0.0",
            "delivery_id": delivery_id,
            "task_id": preparation.intent.task.task_id,
            "adapter_profile_id": preparation.profile.profile_id,
            "transport_path": str(preparation.bundle.transport_path),
            "startup_attachments": [
                str(path) for path in preparation.bundle.attachment_paths
            ],
            "composer_message": preparation.composer_message,
            "user_action": (
                "Open the target IDE, attach startup_attachments, paste "
                "composer_message, review it, and submit manually. Screph "
                "does not claim that the IDE or agent received this request."
            ),
        }
        request_bytes = _json_bytes(request_payload)
        if len(request_bytes) > _MAX_MANUAL_REQUEST_BYTES:
            raise ValueError("generic manual request exceeds the byte limit")
        store = preparation.control_store
        if request_path.exists():
            if _load_bounded_json(request_path) != request_payload:
                raise ValueError(
                    "existing generic manual request has inconsistent content"
                )
            store.reconcile_materialized_transport(
                delivery_id=delivery_id,
                transport_request_id=delivery_id,
                producer="screph-desktop/generic-manual-adapter",
                summary={"request_path": str(request_path)},
            )
            self.last_request_path = request_path
            return request_path
        snapshot = store.delivery_snapshot(delivery_id)
        if snapshot["delivery"]["state"] == "materialized":
            raise ValueError("committed generic manual request is unavailable")
        claimed = store.claim_delivery(
            delivery_id,
            lease_owner=f"generic_manual:{delivery_id}",
        )
        try:
            _write_atomic(request_path, request_bytes)
        except Exception as exc:
            store.fail_attempt(
                claimed,
                error_code="adapter_request_invalid",
                error_message=str(exc),
                retryable=False,
            )
            raise
        store.reconcile_materialized_transport(
            delivery_id=delivery_id,
            transport_request_id=delivery_id,
            producer="screph-desktop/generic-manual-adapter",
            summary={"request_path": str(request_path)},
        )
        export_delivery_receipt(store, delivery_id)
        self.last_request_path = request_path
        return request_path

    def send_context(
        self,
        workspace: Optional[Path],
        project_json_path: Optional[Path],
        guide_path: Optional[Path],
        *, project_file_policy: dict | None = None,
    ) -> Optional[Path]:
        if workspace is None or project_json_path is None:
            return None
        return self._materialize(
            project_file_policy=project_file_policy,
            workspace=Path(workspace),
            project_json_path=Path(project_json_path),
            guide_path=guide_path,
            objective=(
                "Inspect the supplied Screph project and use it as "
                "context for the next task."
            ),
        )

    def send_generation_request(
        self,
        workspace: Optional[Path],
        project_json_path: Optional[Path],
        guide_path: Optional[Path],
        *,
        delivery_resources: Iterable[Any] = (),
        objective: str | None = None,
        auto_generate: bool = True,
        project_file_policy: dict | None = None,
    ) -> Optional[Path]:
        if workspace is None or project_json_path is None:
            return None
        return self._materialize(
            workspace=Path(workspace),
            project_json_path=Path(project_json_path),
            guide_path=guide_path,
            objective=(str(objective or "").strip() or (
                "Implement or update the project from this Screph "
                "snapshot. Report changed files and checks actually run."
            )),
            delivery_resources=tuple(delivery_resources),
            project_file_policy=project_file_policy,
        )

    def send_selection_request_v2(
        self,
        *,
        workspace: Path,
        project_json_path: Path,
        task_context: dict[str, Any],
        delivery_resources: Iterable[Any] = (),
        project_file_policy: dict | None = None,
    ) -> Path:
        return self._materialize(
            workspace=workspace,
            project_json_path=project_json_path,
            guide_path=None,
            objective=(
                "Use task_context as a staged canvas selection and update the "
                "implementation without treating it as canonical project data."
            ),
            task_context=task_context,
            delivery_resources=delivery_resources,
            project_file_policy=project_file_policy,
        )


class SaveAreaToGenericManual:
    def __init__(self, settings_manager: Any = None):
        self._interaction = GenericManualInteraction(
            settings_manager=settings_manager
        )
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
        try:
            self.last_request_path = (
                self._interaction.send_selection_request_v2(
                    workspace=workspace,
                    project_json_path=canonical_project_path,
                    task_context=task_context,
                    delivery_resources=tuple(delivery_resources),
                    project_file_policy=project_file_policy,
                )
            )
            return True
        except Exception as exc:
            self.last_error_code = str(
                getattr(exc, "code", "") or "adapter_request_invalid"
            )
            return False


__all__ = ["GenericManualInteraction", "SaveAreaToGenericManual"]
