"""Volatile authority for one task and its explicit confirmation boundaries.

The saved snapshot is explanatory memory, never an executable continuation.
Only the current UI session can associate a prepared action with its task.
"""

from __future__ import annotations

from dataclasses import asdict, replace
from typing import Any

from ..contracts import ActionResult
from ..runtime_session import RuntimeAttachmentRef
from .contracts import AgentChatRequest, AgentChatResult
from .fact_memory import AgentFactMemory


class AgentTaskState:
    def __init__(self) -> None:
        self.request: AgentChatRequest | None = None
        self.runtime_session: RuntimeAttachmentRef | None = None
        self.task_id = ""
        self.phase = "idle"
        self.usage: dict[str, Any] = {}
        self.decisions: list[dict[str, Any]] = []
        self.pending_action_ids: set[str] = set()
        self.pending_title = ""  # of the first action that waits for the person
        self.origin_turn: dict[str, Any] = {}
        self.image_digests: dict[str, str] = {}
        self.model_route: dict[str, str] = {}
        self.execution_identity: dict[str, str] = {}
        self.delegation: dict[str, Any] = {}
        self.facts = AgentFactMemory()
        self._observation_invalidation = ""

    @property
    def live(self) -> bool:
        """The task runs, waits for a person or waits for a job."""
        return self.phase in {"running", "awaiting_confirmation", "awaiting_job", "ready_to_resume"}

    def begin(self, request: AgentChatRequest, turn: dict[str, Any]) -> None:
        context = turn.get("context_payload") or request.context_snapshot.get("payload") or {}
        self.runtime_session = RuntimeAttachmentRef.from_context(context)
        self.request = request
        self.task_id = request.request_id
        self.phase = "running"
        self.usage = {}
        self.decisions = []
        self.pending_action_ids = set()
        self.origin_turn = dict(turn)
        self.image_digests = {}
        self.model_route = {}
        self.execution_identity = {}
        self.delegation = {}
        self.facts = AgentFactMemory()
        self._observation_invalidation = ""

    def observe(self, result: AgentChatResult) -> None:
        if (not self.request or result.request_id != self.request.request_id
                or result.session_id != self.request.session_id):
            return
        self.usage = dict(result.usage)
        identity = result.metadata.get("execution_identity", {})
        self.execution_identity = {key: value for key, value in dict(identity or {}).items()
                                   if key in {"model", "backend"} and isinstance(value, str)}
        if not self.model_route:
            self.model_route = dict(result.metadata.get("model_route") or {})
        for item in dict(result.diagnostics.get("delivered_images") or {}).get(
            "items", []
        ):
            self.image_digests[str(item["id"])] = str(item["sha256"])
        if self.phase in {"cancelled", "blocked"}:
            return
        self.facts.observe(
            result.metadata.get("observations", ()), request_id=result.request_id,
            omitted=result.metadata.get("omitted_observations", 0),
        )
        if self._observation_invalidation:
            self.facts.invalidate(self._observation_invalidation)
        if result.status in {"failed", "blocked", "cancelled"}:
            self.facts.invalidate("task_cancelled" if result.status == "cancelled" else "turn_stopped")
        if result.status in {"completed", "failed", "blocked", "cancelled"}:
            self.request = replace(self.request, transient_images=())
        self.phase = result.status
        self.pending_action_ids = set()
        if result.diagnostics.get("code") == "agent.tool_action_prepared":
            self.pending_action_ids = {
                str(action.get("action_id") or "") for action in result.proposed_actions
            } - {""}
            self.pending_title = next((str(action["human_title"]) for action in result.proposed_actions
                                       if action.get("human_title")), "")
            self.phase = "awaiting_confirmation"

    def decide(
        self, action_id: str, *, decision: str, result: ActionResult | None = None,
        retry_blocked: bool = False, kind: str = "",
    ) -> bool:
        if (
            self.phase != "awaiting_confirmation"
            or action_id not in self.pending_action_ids
        ):
            return False
        self.pending_action_ids.remove(action_id)
        status = str(getattr(getattr(result, "status", None), "value", ""))
        if decision == "approved":
            self.observe_mutation(result)
        elif decision == "user_edited":
            self.facts.invalidate("source_revision_changed")
        elif decision == "rejected":
            self.facts.invalidate("task_cancelled")
        self.decisions.append(
            {
                "action_id": action_id,
                "decision": decision,
                "status": status,
                "kind": str(result.kind if result is not None else kind),
                "error_code": str(getattr(result, "error_code", "")),
                "message": str(getattr(result, "message", "")),
                "output": _outcome_summary(result),
            }
        )
        replannable = retry_blocked and decision == "approved" and status == "blocked"
        if not replannable and decision != "user_edited" and (decision != "approved" or status != "applied"):
            self.phase = "cancelled" if decision == "rejected" else "blocked"
            self.pending_action_ids.clear()
            self.request = replace(self.request, transient_images=())
            return False
        if not self.pending_action_ids:
            self.phase = "ready_to_resume"
            return True
        return False

    def block_continuation(self) -> None:
        self.phase = "blocked"
        self.facts.invalidate("turn_stopped")
        self.pending_action_ids.clear()
        if self.request is not None:
            self.request = replace(self.request, transient_images=())

    def resume(
        self, request: AgentChatRequest, *, project_path: str | None = None
    ) -> AgentChatRequest:
        if self.phase != "ready_to_resume" or self.request is None:
            raise ValueError("agent.task_not_resumable")
        old_context = dict(
            self.origin_turn.get("context_payload")
            or self.request.context_snapshot.get("payload")
            or {}
        )
        new_context = dict(request.context_snapshot.get("payload") or {})
        try:
            if request.session_id != self.request.session_id:
                raise ValueError("agent.task_conversation_changed")
            if RuntimeAttachmentRef.from_context(new_context) != self.runtime_session:
                raise ValueError("agent.task_runtime_changed")
        except ValueError:
            self.block_continuation()
            raise
        new_project = (
            project_path
            if project_path is not None
            else new_context.get("project_path", "")
        )
        if old_context.get("project_path", "") != new_project:
            self.block_continuation()
            raise ValueError("agent.task_project_changed")
        self.facts.invalidate("turn_continued")
        attachment = self.request.as_dict()["attachment_context"]
        attachment["image_refs"] = [
            {**ref, "expected_sha256": self.image_digests.get(str(ref.get("id")), "")}
            for ref in attachment.get("image_refs", [])
        ]
        request = replace(
            request,
            text=self.request.text,
            attachment_context=attachment,
            transient_images=self.request.transient_images,
            selected_skill_paths=self.request.selected_skill_paths,
            metadata={
                **dict(request.metadata),
                "previous_run_usage": dict(self.usage),
                "task_model_route": dict(self.model_route),
                "agent_role": dict(
                    self.request.metadata.get("agent_role") or {}
                ),
                "task_memory": self.snapshot(),
                "task_mode": str(self.request.metadata.get("task_mode") or "manual"),
            },
        )
        self.request = request
        self.phase = "running"
        self._observation_invalidation = ""
        return request

    def observe_mutation(self, result: ActionResult | None) -> None:
        # Application operations can affect other domains too. Invalidation also
        # covers observations queued by a worker before a concurrent UI mutation.
        status = str(getattr(getattr(result, "status", None), "value", ""))
        self._observation_invalidation = "action_applied" if status == "applied" else "action_failed"
        self.facts.invalidate(self._observation_invalidation)

    def accept_saved_project(self, path: str) -> None:
        """Advance identity only after the host validates its own save receipt."""
        context = dict(self.origin_turn.get("context_payload") or {})
        context["project_path"] = path
        self.origin_turn["context_payload"] = context

    def cancel(self) -> None:
        if self.live:
            self.phase = "cancelled"
            self.facts.invalidate("task_cancelled")
        self.pending_action_ids.clear()
        if self.request:
            self.request = replace(self.request, transient_images=())

    def snapshot(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            **({"conversation_id": self.request.session_id, "request_id": self.request.request_id,
                "runtime_session": asdict(self.runtime_session)}
               if self.runtime_session is not None else {}),
            "phase": self.phase,
            "goal_and_constraints": self.request.text if self.request else "",
            "decisions": list(self.decisions),
            "usage": dict(self.usage),
            "delegation": dict(self.delegation),
            **self.facts.snapshot(),
        }


def _outcome_summary(result: ActionResult | None) -> dict[str, Any]:
    """Remember evidence of completion, without stale subjects or authority tokens.

    The complete receipt stays in action history. A continuation must query its
    owner again instead of reusing identifiers from an earlier project revision.
    """
    payload = dict(result.output_payload) if result else {}
    summary = {}
    if result is not None and result.kind in {
        "cv.patch_graph_spec", "cv.patch_pipeline_spec", "cv.review_pipeline_code",
    }:
        # A later review needs the exact published identity. Never include the
        # source, authority tokens or graph snapshots in continuation history.
        fields = ("node_id", "step_id", "revision", "source_digest", "source_contract_digest",
                  "trusted_code", "reviewed")

        def identity(receipt):
            return {key: receipt[key] for key in fields if key in receipt}

        if payload.get("code_publications"):
            summary["code_publications"] = [identity(item) for item in payload["code_publications"]]
        if payload.get("review_receipt"):
            summary["review_receipt"] = identity(payload["review_receipt"])
    if result is not None and result.kind == "project.save_current":
        # Save and optional Code publication have separate outcomes. Keep the
        # owner's warning in continuation/status as well as action history;
        # neither diagnostics nor a saved path grant Handoff authority.
        summary.update({key: payload[key] for key in (
            "canonical_committed", "saved_project_path", "save_diagnostics", "reason",
            "handoff_available", "warning",
            "handoff_prepared",
        ) if key in payload})
    if isinstance(payload.get("operation"), str):
        summary["operation"] = payload["operation"][:80]
    if type(payload.get("count")) is int:
        summary["count"] = payload["count"]
    if type(payload.get("undo_available")) is bool:
        summary["undo_available"] = payload["undo_available"]
    for label in ("element", "created", "member"):
        ids = payload.get(f"{label}_ids")
        if isinstance(ids, (list, tuple)):
            summary[f"{label}_count"] = len(ids)
    # These are correlation receipts, not executable authority or stale object
    # queries. The owner validates them again before use in a later turn.
    for key in ("job_id", "delivery_id", "dispatch_token", "operation_id", "session_id",
                "state", "observed_state", "recipe_hash"):
        if isinstance(payload.get(key), str):
            summary[key] = payload[key][:256]
    receipt = payload.get("saved_receipt")
    if isinstance(receipt, dict):
        summary["saved_receipt"] = dict(receipt)
    if payload.get("response_source") == "user_ui":
        summary.update(response_source="user_ui", answers=dict(payload.get("answers") or {}),
                       questions=list(payload.get("questions") or []))
    verification = payload.get("verification")
    if isinstance(verification, dict) and verification.get("source") == "cv.method_parameters":
        summary["verification"] = {
            key: verification[key] for key in (
                "status", "source", "before_revision", "after_revision", "observed_at", "rollback_verified"
            ) if key in verification
        }
        summary["changed_count"] = len(payload.get("changed_keys") or ())
    return summary
