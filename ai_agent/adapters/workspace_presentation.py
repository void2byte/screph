"""Reviewed presentation over explicit workspace owners, never Qt discovery."""
from PySide6.QtCore import QCoreApplication
from ai_agent.contracts import ActionSpec, ActionRiskLevel, ActionResult, ActionStatus
from ui_common.workspace_owners import workspace_owner_registry
from .platform_action_previews import PlatformActionPreviewOwner


WORKSPACE_VIEW = "workspace.view"


def workspace_presentation_specs():
    text = {"type": "string", "minLength": 1, "maxLength": 160}
    ref = {"workspace_ref": text}
    revision = {"expected_revision": {"type": "integer", "minimum": 0}}
    changes = {
        "list": ({}, ()), "inspect": (ref, ("workspace_ref",)),
        "set_surface": ({**ref, **revision, "surface_id": text, "visible": {"type": "boolean"}, "title": text},
                        ("workspace_ref", "expected_revision", "surface_id")),
        "reset_surface": ({**ref, **revision, "surface_id": text}, ("workspace_ref", "expected_revision", "surface_id")),
        "invoke_action": ({**ref, **revision, "action_id": text}, ("workspace_ref", "expected_revision", "action_id")),
    }
    result = [ActionSpec(kind=WORKSPACE_VIEW, adapter_key="workspace_presentation", competence="application",
        title=QCoreApplication.translate("WorkspacePresentationAgentAdapter", "Посмотреть, что открыто и выделено у человека"),
        summary="What the person has in front of them in Selector right now; read it when they refer to what they see or selected. "
                "Returns the project, open tab, shown_frame (zero-based frame_index and timeline frame_count, "
                "both null for an image outside the timeline), selection as objects in the order of selection "
                "(rows of canvas.inspect_objects; total_count covers all, other_ids names those after the first 50), "
                "active_object, timeline_ranges (zero-based frames, both ends included) and the selected processing_node. "
                "Not bound to this turn: repeat it after the person changes something. "
                "window is null while Selector is closed; nothing is opened. No pixels. "
                "The view follows the person to a window reopened during the task; other tools keep the window "
                "the task began with. Selected image measurements are not listed.",
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
        risk_level=ActionRiskLevel.READ_ONLY)]
    for name, (properties, required) in changes.items():
        mutates = name not in {"list", "inspect"}
        schema = {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}
        if name == "set_surface":
            schema["anyOf"] = [{"required": ["visible"]}, {"required": ["title"]}]
        result.append(ActionSpec(kind="workspace." + name, adapter_key="workspace_presentation", competence="application",
            title=QCoreApplication.translate("WorkspacePresentationAgentAdapter", "Представление рабочей области"),
            summary="Only explicitly published workspace UI. Read its catalog and revision first. Presentation overlays belong to this Agent workspace. Invoking a UI action only acknowledges dispatch, never completion of a domain operation or Send.",
            input_schema=schema, risk_level=ActionRiskLevel.MEDIUM if mutates else ActionRiskLevel.READ_ONLY,
            permission_required=mutates))
    return tuple(result)


class WorkspacePresentationAgentAdapter(PlatformActionPreviewOwner):
    key = "workspace_presentation"
    competence = "application"

    def __init__(self, *, settings_manager):
        self.settings_manager = settings_manager
        self.selector_window = lambda: None  # the runtime supplies the window the person has open
        self._ports = {}
        self._init_action_previews()

    def _resolve(self, reference):
        registry = workspace_owner_registry()
        if registry is None:
            raise ValueError("workspace.owner_unavailable")
        return registry.resolve(reference, self.settings_manager)

    @staticmethod
    def _origin(request):
        context = request.context
        if context is None:
            raise ValueError("workspace.origin_required")
        origin = context.metadata.get("agent_workspace_origin") or "session:" + str(context.session_id)
        if not origin or origin == "session:":
            raise ValueError("workspace.origin_required")
        return origin

    def _port(self, reference, origin):
        row = self._resolve(reference)
        key = (origin, reference)
        existing = self._ports.get(key)
        if existing is None:
            cleanups = []
            def guard():
                if self._resolve(reference) is not row:
                    raise ValueError("workspace.owner_changed")
            port = row.ui().port(guard, cleanups)
            self._ports[key] = (port, cleanups)
        return self._ports[key][0]

    def release_overlays(self, *, origin=None):
        ports = {key: value for key, value in self._ports.items() if origin is None or key[0] == origin}
        for key in ports:
            self._ports.pop(key)
        for _port, cleanups in ports.values():
            for release in cleanups:
                try:
                    release()
                except RuntimeError:
                    pass  # The corresponding Qt owner may already be destroyed.

    def _preview_scope(self, request, spec):
        arguments = request.input_payload
        ref = arguments["workspace_ref"]
        row = self._resolve(ref)
        snapshot = self._port(ref, self._origin(request)).catalog()
        if snapshot["revision"] != arguments["expected_revision"]:
            raise ValueError("workspace.stale_revision")
        if spec.kind == "workspace.invoke_action":
            action = next((item for item in snapshot["actions"] if item["id"] == arguments["action_id"]), None)
            if not action or not action["agent_invocable"] or not action["visible"] or not action["enabled"]:
                raise ValueError("workspace.action_unavailable")
        else:
            surface = next((item for item in snapshot["surfaces"] if item["id"] == arguments["surface_id"]), None)
            if surface is None or "title" in arguments and not surface["title_editable"]:
                raise ValueError("workspace.surface_unavailable")
        return {"workspace_ref": ref, "owner": id(row), "catalog": snapshot}

    def _preview_action(self, request, spec):
        if spec.permission_required:
            return ActionResult(ActionStatus.PREVIEW, spec.kind, self.competence,
                preview_payload={"scope": self._preview_scope(request, spec), "arguments": dict(request.input_payload)},
                requires_confirmation=True)
        result = self._apply_action(request, spec)
        return ActionResult(ActionStatus.PREVIEW, spec.kind, self.competence, preview_payload=result.output_payload)

    def _apply_action(self, request, spec):
        args = dict(request.input_payload)
        if spec.kind == WORKSPACE_VIEW:
            from screen_selector.selector.application.workspace_view import workspace_view
            try:
                window = self.selector_window()
            except ValueError as exc:
                return ActionResult.blocked(
                    kind=spec.kind, competence=self.competence, code=f"agent.{exc}",
                    message=QCoreApplication.translate(
                        "WorkspacePresentationAgentAdapter",
                        "Открыто несколько окон Selector, и неизвестно, о каком речь. Закройте лишнее окно."))
            output = workspace_view(window)
        elif spec.kind == "workspace.list":
            registry = workspace_owner_registry()
            records = registry.records(self.settings_manager) if registry is not None else ()
            output = {"workspaces": [{"workspace_ref": row.workspace_ref, "kind": row.kind} for row in records]}
        else:
            ref = args.pop("workspace_ref")
            port = self._port(ref, self._origin(request))
            if spec.kind == "workspace.inspect":
                output = port.catalog()
            else:
                self._preview_scope(request, spec)
                operation = spec.kind.removeprefix("workspace.")
                identity = args.pop("action_id" if operation == "invoke_action" else "surface_id")
                output = getattr(port, operation)(identity, **args)
                if operation == "invoke_action":
                    output = {**output, "domain_execution_verified": False, "task_submitted": False}
            output = {**output, "workspace_ref": ref}
        return ActionResult(ActionStatus.APPLIED, spec.kind, self.competence, output_payload=output)
