"""Agent front door for reviewed, source-bound Canvas feature commands."""

from __future__ import annotations

from copy import deepcopy

from PySide6.QtCore import QCoreApplication

from screen_selector.selector.application.agent_features import (
    CanvasFeatureCommandService, FEATURE_INPUT_SCHEMA, REFRESH_INPUT_SCHEMA, UPDATE_INPUT_SCHEMA,
)
from screen_selector.selector.application.element_commands import ElementCommandError

from ..contracts import ActionResult, ActionRiskLevel, ActionSpec, ActionStatus
from .selector_commands import element_command_error_message


def canvas_feature_specs() -> tuple[ActionSpec, ...]:
    return (
        ActionSpec(kind="canvas.describe_feature_tools", competence="canvas", adapter_key="canvas_features",
                   title=QCoreApplication.translate("AgentCanvasFeatures", "Правила признаков Canvas"),
                   summary="Read active Selector feature capabilities, source coordinate rules and supported feature kinds.",
                   input_schema={"type": "object", "additionalProperties": False, "properties": {}}),
        ActionSpec(kind="canvas.inspect_features", competence="canvas", adapter_key="canvas_features",
                   title=QCoreApplication.translate("AgentCanvasFeatures", "Прочитать признаки Canvas"),
                   summary="Inspect bounded feature names, source geometry, color and sampling values. No image pixels or artifact paths. Use revision from canvas.inspect_objects for edits.",
                   input_schema={"type": "object", "additionalProperties": False,
                                 "properties": {"offset": {"type": "integer", "minimum": 0},
                                                "expected_revision": {"type": "string", "pattern": "^[a-f0-9]{64}$"}}}),
        ActionSpec(kind="canvas.inspect_feature_assets", competence="canvas", adapter_key="canvas_features",
                   title=QCoreApplication.translate("AgentCanvasFeatures", "Проверить файлы признаков Canvas"),
                   summary="List saved feature asset roles, stale flags, source affinity and frame placement. Metadata only.",
                   input_schema={"type": "object", "additionalProperties": False,
                                 "properties": {"offset": {"type": "integer", "minimum": 0},
                                                "expected_revision": {"type": "string", "pattern": "^[a-f0-9]{64}$"}}}),
        ActionSpec(kind="canvas.refresh_feature_assets", competence="canvas", adapter_key="canvas_features",
                   title=QCoreApplication.translate("AgentCanvasFeatures", "Пересохранить файлы признака Canvas"),
                   summary="Rewrite crop, mask and preview for one existing feature on the explicitly attached current frame. "
                           "Requires a saved project and current Canvas revision. Review before apply, then save separately.",
                   risk_level=ActionRiskLevel.MEDIUM, permission_required=True,
                   input_schema=deepcopy(REFRESH_INPUT_SCHEMA)),
        ActionSpec(kind="canvas.create_feature", competence="canvas", adapter_key="canvas_features",
                   title=QCoreApplication.translate("AgentCanvasFeatures", "Создать признак Canvas"),
                   summary="Prepare a pixel color, region, sampled region grid, or saved pattern crop from the explicitly attached image in original source pixels. Pattern creation requires a saved project. Use revision from canvas.inspect_objects. Await confirmation.",
                   risk_level=ActionRiskLevel.MEDIUM, permission_required=True,
                   input_schema=deepcopy(FEATURE_INPUT_SCHEMA)),
        ActionSpec(kind="canvas.update_feature", competence="canvas", adapter_key="canvas_features",
                   title=QCoreApplication.translate("AgentCanvasFeatures", "Изменить признак Canvas"),
                   summary="Prepare a feature name, description or target point edit. Target point stays inside existing region geometry. Use revision from canvas.inspect_objects. Await confirmation.",
                   risk_level=ActionRiskLevel.MEDIUM, permission_required=True,
                   input_schema=deepcopy(UPDATE_INPUT_SCHEMA)),
    )


class CanvasFeaturesAgentAdapter:
    key = "canvas_features"
    competence = "canvas"

    def __init__(self, canvas, *, element_commands, frames, check_policy):
        self.commands = CanvasFeatureCommandService(canvas, frames=frames, element_commands=element_commands)
        self.element_commands = element_commands
        self.check_policy = check_policy

    def preview(self, request, spec):
        return self._run(request, spec, apply=False)

    def apply(self, request, spec):
        return self._run(request, spec, apply=True)

    def discard_preview_token(self, token):
        self.commands.discard(token)

    def capture_turn_revision(self):
        return self.element_commands.capture_turn_revision()

    def require_turn_revision(self, revision):
        self.element_commands.require_turn_revision(revision)

    def _run(self, request, spec, *, apply):
        try:
            arguments = dict(request.input_payload)
            if spec.kind == "canvas.describe_feature_tools":
                return ActionResult(status=ActionStatus.APPLIED, kind=spec.kind,
                                    competence=self.competence, output_payload=self.commands.describe())
            if spec.kind in {"canvas.inspect_features", "canvas.inspect_feature_assets"}:
                assets = spec.kind == "canvas.inspect_feature_assets"
                return ActionResult(status=ActionStatus.APPLIED, kind=spec.kind, competence=self.competence,
                                    output_payload=self.commands.inspect(arguments, assets=assets))
            command = {"canvas.create_feature": "create", "canvas.update_feature": "update",
                       "canvas.refresh_feature_assets": "refresh"}.get(spec.kind)
            if not command:
                return ActionResult.unsupported_action(kind=spec.kind, competence=spec.competence,
                                                       adapter_key=self.key)
            if command in {"create", "refresh"}:
                self.check_policy()
            if apply:
                output = self.commands.apply(request.preview_token, command, arguments)
                return ActionResult(status=ActionStatus.APPLIED, kind=spec.kind, competence=self.competence,
                                    output_payload=output,
                                    message=QCoreApplication.translate("AgentCanvasFeatures", "Признак Canvas изменён и проверен."))
            token, preview = self.commands.prepare(command, arguments)
            return ActionResult(status=ActionStatus.PREVIEW, kind=spec.kind, competence=self.competence,
                                preview_payload=preview, preview_token=token, requires_confirmation=True,
                                message=QCoreApplication.translate("AgentCanvasFeatures", "Проверьте признак и параметры перед применением."))
        except ElementCommandError as exc:
            return ActionResult.blocked(kind=spec.kind, competence=self.competence,
                                        code="agent.canvas." + exc.code,
                                        message=_feature_error_message(exc), details={"reason": str(exc)})
        except (ValueError, RuntimeError) as exc:
            return ActionResult.blocked(kind=spec.kind, competence=self.competence,
                                        code="agent.canvas.feature_unavailable",
                                        message=QCoreApplication.translate("AgentCanvasFeatures", "Не удалось подготовить или применить признак Canvas."),
                                        details={"reason": str(exc)})


def _feature_error_message(error: ElementCommandError) -> str:
    messages = {
        "saved_project_required": QCoreApplication.translate(
            "AgentCanvasFeatures", "Сначала сохраните проект, затем создайте шаблонный признак."
        ),
        "pattern_assets_disabled": QCoreApplication.translate(
            "AgentCanvasFeatures", "В профиле сохранения выключены файлы признаков. Включите их перед созданием шаблона."
        ),
        "capability_denied": QCoreApplication.translate(
            "AgentCanvasFeatures", "Операция с признаком недоступна в текущем режиме Selector."
        ),
        "invalid_geometry": QCoreApplication.translate(
            "AgentCanvasFeatures", "Точка или область признака выходит за допустимые границы."
        ),
        "source_unavailable": QCoreApplication.translate(
            "AgentCanvasFeatures", "Приложенный кадр изменился. Прикрепите его заново."
        ),
    }
    return messages.get(error.code) or element_command_error_message(error)
