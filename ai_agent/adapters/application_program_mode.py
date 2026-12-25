"""Explicit Selector-owned whole-program mode transitions for Agent."""
from __future__ import annotations

import hashlib
import json
import weakref
from uuid import uuid4

from PySide6.QtCore import QCoreApplication

from ai_agent.contracts import ActionResult, ActionRiskLevel, ActionSpec, ActionStatus
from .action_previews import ActionPreviews



PROGRAM_MODE_SWITCH_ROUTE = (
    "The whole-program mode selects the Canvas markup type catalog. To change it inside a task: "
    "agent.use_competence application, application.read_program_mode with this surface_ref, then "
    "application.set_program_mode with mode and the read revision; the change awaits review. "
    "Existing elements keep their types.")


def selector_program_mode_summary(owner, *, choices=False):
    """Read-only: the Selector's whole-program mode and the markup catalog it selects.

    The catalog is resolved exactly as Canvas region creation resolves it.
    """
    from screen_selector.cv.markup_types import active_markup_type_catalog_for_owner, catalog_for_mode
    from screen_selector.program_mode import program_mode_profiles
    from ui_common.application_surfaces import application_surface_registry
    service = getattr(owner, "program_mode_transition_service", None)
    publish = getattr(service, "publish_current_state", None)
    if not callable(publish):
        raise ValueError("agent.application.program_mode_owner_unavailable")
    current = publish()
    runtime = dict(getattr(current, "program_runtime", {}) or {})
    catalog = active_markup_type_catalog_for_owner(owner)
    registry = application_surface_registry()
    surface_ref = next((surface.surface_ref for surface in (registry.surfaces(owner.settings_manager)
                        if registry is not None else ()) if surface.kind == "selector"
                        and surface.owner() is owner), "")
    summary = {"program_mode": current.effective_mode, "submode": current.effective_submode,
               "aligned": bool(runtime.get("aligned")), "mode_status": current.status,
               "markup_catalog_id": catalog.catalog_id, "markup_type_ids": list(catalog.type_ids),
               "surface_ref": surface_ref, "switch": PROGRAM_MODE_SWITCH_ROUTE}
    if choices:
        summary["choices"] = [{"mode": profile.mode.value, "cv_mode": profile.cv_mode.value,
                               "markup_catalog_id": catalog_for_mode(profile.cv_mode).catalog_id,
                               "selectable": profile.selectable, "workflow_ready": profile.workflow_ready,
                               "availability_reason": profile.availability_reason}
                              for profile in program_mode_profiles()]
    return summary


def application_program_mode_specs():
    from screen_selector.program_mode import program_mode_profiles
    ref = {"type": "string", "pattern": "^[a-f0-9]{32}$"}
    return (
        ActionSpec(kind="application.read_program_mode", competence="application",
            adapter_key="application_program_mode", title=QCoreApplication.translate('ApplicationProgramModeAgentAdapter', "Прочитать режим программы"),
            summary="Read the registered Selector's whole-program mode, actual readiness and the mode choices. "
                    "The mode selects the Canvas markup type catalog.",
            input_schema={"type": "object", "additionalProperties": False, "required": ["surface_ref"],
                          "properties": {"surface_ref": ref}}),
        ActionSpec(kind="application.set_program_mode", competence="application",
            adapter_key="application_program_mode", title=QCoreApplication.translate('ApplicationProgramModeAgentAdapter', "Изменить режим программы"),
            summary="Prepare a revision-checked transition through the Selector's mode owner; readiness may remain limited.",
            risk_level=ActionRiskLevel.MEDIUM, permission_required=True,
            input_schema={"type": "object", "additionalProperties": False,
                "required": ["surface_ref", "mode", "expected_revision"], "properties": {
                    "surface_ref": ref, "mode": {"type": "string", "enum": [p.mode.value for p in program_mode_profiles()]},
                    "expected_revision": {"type": "string", "pattern": "^[a-f0-9]{64}$"}}}),
    )


class ApplicationProgramModeAgentAdapter:
    key = "application_program_mode"
    competence = "application"

    def __init__(self, *, settings_manager):
        self.settings_manager = settings_manager
        self._previews = ActionPreviews()
        self._service_ids = weakref.WeakKeyDictionary()

    def _resolve(self, ref):
        from ui_common.application_surfaces import application_surface_registry
        from screen_selector.program_mode_transition_service import ProgramModeTransitionService
        registry = application_surface_registry()
        if registry is None:
            raise ValueError("agent.application.surface_unavailable")
        surface = registry.resolve(ref, self.settings_manager)
        if surface.kind != "selector":
            raise ValueError("agent.application.selector_required")
        owner = surface.owner()
        service = getattr(owner, "program_mode_transition_service", None)
        if (not isinstance(service, ProgramModeTransitionService) or service.owner is not owner
                or service.settings_manager is not self.settings_manager):
            raise ValueError("agent.application.program_mode_owner_unavailable")
        return owner, service

    def _state(self, ref, service):
        current = service.publish_current_state().as_dict()
        identity = self._service_ids.setdefault(service, uuid4().hex)
        revision = hashlib.sha256(json.dumps([ref, identity, current], ensure_ascii=False,
            sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()
        return {"surface_ref": ref, "revision": revision, "current": current}

    def preview(self, request, spec):
        return self._run(request, spec, applying=False)

    def apply(self, request, spec):
        return self._run(request, spec, applying=True)

    def _run(self, request, spec, *, applying):
        from screen_selector.program_mode import program_mode_profiles, program_mode_profile
        read = spec.kind == "application.read_program_mode"
        token = ""
        try:
            if spec.kind not in {"application.read_program_mode", "application.set_program_mode"}:
                return ActionResult.unsupported_action(kind=spec.kind, competence=spec.competence, adapter_key=self.key)
            if applying and not read:
                if not request.confirmed:
                    raise ValueError("agent.application.program_mode_confirmation_required")
                self._previews.consume(request)
            ref = request.input_payload.get("surface_ref", "")
            owner, service = self._resolve(ref)
            payload = self._state(ref, service)
            if read:
                payload["choices"] = [profile.to_dict() for profile in program_mode_profiles()]
            else:
                profile = program_mode_profile(request.input_payload.get("mode"))
                if not profile.selectable:
                    raise ValueError("agent.application.program_mode_unavailable")
                if request.input_payload.get("expected_revision") != payload["revision"]:
                    raise ValueError("agent.application.program_mode_stale")
                if not applying:
                    payload.update(mode=profile.mode.value, profile=profile.to_dict())
                    token = self._previews.prepare(request)
                else:
                    return self._transition(request, spec, owner, service, profile.mode.value, payload)
            return ActionResult(ActionStatus.APPLIED if applying else ActionStatus.PREVIEW,
                spec.kind, spec.competence, message=QCoreApplication.translate('ApplicationProgramModeAgentAdapter', "Режим программы прочитан.") if read else QCoreApplication.translate('ApplicationProgramModeAgentAdapter', "Переход режима программы подготовлен."),
                output_payload=payload if applying else {}, preview_payload={} if applying else payload,
                preview_token=token, requires_confirmation=not read)
        except (ValueError, RuntimeError, TypeError) as exc:
            code = str(exc) if str(exc).startswith("agent.") else "agent.application.program_mode_unavailable"
            return ActionResult.blocked(kind=spec.kind, competence=spec.competence, code=code,
                message=QCoreApplication.translate('ApplicationProgramModeAgentAdapter', "Режим программы недоступен или его состояние изменилось. Прочитайте состояние заново."))

    def _transition(self, request, spec, owner, service, mode, before):
        ref = before["surface_ref"]
        try:
            # This is the last authority check before the synchronous owner effect.
            if self._resolve(ref) != (owner, service) or self._state(ref, service)["revision"] != before["revision"]:
                raise ValueError("agent.application.program_mode_stale")
        except (ValueError, RuntimeError):
            return ActionResult.blocked(kind=spec.kind, competence=spec.competence,
                code="agent.application.program_mode_stale", message=QCoreApplication.translate('ApplicationProgramModeAgentAdapter', "Окно или режим программы изменились."))
        result, error = None, None
        try:
            result = service.transition(mode)
        except Exception as exc:
            error = exc
        # Preserve rollback/partial details before publishing a current-state receipt.
        outcome = result if result is not None else service.last_result
        transition = outcome.as_dict()
        try:
            payload = self._state(ref, service)
            mutation = payload["current"] != before["current"]
        except Exception:
            payload, mutation = {"surface_ref": ref, "current": None}, None
        payload.update(transition=transition, mutation_applied=mutation)
        payload["ui_refreshed"] = self._refresh_tabs(owner)
        if error is not None or result is None or not result.ok:
            payload["transition_exception"] = error.__class__.__name__ if error is not None else ""
            payload["transition_error"] = str(error)[:512] if error is not None else transition.get("error", "")
            return ActionResult.failed(kind=spec.kind, competence=spec.competence,
                code="agent.application.program_mode_transition_failed", message=QCoreApplication.translate('ApplicationProgramModeAgentAdapter', "Переход режима программы завершился с ошибкой."), details=payload)
        return ActionResult(ActionStatus.APPLIED, spec.kind, spec.competence,
            message=QCoreApplication.translate('ApplicationProgramModeAgentAdapter', "Режим программы изменён."), output_payload=payload)

    def _tabs(self, selector):
        from ui_common.application_surfaces import application_surface_registry
        from settings_modules.tabs.program_mode_tab import ProgramModeSettingsTab
        registry = application_surface_registry()
        for surface in registry.surfaces(self.settings_manager) if registry is not None else ():
            if surface.kind != "settings":
                continue
            settings_window = surface.owner()
            page = getattr(getattr(settings_window, "settings_tab", None), "program_mode_tab", None)
            if isinstance(page, ProgramModeSettingsTab) and page._active_element_selector() is selector:
                yield page

    def _refresh_tabs(self, selector):
        count = 0
        try:
            for tab in self._tabs(selector):
                tab.refresh_runtime_status()
                count += 1
        except Exception:
            return {"count": count, "complete": False}
        return {"count": count, "complete": True}

    def discard_preview_token(self, token):
        self._previews.discard(token)

    def presentation_steps(self, request, result):
        if result.status != ActionStatus.APPLIED or not result.output_payload.get("mutation_applied"):
            return None
        from ui_common.action_presentation import ActionPresentationStep
        payload = result.output_payload
        ref = payload["surface_ref"]
        try:
            owner, service = self._resolve(ref)
            mode = payload["current"]["effective_mode"]
            target = next((tab._mode_buttons.get(mode) for tab in self._tabs(owner)
                           if tab._mode_buttons.get(mode) is not None and tab._mode_buttons[mode].isVisible()), owner)
        except (ValueError, RuntimeError):
            return None
        def current():
            try:
                return self._resolve(ref) == (owner, service) and service.last_result.effective_mode == mode
            except (ValueError, RuntimeError):
                return False
        return [ActionPresentationStep(target.window(), lambda: target if current() else None,
                                       result.message, is_current=current)]
