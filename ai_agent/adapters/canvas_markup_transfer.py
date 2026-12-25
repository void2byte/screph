"""Reviewed Agent/MCP tools that move Canvas markup between timeline frames.

The owner is ``MarkupFrameTransferService`` of the Selector: this adapter
only maps finite JSON to its plan/apply port. The preview is the complete
plan with its consequences; a dangerous case is a refusal with a code and the
objects that caused it, never a silent partial move.
"""

from __future__ import annotations

from copy import deepcopy

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication

from screen_selector.selector.application.element_commands import ElementCommandError
from screen_selector.selector.application.markup_frame_transfer import (
    MarkupFrameTransferService, TRANSFER_SCHEMAS,
)

from ..contracts import ActionRequest, ActionResult, ActionRiskLevel, ActionSpec, ActionStatus

ADAPTER_KEY = "canvas_markup_transfer"
OPERATIONS = {
    "canvas.transfer_markup": "transfer",
    "canvas.replace_markup_image": "replace",
}

_COMMON = (
    " The target is the timeline frame shown on Canvas: seek to it with capture.seek_frame, then "
    "call canvas.inspect_objects and pass its revision as expected_revision. Object IDs, names, "
    "relations and CV bindings are kept; geometry shifts by whole pixels dx/dy (default 0). "
    "The preview lists every consequence: objects with their new bounds, hierarchy pairs the move "
    "would split, relations that become cross-frame, CV bindings (re-pointed to the new image, "
    "their results stale, reference images kept and compared with the new pixels), feature crops "
    "to be cut again on Save, clip groups to review and what stays on the source frame. Refusals "
    "carry a code and the objects: transfer_out_of_bounds (pass partial=clip|fit|keep|delete and/or "
    "outside=fit|keep|delete, or another offset), transfer_splits_family (move the whole family or "
    "pass allow_family_split), transfer_same_frame, transfer_mixed_source_frames, "
    "transfer_target_not_timeline_frame. One project-history entry: a single Undo returns everything. "
    "The source frame is released for capture.remove_clips only when nothing remains on it."
)


def canvas_markup_transfer_specs() -> tuple[ActionSpec, ...]:
    # Literal contexts only: the extractor reads the context from the call, not from a wrapper.
    rows = (
        ("canvas.transfer_markup",
         QT_TRANSLATE_NOOP("AgentCanvasMarkupTransfer", "Перенести разметку на другой кадр"),
         "Move chosen elements and features from another timeline frame onto the shown frame. "
         "By default their descendants and owned features on the same source frame move too "
         "(include_descendants). All targets must belong to one source frame."),
        ("canvas.replace_markup_image",
         QT_TRANSLATE_NOOP("AgentCanvasMarkupTransfer", "Заменить изображение под разметкой"),
         "Keep the markup of timeline frame from_frame_index and put the shown image under it: "
         "every element and feature of that frame moves onto the shown frame (for the same screen "
         "captured again, or a crop of another frame: use dx/dy for the crop origin). Add the new "
         "image to the timeline first (capture.append_image_files or image_edit.commit_frame)."),
    )
    return tuple(ActionSpec(
        kind=kind, competence="canvas", adapter_key=ADAPTER_KEY,
        title=QCoreApplication.translate("AgentCanvasMarkupTransfer", title),
        summary=summary + _COMMON, risk_level=ActionRiskLevel.MEDIUM, permission_required=True,
        input_schema=deepcopy(TRANSFER_SCHEMAS[OPERATIONS[kind]]),
    ) for kind, title, summary in rows)


class CanvasMarkupTransferAgentAdapter:
    key = ADAPTER_KEY
    competence = "canvas"

    def __init__(self, canvas, *, element_commands) -> None:
        self.canvas = canvas
        self.commands = MarkupFrameTransferService(canvas, element_commands)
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
            return ActionResult.unsupported_action(kind=spec.kind, competence=spec.competence,
                                                   adapter_key=self.key)
        try:
            if apply:
                output = self.commands.apply(request.preview_token, operation, request.input_payload)
                return ActionResult(
                    status=ActionStatus.APPLIED, kind=spec.kind, competence=self.competence,
                    output_payload=output,
                    message=QCoreApplication.translate(
                        "AgentCanvasMarkupTransfer",
                        "Разметка перенесена: {count}. Номера объектов сохранены; результаты "
                        "обработки на новом кадре нужно пересчитать.").format(count=output["count"]))
            token, preview = self.commands.prepare(operation, request.input_payload)
            return ActionResult(
                status=ActionStatus.PREVIEW, kind=spec.kind, competence=self.competence,
                preview_payload=preview, preview_token=token, requires_confirmation=True,
                message=QCoreApplication.translate(
                    "AgentCanvasMarkupTransfer",
                    "Проверьте перенос разметки и его последствия: {count} объектов.").format(
                        count=preview["count"]))
        except ElementCommandError as exc:
            return ActionResult.blocked(
                kind=spec.kind, competence=self.competence, code="agent.canvas." + exc.code,
                message=markup_transfer_error_message(exc),
                details={"reason": str(exc), **getattr(exc, "details", {})})
        except (ValueError, RuntimeError, OverflowError) as exc:
            # The owner transaction has restored its snapshot before raising.
            return ActionResult.blocked(
                kind=spec.kind, competence=self.competence, code="agent.canvas.owner_rejected",
                message=QCoreApplication.translate(
                    "AgentCanvasMarkupTransfer",
                    "Selector отклонил перенос разметки. Состояние Canvas восстановлено."),
                details={"reason": str(exc)})


_ERROR_MESSAGES = {
    "transfer_out_of_bounds": QT_TRANSLATE_NOOP(
        "AgentCanvasMarkupTransfer",
        "Часть объектов не помещается на целевой кадр. Выберите, что с ними делать "
        "(partial, outside), или другое смещение."),
    "transfer_splits_family": QT_TRANSLATE_NOOP(
        "AgentCanvasMarkupTransfer",
        "Перенос разведёт родителя и потомка по разным кадрам. Перенесите семью целиком "
        "или явно разрешите разделение (allow_family_split)."),
    "transfer_same_frame": QT_TRANSLATE_NOOP(
        "AgentCanvasMarkupTransfer", "Объекты уже относятся к показанному кадру."),
    "transfer_mixed_source_frames": QT_TRANSLATE_NOOP(
        "AgentCanvasMarkupTransfer",
        "Выбранные объекты относятся к разным кадрам. Переносите объекты одного кадра за команду."),
    "transfer_target_not_timeline_frame": QT_TRANSLATE_NOOP(
        "AgentCanvasMarkupTransfer",
        "На Canvas показан не кадр таймлайна. Сначала перейдите на целевой кадр."),
    "transfer_target_not_published": QT_TRANSLATE_NOOP(
        "AgentCanvasMarkupTransfer",
        "У показанного кадра ещё нет идентичности изображения. Повторите после публикации кадра."),
    "transfer_source_frame_empty": QT_TRANSLATE_NOOP(
        "AgentCanvasMarkupTransfer", "На исходном кадре нет разметки."),
    "transfer_frame_out_of_range": QT_TRANSLATE_NOOP(
        "AgentCanvasMarkupTransfer", "Номер исходного кадра за пределами таймлайна."),
    "transfer_capture_unavailable": QT_TRANSLATE_NOOP(
        "AgentCanvasMarkupTransfer", "Таймлайн Capture недоступен."),
    "too_many_targets": QT_TRANSLATE_NOOP(
        "AgentCanvasMarkupTransfer", "Перенос поддерживает до 2000 объектов за команду."),
    "no_change": QT_TRANSLATE_NOOP(
        "AgentCanvasMarkupTransfer", "Ни один объект не перейдёт на целевой кадр."),
    "missing_subject": QT_TRANSLATE_NOOP(
        "AgentCanvasMarkupTransfer", "Объекта с таким номером или ключом нет в открытом проекте: он удалён или относится к другому проекту. Прочитайте Canvas заново."),
    "ambiguous_subject": QT_TRANSLATE_NOOP(
        "AgentCanvasMarkupTransfer", "Один ключ принадлежит нескольким объектам. Укажите номер объекта."),
    "stale_query": QT_TRANSLATE_NOOP(
        "AgentCanvasMarkupTransfer",
        "Проект изменился после чтения. Прочитайте Canvas и подготовьте перенос заново."),
    "preview_expired": QT_TRANSLATE_NOOP(
        "AgentCanvasMarkupTransfer", "Подготовьте перенос заново перед применением."),
    "preview_mismatch": QT_TRANSLATE_NOOP(
        "AgentCanvasMarkupTransfer",
        "Параметры переноса изменились после просмотра. Подготовьте его заново."),
    "busy": QT_TRANSLATE_NOOP("AgentCanvasMarkupTransfer", "Другой перенос разметки ещё выполняется."),
    "history_unavailable": QT_TRANSLATE_NOOP(
        "AgentCanvasMarkupTransfer", "История проекта недоступна. Перенос не подготовлен."),
    "source_unavailable": QT_TRANSLATE_NOOP("AgentCanvasMarkupTransfer", "На Canvas нет изображения."),
    "invalid_arguments": QT_TRANSLATE_NOOP(
        "AgentCanvasMarkupTransfer", "Некорректные параметры переноса разметки."),
    "postcondition_failed": QT_TRANSLATE_NOOP(
        "AgentCanvasMarkupTransfer", "Selector перенёс не все объекты плана. Изменение отменено."),
}
_ERROR_FALLBACK = QT_TRANSLATE_NOOP(
    "AgentCanvasMarkupTransfer", "Не удалось подготовить или применить перенос разметки.")


def markup_transfer_error_message(error: ElementCommandError) -> str:
    return QCoreApplication.translate(
        "AgentCanvasMarkupTransfer", _ERROR_MESSAGES.get(error.code) or _ERROR_FALLBACK)
