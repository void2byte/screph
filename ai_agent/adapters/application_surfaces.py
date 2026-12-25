"""Finite window navigation over explicitly registered application owners."""
from __future__ import annotations

from ai_agent.contracts import ActionResult, ActionRiskLevel, ActionSpec, ActionStatus
from PySide6.QtCore import QCoreApplication
from .action_previews import ActionPreviews


def application_surface_specs():
    return (
        ActionSpec(
            kind="application.list_surfaces", competence="application", adapter_key="application_surfaces",
            title=QCoreApplication.translate("ApplicationSurfacesAgentAdapter", "Доступные окна программы"),
            summary="Discover explicitly connected windows. Window navigation does not execute their domain actions.",
            input_schema={"type": "object", "properties": {}, "additionalProperties": False}),
        ActionSpec(
            kind="application.open_surface", competence="application", adapter_key="application_surfaces",
            title=QCoreApplication.translate("ApplicationSurfacesAgentAdapter", "Показать окно программы"), risk_level=ActionRiskLevel.LOW,
            can_apply_directly=True,
            input_schema={"type": "object", "additionalProperties": False, "required": ["surface_ref"],
                          "dependentRequired": {"screen_ref": ["expected_screen_revision"],
                                                "expected_screen_revision": ["screen_ref"]},
                          "properties": {"surface_ref": {"type": "string", "pattern": "^[a-f0-9]{32}$"},
                                         "screen_ref": {"type": "string", "pattern": "^[a-f0-9]{32}$"},
                                         "expected_screen_revision": {"type": "string", "pattern": "^[a-f0-9]{64}$"}}}),
    )


class ApplicationSurfacesAgentAdapter:
    key = "application_surfaces"
    competence = "application"

    def __init__(self, *, settings_manager):
        self.settings_manager = settings_manager
        self._previews = ActionPreviews()
        self._move_plans = {}

    def preview(self, request, spec):
        return self._run(request, spec, applying=False)

    def apply(self, request, spec):
        return self._run(request, spec, applying=True)

    def _run(self, request, spec, *, applying):
        from ui_common.application_surfaces import application_surface_registry

        registry = application_surface_registry()
        status = ActionStatus.APPLIED if applying else ActionStatus.PREVIEW
        token = ""
        if spec.kind == "application.list_surfaces":
            try:
                catalog = registry.screen_catalog() if registry is not None else {"screens": [], "screen_revision": None,
                    "coordinate_space": "qt_device_independent_px"}
                entries = registry.surfaces(self.settings_manager) if registry is not None else ()
                payload = {**catalog, "surfaces": [registry.describe(surface) for surface in entries]}
            except (ValueError, RuntimeError) as exc:
                return self._blocked(spec, exc)
        elif spec.kind == "application.open_surface":
            try:
                if registry is None:
                    raise ValueError("application.surface_unavailable")
                arguments = request.input_payload
                moving = "screen_ref" in arguments or "expected_screen_revision" in arguments
                if moving and not (arguments.get("screen_ref") and arguments.get("expected_screen_revision")):
                    raise ValueError("application.screen_reference_and_revision_required")
                surface = registry.resolve(request.input_payload.get("surface_ref", ""), self.settings_manager)
                owner = surface.owner()
                if applying:
                    plan = self._move_plans.pop(request.preview_token, None)
                    self._previews.consume(request)
                    if moving:
                        if plan is None:
                            raise ValueError("application.surface_move_preview_missing")
                        surface = registry.move_to_screen(surface.surface_ref, self.settings_manager,
                            arguments["screen_ref"], arguments["expected_screen_revision"], plan)
                        owner = surface.owner()
                    if owner.isMinimized():
                        owner.showNormal()
                    else:
                        owner.show()
                    owner.raise_()
                    owner.activateWindow()
                else:
                    plan = registry.plan_screen_move(surface.surface_ref, self.settings_manager,
                        arguments["screen_ref"], arguments["expected_screen_revision"]) if moving else None
                    token = self._previews.prepare(request)
                    if moving:
                        self._move_plans[token] = plan
                        while len(self._move_plans) > 64:
                            self._move_plans.pop(next(iter(self._move_plans)))
                payload = registry.describe(surface)
                if moving:
                    payload["screen_move"] = plan
            except (ValueError, RuntimeError) as exc:
                return self._blocked(spec, exc)
        else:
            return ActionResult.unsupported_action(kind=spec.kind, competence=spec.competence, adapter_key=self.key)
        return ActionResult(status=status, kind=spec.kind, competence=spec.competence,
                            message=QCoreApplication.translate("ApplicationSurfacesAgentAdapter", "Окна программы"), preview_payload=payload if not applying else {},
                            output_payload=payload if applying else {}, preview_token=token)

    @staticmethod
    def _blocked(spec, exc):
        detail = str(exc)
        code = "agent." + detail if detail.startswith("application.") else "agent.application.surface_unavailable"
        return ActionResult.blocked(kind=spec.kind, competence=spec.competence, code=code,
            message=QCoreApplication.translate("ApplicationSurfacesAgentAdapter",
                "Окно или экран недоступны либо изменились. Обновите список окон и экранов и создайте новый запрос."))

    def presentation_steps(self, request, result):
        if request.kind != "application.open_surface":
            return []
        from ui_common.application_surfaces import application_surface_registry
        from ui_common.action_presentation import ActionPresentationStep

        registry = application_surface_registry()
        if registry is None:
            return []
        surface = registry.resolve(result.output_payload["surface_ref"], self.settings_manager)
        owner = surface.owner()
        return [ActionPresentationStep(owner, surface.owner, result.message,
                                       is_current=lambda: surface.owner() is not None)]

    def discard_preview_token(self, token):
        self._previews.discard(token)
        self._move_plans.pop(token, None)
