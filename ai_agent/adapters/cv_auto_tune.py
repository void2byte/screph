"""Finite agent commands for the ROI panel's existing AutoTuner."""

from uuid import uuid4

from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP

from ..contracts import ActionSpec, ActionRiskLevel, ActionResult, ActionStatus
from ..settings_access import AIAgentSettingsAccess, agent_refusal, agent_refusal_text


def auto_tune_specs():
    empty = {"type": "object", "properties": {}, "additionalProperties": False}
    job = {"type": "string", "pattern": "^[a-f0-9]{32}$"}
    rows = (
        (
            "cv.describe_auto_tune",
            QT_TRANSLATE_NOOP("AgentCVAutoTune", "Объяснить автоподбор обработки"),
            "Read the ROI panel's existing AutoTuner engine, current CV profile/model, method, parameters and exact revision. No image is sent. Use this before cv.start_auto_tune.",
            empty,
            False,
        ),
        (
            "cv.start_auto_tune",
            QT_TRANSLATE_NOOP("AgentCVAutoTune", "Запустить автоподбор"),
            "Start the existing ROI AutoTuner with the configured CV model or explicit local heuristic setting. Confirmation sends frozen ROI pixels and configured image context to the CV model. It returns a job ID, not a completed recommendation. Read cv.auto_tune_job_status later; do not poll repeatedly in a tight loop.",
            {
                "type": "object",
                "additionalProperties": False,
                "required": ["expected_revision", "operation"],
                "properties": {
                    "expected_revision": {
                        "type": "string",
                        "pattern": "^[a-f0-9]{64}$",
                    },
                    "operation": {"enum": ["parameters", "method_and_parameters"]},
                    "user_goal": {"type": "string", "maxLength": 4000},
                },
            },
            True,
        ),
        (
            "cv.auto_tune_job_status",
            QT_TRANSLATE_NOOP("AgentCVAutoTune", "Показать состояние автоподбора"),
            "Read progress and the structured AutoTuner recommendation. Reviewing requires a separate cv.apply_auto_tune_result action. Processing means the existing CV runtime is still running. Only completed confirms a successful CV result.",
            {
                "type": "object",
                "additionalProperties": False,
                "required": ["job_id"],
                "properties": {"job_id": job},
            },
            False,
        ),
        (
            "cv.apply_auto_tune_result",
            QT_TRANSLATE_NOOP("AgentCVAutoTune", "Применить подобранные настройки"),
            "Preview and confirm the exact stored AutoTuner recommendation for the same ROI, editor and CV configuration. run_processing=false only changes verified method parameters; true also starts the normal CV processing pipeline, whose status must be checked separately. This action does not create canonical markup or dataset labels.",
            {
                "type": "object",
                "additionalProperties": False,
                "required": ["job_id", "run_processing"],
                "properties": {"job_id": job, "run_processing": {"type": "boolean"}},
            },
            True,
        ),
        (
            "cv.cancel_auto_tune",
            QT_TRANSLATE_NOOP("AgentCVAutoTune", "Остановить задание автоподбора"),
            "Cancel this panel's specified agent AutoTuner job or its CV processing request. It cannot cancel unrelated work or change accepted markup.",
            {
                "type": "object",
                "additionalProperties": False,
                "required": ["job_id"],
                "properties": {"job_id": job},
            },
            True,
        ),
    )
    return tuple(
        ActionSpec(
            kind=kind,
            competence="cv",
            adapter_key="cv_auto_tune",
            title=QCoreApplication.translate("AgentCVAutoTune", title),
            summary=summary,
            input_schema=schema,
            risk_level=(
                ActionRiskLevel.MEDIUM if mutation else ActionRiskLevel.READ_ONLY
            ),
            permission_required=mutation,
            needs_screph_agent=kind == "cv.start_auto_tune",
        )
        for kind, title, summary, schema, mutation in rows
    )


class CVAutoTuneAgentAdapter:
    key = "cv_auto_tune"

    def __init__(self, panel):
        self.panel = panel
        self._cancel_preview = None

    @property
    def available(self):
        return getattr(self.panel, "auto_tune_tasks", None) is not None

    def _authorize(self):
        access = AIAgentSettingsAccess(
            getattr(self.panel.mw, "settings_manager", None)
        )
        settings = access.load()
        if code := agent_refusal(settings):
            raise ValueError(agent_refusal_text(code))
        if not access.competence_enabled("cv"):
            raise ValueError("Enable the agent CV competence first")
        if not settings.allow_images or settings.context_payload_mode not in {
            "text_with_images",
            "selected_full_context",
        }:
            raise ValueError("Allow image context for agent CV tasks first")

    def preview(self, request, spec):
        return self._run(request, spec, apply=False)

    def apply(self, request, spec):
        return self._run(request, spec, apply=True)

    def discard_preview_token(self, token):
        if self.available:
            self.panel.auto_tune_tasks.discard(token)
        if self._cancel_preview and self._cancel_preview[0] == token:
            self._cancel_preview = None

    def _run(self, request, spec, *, apply):
        try:
            if not self.available:
                raise ValueError("ROI AutoTuner is unavailable")
            owner = self.panel.auto_tune_tasks
            arguments = dict(request.input_payload)
            if spec.kind == "cv.describe_auto_tune":
                output = owner.describe()
            elif spec.kind == "cv.auto_tune_job_status":
                output = owner.status(arguments["job_id"])
            elif not apply:
                if spec.kind == "cv.start_auto_tune":
                    token, output = owner.prepare(arguments, authorize=self._authorize)
                elif spec.kind == "cv.apply_auto_tune_result":
                    token, output = owner.prepare_apply(arguments)
                else:
                    output = owner.status(arguments["job_id"])
                    token = uuid4().hex
                    self._cancel_preview = (token, arguments)
                return ActionResult(
                    status=ActionStatus.PREVIEW,
                    kind=spec.kind,
                    competence=spec.competence,
                    preview_payload=output,
                    preview_token=token,
                    requires_confirmation=True,
                    message=QCoreApplication.translate(
                        "AgentCVAutoTune",
                        "Подготовлено действие ROI. Проверьте входные данные и подтвердите запуск или применение.",
                    ),
                )
            elif spec.kind == "cv.start_auto_tune":
                output = owner.start(request.preview_token, arguments)
            elif spec.kind == "cv.apply_auto_tune_result":
                output = owner.apply(request.preview_token, arguments)
            else:
                prepared, self._cancel_preview = self._cancel_preview, None
                if prepared != (request.preview_token, arguments):
                    raise ValueError("CV cancellation preview expired")
                owner.cancel(arguments["job_id"])
                output = owner.status(arguments["job_id"])
            return ActionResult(
                status=ActionStatus.APPLIED,
                kind=spec.kind,
                competence=spec.competence,
                output_payload=output,
            )
        except (ValueError, RuntimeError, KeyError) as error:
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.cv.auto_tune_task_unavailable",
                message=QCoreApplication.translate(
                    "AgentCVAutoTune",
                    "Действие ROI недоступно. Проверьте источник, CV-модель и состояние задания.",
                ),
                details={"reason": str(error)},
            )
