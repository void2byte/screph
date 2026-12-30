"""Finite, reviewed Canvas geometry tools."""

from __future__ import annotations

from copy import deepcopy

from PySide6.QtCore import QCoreApplication

from screen_selector.selector.application.agent_geometry import AgentGeometryService, GEOMETRY_SCHEMAS
from screen_selector.selector.application.element_commands import ElementCommandError

from ..contracts import ActionRequest, ActionResult, ActionRiskLevel, ActionSpec, ActionStatus


OPERATIONS = {
    "canvas.move_objects": "move",
    "canvas.set_object_bbox": "set_bbox",
    "canvas.set_element_shape": "set_shape",
    "canvas.align_objects": "align",
    "canvas.distribute_objects": "distribute",
}


def canvas_geometry_specs() -> tuple[ActionSpec, ...]:
    descriptions = (
        ("canvas.move_objects", "Переместить объекты Canvas", "Move geometry-backed elements or features by source-image pixels. include_contents moves descendants of Selection Areas and their owned geometry-backed features."),
        ("canvas.set_object_bbox", "Изменить границы объекта Canvas", "Set one geometry-backed element or feature bounding box in source-image pixels; preserves its geometry kind."),
        ("canvas.set_element_shape", "Изменить форму рамок Canvas",
         "Switch existing elements between rect and ellipse, keeping their bounds, IDs and relations. "
         "Only unbound elements and full-image circular progress probes (optional lighting and Gaussian blur) are supported."),
        ("canvas.align_objects", "Выровнять объекты Canvas", "Align at least two geometry-backed elements or features to an explicit anchor in source-image pixels."),
        ("canvas.distribute_objects", "Распределить объекты Canvas", "Distribute at least three geometry-backed elements or features on one axis with nonnegative gaps."),
    )
    return tuple(ActionSpec(
        kind=kind, competence="canvas", adapter_key="canvas_geometry",
        title=QCoreApplication.translate("AgentCanvasGeometry", title),
        summary=summary + " First call canvas.inspect_objects in this turn and pass its revision as expected_revision. Preview requires user confirmation.",
        risk_level=ActionRiskLevel.MEDIUM, permission_required=True,
        input_schema=deepcopy(GEOMETRY_SCHEMAS[OPERATIONS[kind]]),
    ) for kind, title, summary in descriptions)


class CanvasGeometryAgentAdapter:
    key = "canvas_geometry"
    competence = "canvas"

    def __init__(self, canvas, *, element_commands):
        self.canvas = canvas
        self.commands = AgentGeometryService(canvas, element_commands)
        self.element_commands = element_commands

    def capture_turn_revision(self):
        return self.element_commands.capture_turn_revision()

    def require_turn_revision(self, revision):
        return self.element_commands.require_turn_revision(revision)

    def discard_preview_token(self, token: str) -> None:
        self.commands.discard(token)

    def preview(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        return self._dispatch(request, spec, apply=False)

    def apply(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        return self._dispatch(request, spec, apply=True)

    def _dispatch(self, request: ActionRequest, spec: ActionSpec, *, apply: bool) -> ActionResult:
        operation = OPERATIONS.get(spec.kind)
        if operation is None:
            return ActionResult.unsupported_action(kind=spec.kind, competence=spec.competence, adapter_key=self.key)
        try:
            if apply:
                output = self.commands.apply(request.preview_token, operation, request.input_payload)
                return ActionResult(status=ActionStatus.APPLIED, kind=spec.kind, competence=self.competence,
                                    message=QCoreApplication.translate("AgentCanvasGeometry", "Геометрия изменена."),
                                    output_payload=output)
            token, preview = self.commands.prepare(operation, request.input_payload)
            return ActionResult(status=ActionStatus.PREVIEW, kind=spec.kind, competence=self.competence,
                                message=QCoreApplication.translate("AgentCanvasGeometry", "Проверьте изменение геометрии и подтвердите действие. Связанные результаты обработки устареют и не будут пересчитаны."),
                                preview_payload=preview, preview_token=token, requires_confirmation=True)
        except ElementCommandError as exc:
            return ActionResult.blocked(kind=spec.kind, competence=self.competence,
                                        code=f"agent.canvas.{exc.code}",
                                        message=QCoreApplication.translate("AgentCanvasGeometry", "Изменение геометрии отклонено. Проверьте объекты и исходное изображение."),
                                        details={"reason": str(exc)})
        except (ValueError, RuntimeError, OverflowError):
            # The owner transaction has rolled back before surfacing an invalid
            # transform or failed commit. Keep the chat on its review boundary.
            return ActionResult.blocked(kind=spec.kind, competence=self.competence,
                                        code="agent.canvas.geometry_unavailable",
                                        message=QCoreApplication.translate("AgentCanvasGeometry", "Не удалось изменить геометрию. Проверьте источник и координаты объектов."))
