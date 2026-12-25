"""Finite actions for one owner-issued ROI lease; no active-panel fallback."""
from copy import deepcopy
from uuid import uuid4
from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP
from ai_agent.contracts import ActionSpec, ActionRiskLevel, ActionResult, ActionStatus

ROI_ACTIONS = frozenset({"cv.roi.describe", "cv.roi.propose", "cv.roi.status", "cv.roi.cancel"})


def roi_specs():
    describe = {"type": "object", "properties": {
        "method": {"type": "string", "minLength": 1, "maxLength": 128}},
        "additionalProperties": False}
    job = {"type": "object", "properties": {"job_id": {"type": "string", "maxLength": 64}},
           "required": ["job_id"], "additionalProperties": False}
    proposal = {"type": "object", "properties": {"method": {"type": "string", "maxLength": 128},
        "params": {"type": "object"}}, "required": ["method", "params"], "additionalProperties": False}
    rows = (
        ("describe", QT_TRANSLATE_NOOP("CVROIChat", "Обработка исходной рамки"), "Without method, read the frozen ROI, current parameters and complete operation index. Then pass one exact method name to read only its full parameter schema before proposing. The chat stays bound to this ROI when Canvas selection changes.", describe, False),
        ("propose", QT_TRANSLATE_NOOP("CVROIChat", "Применить обработку к исходной рамке"), "Propose one supported operation and exact parameters from describe(method). After owner review/approval this runs fresh local CV and saves only to the original ROI. No second model call. A processing receipt is not completion; host awaits status.", proposal, True),
        ("status", QT_TRANSLATE_NOOP("CVROIChat", "Результат обработки исходной рамки"), "Read the current owned job. Only completed with accepted publication proves success.", job, False),
        ("cancel", QT_TRANSLATE_NOOP("CVROIChat", "Остановить обработку исходной рамки"), "Cancel only this chat's current ROI job.", job, True),
    )
    return tuple(ActionSpec(kind="cv.roi." + name, competence="cv", adapter_key="cv_roi",
        title=QCoreApplication.translate("CVROIChat", title), summary=description, input_schema=schema,
        risk_level=ActionRiskLevel.MEDIUM if mutation else ActionRiskLevel.READ_ONLY,
        permission_required=mutation) for name, title, description, schema, mutation in rows)


class CVROIChatAdapter:
    def __init__(self, target):
        self.target = target
        self.request_id = ""
        self._previews = {}

    def begin_turn(self):
        if self.request_id:
            self.target.cancel(self.request_id)
        self._previews.clear()
        self.request_id = self.target.begin_turn()

    def capture_turn_revision(self):
        self.target.validate()
        return self.request_id

    def require_turn_revision(self, revision):
        if not revision or revision != self.request_id:
            raise ValueError("agent.cv.roi_turn_expired")
        self.target.validate()

    def discard_preview_token(self, token):
        self._previews.pop(token, None)
        self.target.discard(token)

    def cancel_owned_job(self, job_id):
        if job_id == self.request_id:
            self.target.cancel(job_id)

    def preview(self, request, spec):
        return self._run(request, spec, False)

    def apply(self, request, spec):
        return self._run(request, spec, True)

    def _run(self, request, spec, applying):
        try:
            self.require_turn_revision(self.request_id)
            args = dict(request.input_payload)
            if spec.kind == "cv.roi.describe":
                payload = (self.target.describe(self.request_id, method=args["method"])
                           if "method" in args else self.target.describe(self.request_id))
            elif spec.kind == "cv.roi.status":
                if args["job_id"] != self.request_id:
                    raise ValueError("agent.cv.foreign_roi_job")
                payload = self.target.status(self.request_id)
            elif not applying:
                if spec.kind == "cv.roi.propose":
                    token, payload = self.target.prepare(self.request_id, args["method"], args["params"])
                else:
                    if args["job_id"] != self.request_id:
                        raise ValueError("agent.cv.foreign_roi_job")
                    token, payload = uuid4().hex, self.target.status(self.request_id)
                self._previews[token] = (spec.kind, deepcopy(args), self.request_id)
                return ActionResult(status=ActionStatus.PREVIEW, kind=spec.kind, competence="cv",
                    preview_payload=payload, preview_token=token, requires_confirmation=True)
            else:
                if self._previews.pop(request.preview_token, None) != (spec.kind, args, self.request_id):
                    raise ValueError("agent.cv.roi_preview_expired")
                if spec.kind == "cv.roi.propose":
                    payload = self.target.apply(request.preview_token)
                else:
                    self.target.cancel(self.request_id)
                    payload = self.target.status(self.request_id)
            return ActionResult(status=ActionStatus.APPLIED, kind=spec.kind, competence="cv", output_payload=payload)
        except (ValueError, RuntimeError, KeyError) as exc:
            return ActionResult.blocked(kind=spec.kind, competence="cv", code="agent.cv.roi_unavailable",
                message=QCoreApplication.translate("CVROIChat", "Исходная рамка или предложение обработки больше недоступны."),
                details={"reason": str(exc)})
