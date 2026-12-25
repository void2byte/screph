"""Immutable coding handoff to the external Codex Desktop UI."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from runtime.agent_hosts.codex import desktop
from project_core.locking import AdvisoryFileLock
from utils.file_publication import write_text_atomic

from .agent_handoff_v2 import prepare_agent_handoff
from .agent_handoff_v2.receipts import export_delivery_receipt
from .codex_context import build_codex_file_context


def check_desktop_admission(settings):
    desktop.check_desktop_route(settings)
    from llm.core.execution_policy import execution_policy_for_dispatch
    policy = execution_policy_for_dispatch()
    if policy is not None:
        policy.require_metered_execution("external Codex Desktop")


def send_desktop_task(*, settings, workspace, project_json_path, objective,
                      guide_path=None, task_context=None, delivery_resources=(),
                      checkpoint=lambda: None, coding_scope=None, project_file_policy: dict | None = None) -> Path:
    check_desktop_admission(settings)
    workspace = Path(workspace).resolve(strict=True)
    # Admission only: Desktop does not expose a task-lifetime lease to Screph.
    with AdvisoryFileLock(workspace / ".screph-codex-session.lock", timeout_seconds=0):
        checkpoint()
        preparation = prepare_agent_handoff(
            workspace=workspace, canonical_project_path=Path(project_json_path),
            guide_paths=None if guide_path is None else (Path(guide_path),),
            adapter_profile_id="codex_desktop", objective=objective,
            settings_manager=settings, task_context=task_context,
            delivery_resources=tuple(delivery_resources), coding_scope=coding_scope, project_file_policy=project_file_policy)
        store = preparation.control_store
        delivery_id = preparation.intent.delivery.delivery_id
        claimed = store.claim_delivery(delivery_id, lease_owner=f"codex_desktop:{delivery_id}")
        try:
            context = build_codex_file_context(preparation, workspace)
            # A delivery-scoped, immutable prompt with Handoff retention. Only
            # its relative path, not project bodies, enters the OS launch URI.
            prompt_root = workspace / "screph_agent_handoff" / "v2" / "desktop_prompts"
            if not prompt_root.resolve().is_relative_to(workspace):
                raise ValueError("Codex Desktop prompt directory escapes the workspace")
            prompt_root.mkdir(parents=True, exist_ok=True)
            prompt_path = prompt_root / f"{delivery_id}.md"
            max_bytes = len(context.prompt.encode("utf-8")) * 2
            if prompt_path.exists():
                if prompt_path.is_symlink() or not prompt_path.is_file():
                    raise ValueError("Existing Codex Desktop prompt does not match the delivery")
            else:
                write_text_atomic(prompt_path, context.prompt)
            with prompt_path.open("rb") as stream:
                prompt_bytes = stream.read(max_bytes + 1)
            if (len(prompt_bytes) > max_bytes
                    or prompt_bytes.decode("utf-8").replace("\r\n", "\n") != context.prompt):
                raise ValueError("Codex Desktop prompt changed before launch")
            prompt_ref = prompt_path.relative_to(workspace).as_posix()
            prompt = ("Read the Screph task in " + json.dumps(prompt_ref) +
                      ". Follow its instructions and referenced project files. "
                      "Implement the task in this workspace and report changes and checks.")
            store.add_evidence(claimed=claimed, kind="bundle_materialized", producer="screph/codex-desktop",
                strength="host", summary={"request_path": str(prompt_path),
                    "transport_path": str(preparation.bundle.transport_path),
                    "prompt_sha256": hashlib.sha256(prompt_bytes).hexdigest(),
                    **context.evidence()})
            checkpoint()
            if coding_scope is not None:
                coding_scope.revalidate()
            desktop.open_workspace(workspace, prompt=prompt)
            # Shell acceptance is neither composer verification nor a running turn.
            store.add_evidence(claimed=claimed, kind="transport_accepted", producer="screph/codex-desktop",
                strength="transport", summary={"interface": "desktop", "operation": "open_draft",
                    "turn_submitted": False, "composer_verified": False,
                    "account_owner": "codex_desktop", "result_observed": False})
            store.complete_attempt(claimed, delivery_state="adapter_accepted")
        except Exception as exc:
            store.fail_attempt(claimed, error_code=getattr(exc, "code", "desktop_handoff_failed"),
                               error_message=str(exc), retryable=False)
            export_delivery_receipt(store, delivery_id)
            raise
        export_delivery_receipt(store, delivery_id)
        return prompt_path
