"""Revision-bound timeline authoring through the existing Capture owner."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, replace
import uuid

from PySide6.QtCore import QCoreApplication

from ai_agent.contracts import ActionRequest, ActionResult, ActionRiskLevel, ActionSpec, ActionStatus
from .capture_observations import read_capture_observation


@dataclass(frozen=True)
class _TimelinePreview:
    identity: tuple
    capture_token: str



def timeline_authoring_specs():
    return (
        ActionSpec(kind="capture.inspect_timeline", competence="capture", adapter_key="timeline_authoring",
                   title=QCoreApplication.translate('AgentTimelineAuthoring', "Прочитать разметку таймлайна"),
                   summary="Read current frame count, committed intervals and their owner revision before authoring.",
                   risk_level=ActionRiskLevel.READ_ONLY, can_apply_directly=True,
                   input_schema={"type": "object", "properties": {}, "additionalProperties": False}),
        ActionSpec(kind="capture.author_timeline_selection", competence="capture", adapter_key="timeline_authoring",
                   title=QCoreApplication.translate('AgentTimelineAuthoring', "Изменить интервал таймлайна"), permission_required=True,
                   summary="Create or edit a labeled frame interval through Capture. Read inspect_timeline first. "
                           "start_frame/end_frame are zero-based inclusive; this does not import images or start recording.",
                   risk_level=ActionRiskLevel.MEDIUM,
                   input_schema={"type": "object", "additionalProperties": False,
                                 "required": ["operation", "expected_revision", "start_frame", "end_frame", "label"],
                                 "properties": {
                                     "operation": {"type": "string", "enum": ["create", "edit"]},
                                     "expected_revision": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
                                     "selection_id": {"type": "string", "minLength": 1, "maxLength": 128},
                                     "start_frame": {"type": "integer", "minimum": 0},
                                     "end_frame": {"type": "integer", "minimum": 0},
                                     "label": {"type": "string", "maxLength": 200},
                                     "note": {"type": "string", "maxLength": 1000},
                                     "tags": {"type": "array", "maxItems": 16,
                                              "items": {"type": "string", "maxLength": 80}},
                                 }}),
    )


class TimelineAuthoringAgentAdapter:
    key = "timeline_authoring"
    competence = "capture"

    def __init__(self, capture_adapter):
        self.capture = capture_adapter
        self._pending = {}

    def discard_preview_token(self, token):
        pending = self._pending.pop(token, None)
        if pending is not None:
            self.capture.discard_preview_token(pending.capture_token)

    def preview(self, request, spec):
        return self._dispatch(request, spec, apply=False)

    def apply(self, request, spec):
        return self._dispatch(request, spec, apply=True)

    def _observe(self, binding, controller):
        from .capture import _capture_state_payload, _timeline_selection_summary

        state, selection, observation = read_capture_observation(
            binding, state_reader=lambda: _capture_state_payload(binding, controller),
            selection_reader=lambda: _timeline_selection_summary(binding, controller))
        if not observation:
            raise ValueError("timeline_source_revision_unavailable")
        if len(selection.get("committed_ranges") or []) > 200:
            raise ValueError("timeline_selection_limit")
        return {"revision": observation["revision"], "state": observation["state"],
                "committed_ranges": deepcopy(selection.get("committed_ranges") or []),
                "active_selection": deepcopy(selection.get("active_selection") or {})}

    def _dispatch(self, request, spec, *, apply):
        pending = self._pending.pop(request.preview_token, None) if apply else None
        try:
            binding, controller, error = self.capture._binding_or_error(spec)
            if error is not None:
                return error
            snapshot = self._observe(binding, controller)
            args = dict(request.input_payload)
            if spec.kind == "capture.inspect_timeline":
                if args:
                    raise ValueError("unexpected_arguments")
                return ActionResult(status=ActionStatus.APPLIED if apply else ActionStatus.PREVIEW,
                                    kind=spec.kind, competence=spec.competence,
                                    output_payload=snapshot, preview_payload=snapshot)
            if args.get("expected_revision") != snapshot["revision"]:
                raise ValueError("stale_timeline_revision")
            operation = args.pop("operation", "")
            args.pop("expected_revision", None)
            if operation not in {"create", "edit"} or operation == "edit" and not args.get("selection_id"):
                raise ValueError("invalid_timeline_operation")
            prepared = (id(binding), id(controller), snapshot["revision"], deepcopy(dict(request.input_payload)))
            if apply and (pending is None or pending.identity != prepared):
                raise ValueError("timeline_preview_expired_or_changed")
            kind = f"capture.{operation}_timeline_selection"
            child = replace(request, kind=kind, input_payload=args,
                            preview_token=pending.capture_token if apply else "")
            owner_spec = replace(spec, kind=kind, adapter_key="capture")
            result = self.capture.apply(child, owner_spec) if apply else self.capture.preview(child, owner_spec)
            result = replace(result, kind=spec.kind)
            if result.status == ActionStatus.PREVIEW:
                token = uuid.uuid4().hex
                self._pending[token] = _TimelinePreview(prepared, result.preview_token)
                return replace(result, preview_token=token)
            if result.status == ActionStatus.APPLIED:
                return replace(result, output_payload={**dict(result.output_payload),
                    "operation": operation, "verification": self._observe(binding, controller)})
            return result
        except (ValueError, RuntimeError, OSError) as exc:
            return ActionResult.blocked(kind=spec.kind, competence=spec.competence,
                code="agent.timeline.authoring_rejected", message=QCoreApplication.translate('AgentTimelineAuthoring', "Таймлайн изменился или недоступен. Прочитайте его состояние заново."),
                details={"reason": str(exc)})
        finally:
            # Rejecting the outer binding must also revoke the Capture lease.
            # After apply this is harmless: Capture has already consumed it.
            if pending is not None:
                self.capture.discard_preview_token(pending.capture_token)
