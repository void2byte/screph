from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from typing import Any

from .candidate_to_markup import require_single_canonical_markup_operation
from .app_mode import AppMode
from .agent_contracts import (
    CVModeAgentCommand,
    CVModeAgentOutcome,
    CVModeAgentSnapshotRequest,
)
from .markup_types import GUI_AUTOMATION_MARKUP_CATALOG
from .mode_markup import (
    ModeMarkupRefPackage,
    ModeMarkupReviewDecision,
    map_gui_automation_candidates_to_markup_refs,
    promote_mode_markup_ref_to_canonical_target,
)


GUI_AUTOMATION_AGENT_CONTEXT_SCHEMA = "cv-mode-agent-context.v1"

_READ_ONLY_ACTIONS = (
    "cv.gui_automation.explain_context",
    "cv.gui_automation.explain_markup_links",
    "cv.gui_automation.create_markup_refs",
)
_MUTATING_ACTIONS = (
    "cv.gui_automation.create_review_draft",
    "cv.gui_automation.prepare_markup_promotion_patch",
)
_SUPPORTED_ACTIONS = (*_READ_ONLY_ACTIONS, *_MUTATING_ACTIONS)


@dataclass(frozen=True)
class GuiAutomationCvAgentProvider:
    cv_mode: str = AppMode.GUI_AUTOMATION.value

    @property
    def action_catalog(self) -> tuple[dict[str, Any], ...]:
        return tuple(
            {
                "kind": kind,
                "risk": "medium" if kind in _MUTATING_ACTIONS else "read_only",
                "mutates_state": kind in _MUTATING_ACTIONS,
                "requires_confirmation": kind in _MUTATING_ACTIONS,
            }
            for kind in _SUPPORTED_ACTIONS
        )

    @property
    def forbidden_actions(self) -> tuple[str, ...]:
        return ()

    def preview(self, command: CVModeAgentCommand) -> CVModeAgentOutcome:
        return self._dispatch_command(command, status="preview")

    def apply(self, command: CVModeAgentCommand) -> CVModeAgentOutcome:
        return self._dispatch_command(command, status="applied")

    def revert(self, revert_token: dict[str, Any]) -> CVModeAgentOutcome:
        return CVModeAgentOutcome(
            status="failed",
            payload={"revert_token": dict(revert_token or {})},
            diagnostics=(
                {
                    "code": "agent.cv.gui_automation.revert_not_supported",
                    "message": "GUI automation agent actions use explicit patches.",
                    "severity": "error",
                },
            ),
        )

    def build_snapshot(
        self,
        request: CVModeAgentSnapshotRequest | None = None,
        *,
        markup_refs: ModeMarkupRefPackage | dict[str, Any] | None = None,
        review: ModeMarkupReviewDecision | dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        selection = dict(getattr(request, "selection", {}) or {}) if request else {}
        package = _coerce_markup_package(markup_refs)
        review_payload = _review_payload(review)
        snapshot = {
            "schema_version": GUI_AUTOMATION_AGENT_CONTEXT_SCHEMA,
            "cv_mode": self.cv_mode,
            "context_revision": "",
            "selection": selection,
            "capabilities": [item["kind"] for item in self.action_catalog],
            "forbidden_capabilities": [],
            "markup_type_catalog": GUI_AUTOMATION_MARKUP_CATALOG.to_dict(),
            "gui_automation": {
                "markup": _markup_summary(package),
                "review": review_payload,
                "review_state": (
                    str(review_payload.get("decision") or "not_reviewed")
                    if review_payload
                    else "not_reviewed"
                ),
            },
        }
        snapshot["context_revision"] = _revision(snapshot)
        return snapshot

    def command_snapshot(self, command: CVModeAgentCommand) -> dict[str, Any]:
        """Owner snapshot used both to freeze approval and to reject stale apply."""
        payload = dict(command.payload or {})
        return self.build_snapshot(markup_refs=payload.get('markup_refs'),
                                   review=_review_payload_for_revision(payload))

    def _dispatch_command(
        self,
        command: CVModeAgentCommand,
        *,
        status: str,
    ) -> CVModeAgentOutcome:
        if not isinstance(command, CVModeAgentCommand):
            raise TypeError("GUI automation agent provider requires a command.")
        kind = str(command.kind or "").strip()
        payload = dict(command.payload or {})
        if kind not in _SUPPORTED_ACTIONS:
            return _invalid_outcome(
                kind,
                "agent.cv.mode_action_not_supported",
                f"GUI automation agent action is not supported: {kind}",
            )
        if kind in _MUTATING_ACTIONS:
            stale = _stale_revision_diagnostic(
                command,
                self.command_snapshot(command),
                required=status == "applied",
            )
            if stale is not None:
                return CVModeAgentOutcome(
                    status="failed",
                    payload={"kind": kind},
                    diagnostics=(stale,),
                )
            if kind == "cv.gui_automation.create_review_draft":
                return self._build_review_draft_outcome(payload, status=status)
            if kind == "cv.gui_automation.prepare_markup_promotion_patch":
                return self._build_markup_promotion_patch_outcome(
                    payload,
                    status=status,
                )
        if kind == "cv.gui_automation.explain_context":
            result = {
                "snapshot": self.build_snapshot(
                    markup_refs=payload.get("markup_refs"),
                    review=payload.get("review"),
                )
            }
        elif kind == "cv.gui_automation.explain_markup_links":
            result = {
                "markup_links": _markup_summary(
                    _coerce_markup_package(payload.get("markup_refs"))
                )
            }
        elif kind == "cv.gui_automation.create_markup_refs":
            try:
                result = {
                    "markup_refs": _build_markup_refs_package(payload).to_dict(),
                }
            except Exception as exc:
                return _invalid_outcome(
                    "cv.gui_automation.create_markup_refs",
                    "agent.cv.gui_automation.markup_refs_invalid",
                    f"GUI automation markup refs payload is invalid: {exc}",
                )
        else:
            result = {}
        return CVModeAgentOutcome(status=status, payload=result, diagnostics=())

    def _build_review_draft_outcome(
        self,
        payload: dict[str, Any],
        *,
        status: str,
    ) -> CVModeAgentOutcome:
        review_payload = _review_payload_for_revision(payload)
        if not isinstance(review_payload, dict):
            return _invalid_outcome(
                "cv.gui_automation.create_review_draft",
                "agent.cv.gui_automation.review_invalid",
                "GUI automation review draft payload must contain a review decision object.",
            )
        try:
            draft = ModeMarkupReviewDecision.from_dict(dict(review_payload))
        except Exception as exc:
            return _invalid_outcome(
                "cv.gui_automation.create_review_draft",
                "agent.cv.gui_automation.review_invalid",
                f"GUI automation review draft is invalid: {exc}",
            )
        return CVModeAgentOutcome(
            status=status,
            payload={
                "kind": "cv.gui_automation.create_review_draft",
                "review_draft": draft.to_dict(),
                "context_revision": self.build_snapshot(
                    markup_refs=payload.get("markup_refs"),
                    review=draft,
                )["context_revision"],
            },
            diagnostics=(),
        )

    def _build_markup_promotion_patch_outcome(
        self,
        payload: dict[str, Any],
        *,
        status: str,
    ) -> CVModeAgentOutcome:
        try:
            package = _coerce_markup_package_required(payload.get("markup_refs"))
            review = ModeMarkupReviewDecision.from_dict(
                dict(_review_payload_for_revision(payload) or {})
            )
        except Exception as exc:
            return _invalid_outcome(
                "cv.gui_automation.prepare_markup_promotion_patch",
                "agent.cv.gui_automation.markup_promotion_invalid",
                f"GUI automation markup promotion payload is invalid: {exc}",
            )
        if package.type_catalog_id != GUI_AUTOMATION_MARKUP_CATALOG.catalog_id:
            return _invalid_outcome(
                "cv.gui_automation.prepare_markup_promotion_patch",
                "agent.cv.gui_automation.markup_promotion_invalid",
                "GUI automation promotion requires gui_automation markup refs.",
            )
        candidate_id = str(
            payload.get("markup_candidate_id")
            or review.markup_candidate_id
            or ""
        ).strip()
        if candidate_id and candidate_id != review.markup_candidate_id:
            return _invalid_outcome(
                "cv.gui_automation.prepare_markup_promotion_patch",
                "agent.cv.gui_automation.markup_promotion_invalid",
                "GUI automation promotion candidate id does not match review decision.",
            )
        ref = next(
            (
                item
                for item in package.refs
                if item.markup_candidate_id == review.markup_candidate_id
            ),
            None,
        )
        if ref is None:
            return _invalid_outcome(
                "cv.gui_automation.prepare_markup_promotion_patch",
                "agent.cv.gui_automation.markup_candidate_missing",
                "GUI automation promotion references an unknown markup_candidate_id.",
            )
        try:
            promotion = promote_mode_markup_ref_to_canonical_target(
                ref,
                review,
                target_ref=str(payload.get("target_ref") or ""),
                name=str(payload.get("name") or ""),
            )
        except Exception as exc:
            return _invalid_outcome(
                "cv.gui_automation.prepare_markup_promotion_patch",
                "agent.cv.gui_automation.markup_promotion_invalid",
                f"GUI automation markup promotion patch is invalid: {exc}",
            )
        patch = promotion.to_project_patch()
        _attach_payload_markup_refs_ref_to_promotion_patch(patch, payload)
        return CVModeAgentOutcome(
            status=status,
            payload={
                "kind": "cv.gui_automation.prepare_markup_promotion_patch",
                "promotion_patch": patch,
                "context_revision": self.build_snapshot(
                    markup_refs=package,
                    review=review,
                )["context_revision"],
            },
            diagnostics=(),
        )


def _coerce_markup_package(
    value: ModeMarkupRefPackage | dict[str, Any] | None,
) -> ModeMarkupRefPackage | None:
    if value is None:
        return None
    if isinstance(value, ModeMarkupRefPackage):
        return value
    if isinstance(value, dict):
        return ModeMarkupRefPackage.from_dict(dict(value))
    raise TypeError(
        "GUI automation markup_refs must be a ModeMarkupRefPackage or mapping."
    )


def _attach_payload_markup_refs_ref_to_promotion_patch(
    patch: dict[str, Any],
    payload: dict[str, Any],
) -> None:
    markup_refs_ref = str(
        payload.get("markup_refs_ref") or payload.get("mode_package_ref") or ""
    ).strip()
    if not markup_refs_ref:
        return
    patch["markup_refs_ref"] = markup_refs_ref
    operation = require_single_canonical_markup_operation(
        patch,
        operation_label="GUI automation promotion",
    )
    target = operation["payload"]
    properties = target.get("properties")
    if not isinstance(properties, dict):
        properties = {}
        target["properties"] = properties
    properties["markup_refs_ref"] = markup_refs_ref
    properties["mode_package_ref"] = markup_refs_ref


def _coerce_markup_package_required(
    value: ModeMarkupRefPackage | dict[str, Any] | None,
) -> ModeMarkupRefPackage:
    package = _coerce_markup_package(value)
    if package is None:
        raise ValueError("GUI automation promotion requires markup_refs.")
    return package


def _build_markup_refs_package(payload: dict[str, Any]) -> ModeMarkupRefPackage:
    candidates = payload.get("candidates")
    source_id = str(payload.get("source_id") or "").strip()
    artifact_ref = str(payload.get("artifact_ref") or "").strip()
    return map_gui_automation_candidates_to_markup_refs(
        candidates,
        source_id=source_id,
        artifact_ref=artifact_ref,
    )


def _markup_summary(package: ModeMarkupRefPackage | None) -> dict[str, Any]:
    if package is None:
        return {
            "type_catalog_id": GUI_AUTOMATION_MARKUP_CATALOG.catalog_id,
            "type_namespace": GUI_AUTOMATION_MARKUP_CATALOG.type_namespace,
            "source_id": "",
            "candidate_count": 0,
            "by_evidence_kind": {},
            "candidates": [],
        }
    payload = package.to_dict()
    return {
        "type_catalog_id": payload["type_catalog_id"],
        "type_namespace": payload["type_namespace"],
        "source_id": payload["source_id"],
        "candidate_count": payload["summary"]["candidate_count"],
        "by_evidence_kind": dict(payload["summary"]["by_evidence_kind"]),
        "candidates": [
            {
                "markup_candidate_id": item.markup_candidate_id,
                "type_id": item.type_id,
                "type_catalog_id": item.type_catalog_id,
                "evidence_kind": item.evidence_kind,
                "evidence_id": item.evidence_id,
                "source_artifact_ref": item.source_artifact_ref,
            }
            for item in package.refs[:50]
        ],
    }


def _review_payload(
    value: ModeMarkupReviewDecision | dict[str, Any] | None,
) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, ModeMarkupReviewDecision):
        return value.to_dict()
    if isinstance(value, dict):
        return ModeMarkupReviewDecision.from_dict(dict(value)).to_dict()
    raise TypeError(
        "GUI automation review must be a ModeMarkupReviewDecision or mapping."
    )


def _review_payload_for_revision(payload: dict[str, Any]) -> Any:
    return (
        payload.get("review_decision")
        or payload.get("review_draft")
        or payload.get("draft_review")
        or payload.get("review")
        or payload.get("decision")
    )


def _stale_revision_diagnostic(
    command: CVModeAgentCommand,
    snapshot: dict[str, Any],
    *,
    required: bool,
) -> dict[str, Any] | None:
    expected = str(command.expected_context_revision or "").strip()
    actual = str(snapshot.get("context_revision") or "").strip()
    if required and not expected:
        return {
            "code": "agent.cv.context_stale",
            "message": "GUI automation draft action requires expected_context_revision.",
            "severity": "error",
            "details": {"actual_context_revision": actual},
        }
    if expected and actual and expected != actual:
        return {
            "code": "agent.cv.context_stale",
            "message": "GUI automation context revision is stale.",
            "severity": "error",
            "details": {
                "expected_context_revision": expected,
                "actual_context_revision": actual,
            },
        }
    return None


def _invalid_outcome(kind: str, code: str, message: str) -> CVModeAgentOutcome:
    return CVModeAgentOutcome(
        status="failed",
        payload={"kind": kind},
        diagnostics=({"code": code, "message": message, "severity": "error"},),
    )


def _revision(snapshot: dict[str, Any]) -> str:
    payload = {
        key: value for key, value in snapshot.items() if key != "context_revision"
    }
    encoded = json.dumps(
        payload,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()
