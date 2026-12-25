"""One finite practice proposal through the existing CV approval boundary."""
from PySide6.QtCore import QCoreApplication

from ..contracts import ActionResult, ActionStatus


def practice_context(panel, guide_id=None):
    describe = getattr(panel, "cv_practice_context", None)
    return describe(guide_id) if callable(describe) else {}


def open_practice(panel, previews, request, spec, status):
    current = practice_context(panel, request.input_payload.get("guide_id"))
    if not current.get("available") or request.input_payload.get("guide_id") != current.get("guide_id"):
        return ActionResult.blocked(
            kind=spec.kind, competence=spec.competence, code="agent.cv.practice_unavailable",
            message=QCoreApplication.translate("AgentCVPractice", "Это упражнение недоступно в текущей панели компьютерного зрения."))
    payload, error, token = previews.resolve(
        request, spec, status, lambda: ({"practice": current}, None), owner=panel)
    if error is not None:
        return error
    if status == ActionStatus.PREVIEW:
        return ActionResult(
            kind=spec.kind, competence=spec.competence, status=status,
            message=QCoreApplication.translate("AgentCVPractice", "Открыть упражнение «{title}»? Учебный кадр открывается отдельно; разметку и параметры вы меняете сами.").format(title=current["title"]),
            preview_payload=payload, preview_token=token, requires_confirmation=True)
    if (payload["practice"]["context_revision"] != current["context_revision"]
            or payload["practice"]["revision"] != current["revision"]):
        return ActionResult.blocked(
            kind=spec.kind, competence=spec.competence, code="agent.cv.practice_context_changed",
            message=QCoreApplication.translate("AgentCVPractice", "Рабочий контекст изменился. Предложите упражнение заново."))
    if not panel.open_cv_practice(current["guide_id"]):
        return ActionResult.blocked(
            kind=spec.kind, competence=spec.competence, code="agent.cv.practice_unavailable",
            message=QCoreApplication.translate("AgentCVPractice", "Это упражнение недоступно в текущей панели компьютерного зрения."))
    return ActionResult(
        kind=spec.kind, competence=spec.competence, status=status,
        message=QCoreApplication.translate("AgentCVPractice", "Упражнение открыто. Выполнение его условий ещё не подтверждено."),
        output_payload={"practice": practice_context(panel, current["guide_id"]), "opened": True})
