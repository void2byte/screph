"""Agent tools for reviewed Canvas relations and Selection Area feature ownership."""

from __future__ import annotations

from copy import deepcopy

from PySide6.QtCore import QCoreApplication

from screen_selector.selector.application.agent_relations import (
    CanvasRelationCommandService, RELATION_SCHEMAS,
)
from screen_selector.selector.application.element_commands import ElementCommandError

from ..contracts import ActionRequest, ActionResult, ActionRiskLevel, ActionSpec, ActionStatus
from .selector_commands import element_command_error_message


_OPERATIONS = {
    "canvas.create_relation": "create_relation",
    "canvas.remove_relation": "remove_relation",
    "canvas.assign_feature_owner": "assign_feature_owner",
}


def canvas_relation_specs() -> tuple[ActionSpec, ...]:
    specs = [ActionSpec(
        kind="canvas.describe_relations", competence="canvas", adapter_key="canvas_relations",
        title=QCoreApplication.translate("AgentCanvasRelations", "Виды связей Canvas"),
        summary="Read supported association and hierarchy endpoint kinds, and feature owner rules. "
                "Inspect current objects with canvas.inspect_objects before a mutation.",
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
    )]
    for kind, title, summary, risk in (
        ("canvas.create_relation", "Создать связь Canvas",
         "Create an association or hierarchy relation between existing element/feature IDs. "
         "An association between two elements can span different frames in this project. "
         "A hierarchy relation reparents its child and detaches its previous parent. "
         "Use expected_revision from canvas.inspect_objects. Await confirmation.", ActionRiskLevel.MEDIUM),
        ("canvas.remove_relation", "Удалить связь Canvas",
         "Remove one existing association or hierarchy relation by its inspected edge ID. "
         "Removing hierarchy detaches the child. Await confirmation.", ActionRiskLevel.DESTRUCTIVE),
        ("canvas.assign_feature_owner", "Назначить владельца признака",
         "Assign one existing feature to a structural Selection Area using its inspected IDs. "
         "The previous feature owner is replaced. Await confirmation.", ActionRiskLevel.MEDIUM),
    ):
        specs.append(ActionSpec(
            kind=kind, competence="canvas", adapter_key="canvas_relations",
            title=QCoreApplication.translate("AgentCanvasRelations", title), summary=summary,
            risk_level=risk, permission_required=True,
            input_schema=deepcopy(RELATION_SCHEMAS[_OPERATIONS[kind]]),
        ))
    return tuple(specs)


class CanvasRelationsAgentAdapter:
    key = "canvas_relations"
    competence = "canvas"

    def __init__(self, canvas: object, *, element_commands) -> None:
        self.commands = CanvasRelationCommandService(canvas, element_commands=element_commands)
        self.element_commands = element_commands

    def preview(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        return self._dispatch(request, spec, apply=False)

    def apply(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        return self._dispatch(request, spec, apply=True)

    def discard_preview_token(self, token: str) -> None:
        self.commands.discard(token)

    def capture_turn_revision(self):
        return self.element_commands.capture_turn_revision()

    def require_turn_revision(self, revision):
        self.element_commands.require_turn_revision(revision)

    def _dispatch(self, request: ActionRequest, spec: ActionSpec, *, apply: bool) -> ActionResult:
        try:
            if spec.kind == "canvas.describe_relations":
                return ActionResult(status=ActionStatus.APPLIED, kind=spec.kind,
                                    competence=self.competence, output_payload=self.commands.describe())
            operation = _OPERATIONS.get(spec.kind)
            if operation is None:
                return ActionResult.unsupported_action(kind=spec.kind, competence=spec.competence,
                                                       adapter_key=self.key)
            if apply:
                output = self.commands.apply(request.preview_token, operation, request.input_payload)
                return ActionResult(status=ActionStatus.APPLIED, kind=spec.kind,
                                    competence=self.competence, output_payload=output,
                                    message=QCoreApplication.translate("AgentCanvasRelations", "Изменение Canvas применено."))
            token, preview = self.commands.prepare(operation, request.input_payload)
            return ActionResult(status=ActionStatus.PREVIEW, kind=spec.kind,
                                competence=self.competence, preview_payload=preview,
                                preview_token=token, requires_confirmation=True,
                                message=QCoreApplication.translate("AgentCanvasRelations", "Проверьте связь и последствия перед применением."))
        except ElementCommandError as exc:
            return ActionResult.blocked(kind=spec.kind, competence=self.competence,
                                        code="agent.canvas." + exc.code,
                                        message=element_command_error_message(exc),
                                        details={"reason": str(exc)})
        except RuntimeError as exc:
            # The project mutation gateway has already restored its snapshot.
            return ActionResult.blocked(kind=spec.kind, competence=self.competence,
                                        code="agent.canvas.owner_rejected",
                                        message=QCoreApplication.translate(
                                            "AgentCanvasRelations", "Selector отклонил изменение связи. Состояние Canvas восстановлено."),
                                        details={"reason": str(exc)})
