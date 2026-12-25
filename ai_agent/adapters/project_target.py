"""Finite Agent access to the active Selector's project-target owner."""
from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP

from ai_agent.contracts import ActionSpec, ActionResult, ActionRiskLevel, ActionStatus
from .platform_action_previews import PlatformActionPreviewOwner


def project_target_specs():
    read_schema = {"type": "object", "additionalProperties": False, "properties": {}}
    selection_schema = {"type": "object", "additionalProperties": False,
        "required": ["platform_id"], "properties": {
            "platform_id": {"type": "string", "pattern": "^[a-z][a-z0-9_.-]{0,127}$"},
            "custom_name": {"type": "string", "maxLength": 120},
            "custom_instructions": {"type": "string", "maxLength": 8000}}}
    select_schema = {"type": "object", "additionalProperties": False,
        "required": ["project_id", "mode", "context", "expected_revision", "selection"],
        "properties": {"project_id": {"type": "string", "minLength": 1},
            "mode": {"type": "string", "minLength": 1}, "context": {"type": "string", "minLength": 1},
            "expected_revision": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
            "selection": selection_schema}}
    result = []
    for suffix, title, summary in (
        ("current", QT_TRANSLATE_NOOP("AgentProjectTarget", "Прочитать целевую платформу проекта"), "Read exact project/mode/context identity, selection and revision. Unavailable selections are retained."),
        ("catalog", QT_TRANSLATE_NOOP("AgentProjectTarget", "Прочитать каталог целевых платформ"), "Read the finite installed target catalog for the active context and the same identity/revision. Custom selection requires a name."),
        ("select", QT_TRANSLATE_NOOP("AgentProjectTarget", "Выбрать целевую платформу проекта"), "Review a target selection for the exact identity/revision read from project.target.current or catalog. Changes project intent only; does not switch ProgramMode, install SDKs, launch Code or execute equipment."),
    ):
        mutation = suffix == "select"
        result.append(ActionSpec(kind="project.target." + suffix, competence="project_data", adapter_key="project_target",
            title=QCoreApplication.translate("AgentProjectTarget", title), summary=summary,
            risk_level=ActionRiskLevel.MEDIUM if mutation else ActionRiskLevel.READ_ONLY,
            permission_required=mutation, can_apply_directly=not mutation,
            input_schema=select_schema if mutation else read_schema))
    return tuple(result)


class ProjectTargetAgentAdapter(PlatformActionPreviewOwner):
    key = "project_target"
    competence = "project_data"

    def __init__(self, *, panel=None, canvas_controller=None):
        self.panel = panel
        self.canvas_controller = canvas_controller
        self._init_action_previews()

    def _service(self):
        # Only the attached panel is authoritative. Never discover another window
        # or reuse an extension's capability/lease for a model action.
        from mode_plugins.project_target import ProjectTargetService
        if self.panel is None or self.canvas_controller is None:
            raise ValueError("project_target_owner_unavailable")
        def guard():
            window = getattr(self.panel, "mw", None)
            handler = getattr(window, "action_handler", None)
            if window is None or handler is None or handler.main_window_ref is not window:
                raise ValueError("project_target_owner_unavailable")
            if (window.canvas_controller is not self.canvas_controller or
                    getattr(window, "cv_panel_widget", self.panel) is not self.panel):
                raise ValueError("project_target_owner_replaced")
        return ProjectTargetService(self.panel, guard=guard)

    def _preview_scope(self, request, spec):
        service = self._service()
        return {"snapshot": service.snapshot(), "panel": id(self.panel),
                "manager": id(service.manager), "handler": id(service.handler),
                "canvas": id(service.handler.main_window_ref.canvas_controller)}

    @staticmethod
    def _checked_selection(request, service):
        args = dict(request.input_payload)
        snapshot = service.snapshot()
        if any(args.get(key) != snapshot[key] for key in ("project_id", "mode", "context")):
            raise ValueError("project_target_identity_changed")
        if args.get("expected_revision") != snapshot["revision"]:
            raise ValueError("project_target_revision_changed")
        description = service.describe_selection(args.get("selection"))
        return snapshot, description

    def _preview_action(self, request, spec):
        return self._dispatch(request, spec, preview=True)

    def _apply_action(self, request, spec):
        return self._dispatch(request, spec, preview=False)

    def _dispatch(self, request, spec, *, preview):
        try:
            service = self._service()
            if spec.kind in {"project.target.current", "project.target.catalog"}:
                snapshot = service.snapshot()
                output = {key: snapshot[key] for key in ("project_id", "mode", "context", "revision", "selection")}
                if spec.kind == "project.target.catalog":
                    output.update(platforms=snapshot["catalog"], custom_supported=True)
                else:
                    try:
                        output.update(target=service.describe(), available=True)
                    except ValueError as exc:
                        output.update(target=None, available=False, reason=str(exc))
                return ActionResult(status=ActionStatus.APPLIED, kind=spec.kind, competence=spec.competence, output_payload=output)
            if spec.kind != "project.target.select":
                return ActionResult.not_implemented(kind=spec.kind, competence=spec.competence, adapter_key=self.key)
            before, description = self._checked_selection(request, service)
        except (ValueError, RuntimeError, AttributeError) as exc:
            return ActionResult.blocked(kind=spec.kind, competence=spec.competence,
                code="agent.project_target_unavailable_or_stale",
                message=QCoreApplication.translate("AgentProjectTarget", "Целевая платформа недоступна или состояние проекта изменилось. Прочитайте текущую цель повторно."),
                details={"reason": str(exc)})
        if preview:
            return ActionResult(status=ActionStatus.PREVIEW, kind=spec.kind, competence=spec.competence,
                preview_payload={"project_id": before["project_id"], "mode": before["mode"],
                    "context": before["context"], "revision": before["revision"],
                    "current_selection": before["selection"], "selected_target": description}, requires_confirmation=True)
        # The common preview owner handles any exception after this effect as an
        # unknown execution outcome and consumes the token, preventing retries.
        selected = service.select(dict(request.input_payload["selection"]))
        after = service.snapshot()
        return ActionResult(status=ActionStatus.APPLIED, kind=spec.kind, competence=spec.competence,
            output_payload={"selection_receipt": {"project_id": before["project_id"],
                "mode": before["mode"], "context": before["context"],
                "before_revision": before["revision"], "revision": after["revision"],
                "target": selected, "selection": after["selection"],
                "changed": before["state"] != after["state"]}, "execution_started": False})
