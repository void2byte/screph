"""Live, bounded authority for a user-delegated project task.

The serializable summary is evidence, not a bearer token. Authority is issued by
the workspace when the user submits, and is never reconstructed from model text
or conversation history. Domain preview/apply guards remain mandatory.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import time
from typing import Any, Mapping


DELEGATION_GUIDANCE = (
    "task_mode selects manual, adaptive, or delegated execution. In manual mode each change "
    "is reviewed by the user. In adaptive mode choose which in-scope steps to do yourself and "
    "when a concrete user decision would improve the result. In delegated mode persist through "
    "the complete goal and request user input only when missing information, authority, or a "
    "real blocker makes it necessary. In adaptive/delegated mode Screph has a bounded user task grant. "
    "Prepare changes through the same tools and stop at each proposal; the host applies in-scope "
    "changes and resumes you with verified receipts and fresh state. "
    "Application settings and connected text documents use this same flow. Read exact revisions before "
    "editing; a saved setting may require a new request or application restart, as its receipt states. "
    "Continue the entire original "
    "goal across those turns, not just its first step. Do not ask to confirm changes already in "
    "that live scope. permission_mode is independent of task_mode. With full_access the host "
    "authorizes all registered actions available in the current tool context unless the user disables them in settings, "
    "including Canvas deletion, locking and exact project Undo/Redo. Read fresh query/history references and revisions; "
    "owner locks, source guards, Stop and action/time limits still apply. With full_access the host can "
    "authorize the exact published CV code revision within the live task without another human "
    "approval; use cv.review_pipeline_code after publication and before execution. With confirm "
    "each change requires user review. Manual task mode still reviews every change. "
    "The grant covers published owner tools only; it does not add arbitrary eval or shell access. "
    "Owner-required answers from the user and emergency Stop decisions remain user responses. "
    "Coding handoffs use their captured native execution permissions. "
    "A delivery ACK, a successful CV launch and an untested generated file "
    "are not proof that the user's task is complete. Inspect actual outcomes and report remaining "
    "limitations. A failed run of your authored CV code is not by itself an external blocker: "
    "inspect the operation contract and execution trace, correct the failing source, publish and "
    "review the new revision, then rerun within the task's action and time limits. Do not blindly "
    "repeat actions with unknown effects or override cancellation, changed context or revoked authority. "
    "Recipe validation must reuse its frozen parameters on the validation input."
    " When a response from the user is needed, call agent.request_user_input with concrete questions "
    "and stop at its proposal. Only the UI can answer. Never put an invented answer in task memory. "
    "After user_edited decisions inspect current state and continue from the user's changes; "
    "the previous unapplied proposal was discarded."
)


def _path_key(value: str) -> str:
    return str(Path(value).resolve()).casefold() if value else ""


@dataclass
class DelegatedTaskGrant:
    task_id: str
    project_path: str
    output_root: str
    allowed_actions: frozenset[str]
    mode: str = "delegated"
    permission_mode: str = "confirm"
    max_actions: int = 64
    duration_seconds: int = 3600
    created_at: float = field(default_factory=time.monotonic)
    receipts: dict[str, dict[str, Any]] = field(default_factory=dict)
    revoked_reason: str = ""

    def require(self, *, task_id: str, project_path: str, action_id: str,
                kind: str, arguments: Mapping[str, Any]) -> str:
        if self.revoked_reason:
            raise ValueError("agent.delegation_revoked")
        if task_id != self.task_id or _path_key(project_path) != _path_key(self.project_path):
            raise ValueError("agent.delegation_project_changed")
        if time.monotonic() - self.created_at > self.duration_seconds:
            raise ValueError("agent.delegation_expired")
        if kind not in self.allowed_actions:
            raise ValueError("agent.delegation_action_outside_scope")
        if len(self.receipts) >= self.max_actions:
            raise ValueError("agent.delegation_action_limit")
        digest = hashlib.sha256(json.dumps(
            {"kind": kind, "arguments": dict(arguments)}, sort_keys=True,
            ensure_ascii=False, allow_nan=False, separators=(",", ":"),
        ).encode("utf-8")).hexdigest()
        if action_id in self.receipts:
            # A callback replay must not repeat an effect, including one with an
            # unknown outcome. Reconciliation belongs to the owner.
            raise ValueError("agent.delegation_action_already_attempted")
        if sum(row.get("arguments_digest") == digest and row.get("status") == "blocked"
               for row in self.receipts.values()) >= 2:
            raise ValueError("agent.delegation_repeated_blocker")
        return digest

    def begin_action(self, action_id: str, kind: str, digest: str) -> None:
        self.receipts[action_id] = {"kind": kind, "arguments_digest": digest,
                                    "status": "applying"}

    def finish_action(self, action_id: str, status: str, error_code: str = "") -> None:
        self.receipts[action_id].update(status=status, error_code=error_code)
        if status not in {"applied", "blocked"}:
            self.revoke("action_failed")

    def accept_saved_project(self, path: str) -> None:
        resolved = Path(path).resolve()
        if not resolved.is_relative_to(Path(self.output_root).resolve()):
            raise ValueError("agent.delegation_save_outside_scope")
        self.project_path = str(resolved)

    def revoke(self, reason: str) -> None:
        self.revoked_reason = self.revoked_reason or reason

    def summary(self) -> dict[str, Any]:
        return {
            "mode": self.mode, "permission_mode": self.permission_mode, "task_id": self.task_id,
            "project_path": self.project_path, "output_root": self.output_root,
            "allowed_actions": sorted(self.allowed_actions),
            "max_actions": self.max_actions, "duration_seconds": self.duration_seconds,
            "attempted_actions": len(self.receipts), "revoked_reason": self.revoked_reason,
            "receipts": {key: dict(value) for key, value in self.receipts.items()},
        }
