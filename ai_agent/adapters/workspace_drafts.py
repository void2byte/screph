"""Reviewed draft operations on explicitly published Code/Agent owners."""
from PySide6.QtCore import QCoreApplication

from ai_agent.contracts import ActionSpec, ActionResult, ActionRiskLevel, ActionStatus
from ui_common.workspace_owners import workspace_owner_registry
from ui_common.workspace_drafts import MAX_TASK_CHARS
from .platform_action_previews import PlatformActionPreviewOwner, scope_digest


def workspace_draft_specs():
    ref = {"workspace_ref": {"type": "string", "pattern": "^[a-f0-9]{32}$"}}
    revision = {"expected_revision": {"type": "string", "pattern": "^[a-f0-9]{64}$"}}
    rows = (
        ("list", {}, ()),
        ("inspect", ref, ("workspace_ref",)),
        ("open_file", {**ref, **revision, "relative_path": {"type": "string", "minLength": 1, "maxLength": 4096}},
         ("workspace_ref", "expected_revision", "relative_path")),
        ("stage_task", {**ref, **revision, "message": {"type": "string", "minLength": 1, "maxLength": MAX_TASK_CHARS}},
         ("workspace_ref", "expected_revision", "message")),
    )
    return tuple(ActionSpec(kind="workspace.drafts." + name, competence="application", adapter_key="workspace_drafts",
        title=QCoreApplication.translate("WorkspaceDraftsAgentAdapter", "Черновик рабочей области"),
        summary="Only explicitly published Code/Agent workspaces with the same settings owner. "
            "Inspect the target immediately before a reviewed operation. Code open_file accepts an existing relative file "
            f"inside that bound root. stage_task appends full text to its composer, up to the shared owner's {MAX_TASK_CHARS}-character draft limit. "
            "Qt can normalize line endings/paragraph separators: receipt reports editor_normalized and requested/actual draft hashes. "
            "No Send, model invocation, new workspace, backend/profile change or permission change.",
        input_schema={"type": "object", "additionalProperties": False, "properties": props, "required": list(required)},
        risk_level=ActionRiskLevel.MEDIUM if name in {"open_file", "stage_task"} else ActionRiskLevel.READ_ONLY,
        permission_required=name in {"open_file", "stage_task"}, can_apply_directly=name in {"list", "inspect"})
        for name, props, required in rows)


class WorkspaceDraftsAgentAdapter(PlatformActionPreviewOwner):
    key = "workspace_drafts"
    competence = "application"

    def __init__(self, *, settings_manager):
        self.settings_manager = settings_manager
        self._init_action_previews()

    @staticmethod
    def _key(row):
        key = {"code": "code.workspace", "agent": "agent.workspace"}.get(row.kind)
        if key is None or not callable(row.ports.get(key)):
            raise ValueError("workspace.draft_owner_unavailable")
        return key

    def _snapshot(self, ref):
        registry = workspace_owner_registry()
        if registry is None:
            raise ValueError("workspace.owner_unavailable")
        row = registry.resolve(ref, self.settings_manager)
        factory = row.ports[self._key(row)]
        def guard():
            if registry.resolve(ref, self.settings_manager) is not row:
                raise ValueError("workspace.owner_changed")
        port = factory(guard)
        snapshot = dict(port.snapshot())
        revision = scope_digest({"record": id(row), "owner": id(row.owner()), "kind": row.kind, "snapshot": snapshot})
        return row, port, snapshot, revision

    def _checked(self, request):
        args = request.input_payload
        row, port, snapshot, revision = self._snapshot(args["workspace_ref"])
        if args["expected_revision"] != revision:
            raise ValueError("workspace.stale_draft_revision")
        if snapshot["busy"]:
            raise ValueError("workspace.draft_busy")
        file = None
        if request.kind == "workspace.drafts.open_file":
            if row.kind != "code":
                raise ValueError("workspace.code_file_owner_required")
            file = port.file_metadata(args["relative_path"])
        else:
            text = args["message"]
            if not text.strip() or snapshot["draft_chars"] + len(text) + (2 if snapshot["draft_chars"] else 0) > MAX_TASK_CHARS:
                raise ValueError("workspace.draft_size_limit")
        return row, port, snapshot, revision, file

    def _preview_scope(self, request, spec):
        row, _port, snapshot, revision, file = self._checked(request)
        return {"workspace_ref": row.workspace_ref, "kind": row.kind, "revision": revision,
                "snapshot": snapshot, "file": file}

    def _preview_action(self, request, spec):
        if not spec.permission_required:
            result = self._apply_action(request, spec)
            return ActionResult(ActionStatus.PREVIEW, spec.kind, spec.competence, preview_payload=result.output_payload)
        row, _port, snapshot, revision, file = self._checked(request)
        return ActionResult(ActionStatus.PREVIEW, spec.kind, spec.competence,
            preview_payload={"workspace_ref": row.workspace_ref, "kind": row.kind,
                "expected_revision": revision, "current_draft_chars": snapshot["draft_chars"],
                "file": file, "append_message": request.input_payload.get("message"), "task_submitted": False},
            requires_confirmation=True)

    def _apply_action(self, request, spec):
        args = request.input_payload
        if spec.kind == "workspace.drafts.list":
            registry = workspace_owner_registry()
            rows = registry.records(self.settings_manager) if registry is not None else ()
            output = []
            for row in rows:
                try:
                    self._key(row)
                except ValueError:
                    continue
                output.append({"workspace_ref": row.workspace_ref, "kind": row.kind})
            result = {"workspaces": output}
        elif spec.kind == "workspace.drafts.inspect":
            row, _port, snapshot, revision = self._snapshot(args["workspace_ref"])
            result = {"workspace_ref": row.workspace_ref, "kind": row.kind, "revision": revision, "snapshot": snapshot}
        else:
            row, port, snapshot, _revision, _file = self._checked(request)
            if spec.kind == "workspace.drafts.open_file":
                receipt = port.open_file(args["relative_path"])
            elif spec.kind == "workspace.drafts.stage_task":
                receipt = port.stage_task(args["message"], expected_draft_revision=snapshot["draft_revision"])
            else:
                return ActionResult.not_implemented(kind=spec.kind, competence=spec.competence, adapter_key=self.key)
            # No exception after the owner effect is converted to a stale/retry
            # result. The common one-use owner reports unknown execution safely.
            _row, _port, after, revision = self._snapshot(row.workspace_ref)
            result = {"workspace_ref": row.workspace_ref, "kind": row.kind, "receipt": receipt,
                      "revision": revision, "snapshot": after, "task_submitted": False}
        return ActionResult(ActionStatus.APPLIED, spec.kind, spec.competence, output_payload=result)
