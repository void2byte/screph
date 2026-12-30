"""Finite, reviewed navigation of the canonical Selector project history."""

from copy import deepcopy

from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP

from screen_selector.selector.application.element_commands import ElementCommandError

from ..contracts import ActionResult, ActionRiskLevel, ActionSpec, ActionStatus
from .canvas_history_state import (
    CanvasHistoryOutcomeError, CanvasHistoryState, INSPECT_HISTORY_SCHEMA, MOVE_HISTORY_SCHEMA,
)


def canvas_history_specs() -> tuple[ActionSpec, ...]:
    return (ActionSpec(
        kind="canvas.inspect_history", competence="canvas", adapter_key="canvas_history",
        title=QCoreApplication.translate("AgentCanvasHistory", "Прочитать историю проекта"),
        summary="Inspect the canonical project history independently of focus and local panel histories. "
                "Read exact undo_entry_id/redo_entry_id and history_ref/revision before proposing one step. "
                "authors tells who made a change: person, agent with its name, or program (a calculation which "
                "began by itself). Do not undo a change of the person or of another agent without being asked. "
                "Further pages require expected_revision. This does not undo or redo anything.",
        input_schema=deepcopy(INSPECT_HISTORY_SCHEMA)), *tuple(ActionSpec(
            kind=f"canvas.{direction}", competence="canvas", adapter_key="canvas_history",
            title=QCoreApplication.translate("AgentCanvasHistory", title),
            summary="Prepare exactly one inspected canonical project history step. "
                    "Pass history_ref, expected_revision and the corresponding undo_entry_id or redo_entry_id "
                    "from canvas.inspect_history. Requires explicit review; a preview is not an executed move. "
                    "Does not affect native text Undo or local CV/Capture histories.",
            risk_level=ActionRiskLevel.DESTRUCTIVE, permission_required=True,
            input_schema=deepcopy(MOVE_HISTORY_SCHEMA))
        for direction, title in (("undo", QT_TRANSLATE_NOOP(
            "AgentCanvasHistory",
            "Отменить шаг проекта",
        )), ("redo", QT_TRANSLATE_NOOP(
            "AgentCanvasHistory",
            "Повторить шаг проекта",
        )))))


class CanvasHistoryAgentAdapter:
    key = "canvas_history"
    competence = "canvas"

    def __init__(self, canvas, *, element_commands):
        self.canvas = canvas
        self.element_commands = element_commands
        self.history = CanvasHistoryState(canvas, element_commands)

    def capture_turn_revision(self):
        return self.element_commands.capture_turn_revision()

    def require_turn_revision(self, revision):
        self.element_commands.require_turn_revision(revision)

    def discard_preview_token(self, token):
        self.history.discard(token)

    def preview(self, request, spec):
        return self._dispatch(request, spec, apply=False)

    def apply(self, request, spec):
        return self._dispatch(request, spec, apply=True)

    def _dispatch(self, request, spec, *, apply):
        try:
            if spec.kind == "canvas.inspect_history":
                output = self.history.inspect(dict(request.input_payload))
                return ActionResult(status=ActionStatus.APPLIED if apply else ActionStatus.PREVIEW,
                    kind=spec.kind, competence=self.competence, output_payload=output,
                    message=QCoreApplication.translate("AgentCanvasHistory", "История проекта прочитана."))
            if spec.kind not in {"canvas.undo", "canvas.redo"}:
                return ActionResult.unsupported_action(kind=spec.kind, competence=self.competence, adapter_key=self.key)
            direction = spec.kind.removeprefix("canvas.")
            if apply:
                output = self.history.apply(request.preview_token, direction, dict(request.input_payload))
                return ActionResult(status=ActionStatus.APPLIED, kind=spec.kind, competence=self.competence,
                    output_payload=output,
                    message=QCoreApplication.translate("AgentCanvasHistory", "Переход истории проекта выполнен."))
            token, payload = self.history.prepare(direction, dict(request.input_payload))
            return ActionResult(status=ActionStatus.PREVIEW, kind=spec.kind, competence=self.competence,
                preview_payload=payload, preview_token=token, requires_confirmation=True,
                message=QCoreApplication.translate("AgentCanvasHistory", "Проверьте шаг истории проекта и подтвердите переход."))
        except CanvasHistoryOutcomeError as exc:
            return ActionResult.failed(kind=spec.kind, competence=self.competence,
                code=f"agent.canvas.{exc.code}", details=exc.details,
                message=QCoreApplication.translate("AgentCanvasHistory",
                    "Не удалось получить полный результат перехода истории. Повторять действие автоматически нельзя; проверьте состояние проекта."))
        except ElementCommandError as exc:
            return ActionResult.blocked(kind=spec.kind, competence=self.competence,
                code=f"agent.canvas.{exc.code}", details={"reason": str(exc)},
                message=QCoreApplication.translate("AgentCanvasHistory", "Переход истории недоступен. Заново прочитайте историю проекта и подготовьте действие."))
        except (ValueError, RuntimeError, AttributeError, TypeError):
            return ActionResult.blocked(kind=spec.kind, competence=self.competence,
                code="agent.canvas.history_unavailable",
                message=QCoreApplication.translate("AgentCanvasHistory", "История проекта недоступна или её владелец изменился."))
