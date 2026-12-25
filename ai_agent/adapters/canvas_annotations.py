"""Reviewed text annotation through the canonical Selector command owner."""

from copy import deepcopy

from PySide6.QtCore import QCoreApplication

from ai_agent.contracts import ActionResult, ActionRiskLevel, ActionSpec, ActionStatus
from screen_selector.selector.application.element_commands import ANNOTATION_SCHEMA, ElementCommandError


def canvas_annotation_specs():
    return (ActionSpec(
        kind="canvas.set_annotation", competence="canvas", adapter_key="canvas_annotations",
        title=QCoreApplication.translate("AgentCanvasAnnotations", "Изменить аннотацию элемента"),
        summary="Set or clear one Canvas element's main text annotation (description_human). "
                "Read canvas.inspect_objects in this turn and pass its revision as expected_revision. "
                "Preserves text verbatim, requires review, and creates one canonical undo step.",
        risk_level=ActionRiskLevel.MEDIUM, permission_required=True,
        input_schema=deepcopy(ANNOTATION_SCHEMA)),)


class CanvasAnnotationsAgentAdapter:
    key = "canvas_annotations"
    competence = "canvas"

    def __init__(self, canvas, *, element_commands):
        self.canvas = canvas
        self.commands = element_commands

    def capture_turn_revision(self):
        return self.commands.capture_turn_revision()

    def require_turn_revision(self, revision):
        self.commands.require_turn_revision(revision)

    def discard_preview_token(self, token):
        self.commands.discard(token)

    def preview(self, request, spec):
        return self._dispatch(request, spec, apply=False)

    def apply(self, request, spec):
        return self._dispatch(request, spec, apply=True)

    def _dispatch(self, request, spec, *, apply):
        if spec.kind != "canvas.set_annotation":
            return ActionResult.unsupported_action(kind=spec.kind, competence=self.competence, adapter_key=self.key)
        try:
            if apply:
                output = self.commands.apply_annotation(request.preview_token, request.input_payload)
                return ActionResult(status=ActionStatus.APPLIED, kind=spec.kind, competence=self.competence,
                    output_payload=output,
                    message=QCoreApplication.translate("AgentCanvasAnnotations", "Аннотация элемента изменена."))
            token, preview = self.commands.prepare_annotation(request.input_payload)
            return ActionResult(status=ActionStatus.PREVIEW, kind=spec.kind, competence=self.competence,
                preview_payload=preview, preview_token=token, requires_confirmation=True,
                message=QCoreApplication.translate("AgentCanvasAnnotations", "Проверьте текст аннотации и подтвердите изменение."))
        except ElementCommandError as exc:
            return ActionResult.blocked(kind=spec.kind, competence=self.competence,
                code=f"agent.canvas.{exc.code}",
                message=QCoreApplication.translate("AgentCanvasAnnotations", "Изменение аннотации отклонено. Заново прочитайте состояние элемента."),
                details={"reason": str(exc)})
        except (ValueError, RuntimeError):
            return ActionResult.blocked(kind=spec.kind, competence=self.competence,
                code="agent.canvas.annotation_unavailable",
                message=QCoreApplication.translate("AgentCanvasAnnotations", "Не удалось изменить аннотацию элемента."))
