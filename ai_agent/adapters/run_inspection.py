"""Agent adapter for an explicitly passed Workbench port, without UI discovery."""
from copy import deepcopy

from jsonschema import Draft202012Validator, ValidationError
from PySide6.QtCore import QCoreApplication

from ai_agent.contracts import ActionResult, ActionStatus, ActionRiskLevel
from ai_agent.runtime_session import RuntimeAttachmentRef
from runtime.workbench.owner_port import RunInspectionPort
from .platform_action_previews import PlatformActionPreviewOwner
from .run_inspection_schemas import PREFIX, eligible_actions, run_inspection_specs


class RunInspectionAgentAdapter(PlatformActionPreviewOwner):
    key = "runtime_workbench"
    competence = "automation"

    def __init__(self, port: RunInspectionPort | None = None):
        if port is not None and not isinstance(port, RunInspectionPort):
            raise TypeError("runtime_workbench_port_required")
        self.port = port
        self._init_action_previews()
        self._scope = self._identity_scope() if port is not None else None
        self._specs = {spec.kind: spec for spec in run_inspection_specs(port)}

    def _identity_scope(self):
        if self.port is None:
            raise ValueError("runtime.workbench.context_missing")
        snapshot, catalog = self.port.snapshot(), self.port.actions()
        if not snapshot.get("session") or not snapshot.get("target"):
            raise ValueError("runtime.workbench.session_required")
        # Availability/live state may advance. Route/schema/risk changes cannot.
        surface = [{key: row.get(key) for key in ("action_id", "capability_id", "version", "effect", "payload_schema", "safety")}
                   for row in catalog["actions"]]
        return {"port": id(self.port), "owner_id": snapshot["owner_id"], "session": snapshot["session"],
                "attachment_generation": snapshot["attachment_generation"],
                "target": snapshot["target"], "surface": surface,
                "observation_supported": catalog["observation_supported"], "cancel_supported": catalog["cancel_supported"]}

    def capture_turn_revision(self):
        if self.port is None:
            return None
        self.require_turn_revision(self._scope)
        return deepcopy(self._scope)

    def context_metadata(self):
        self.require_turn_revision(self._scope)
        snapshot = self.port.snapshot()
        return {"runtime_workbench": True, "runtime_workbench_owner_id": snapshot["owner_id"],
            "runtime_workbench_session_id": snapshot["session"]["session_id"],
            "runtime_workbench_target_instance_id": snapshot["session"]["target_instance_id"],
            "runtime_workbench_attachment_generation": snapshot["attachment_generation"],
            "runtime_workbench_revision": snapshot["revision"]}

    def require_task_context(self, context):
        metadata = dict(getattr(context, "metadata", {}) or {})
        expected = RuntimeAttachmentRef.from_metadata(self.context_metadata())
        if RuntimeAttachmentRef.from_metadata(metadata) != expected:
            raise ValueError("runtime.workbench.context_mismatch")

    def revoke(self):
        if self.port is not None:
            self.port.revoke()

    def require_turn_revision(self, revision):
        try:
            current = self._identity_scope()
        except Exception as exc:
            raise ValueError("runtime.workbench.scope_changed") from exc
        if revision is None or current != revision or current != self._scope:
            raise ValueError("runtime.workbench.scope_changed")

    def action_is_available(self, spec):
        if self.port is None or spec.kind not in self._specs:
            return False
        try:
            self.require_turn_revision(self._scope)
            name = spec.kind.removeprefix(PREFIX)
            catalog = self.port.actions()
            if name == "cancel_command":
                return catalog["cancel_supported"] is True
            if name in {"read_action", "execute_action"}:
                effect = "read_only" if name == "read_action" else "side_effecting"
                if effect == "side_effecting" and self._scope["target"]["risk_class"] == "read_only":
                    return False
                return any(row["available"] and row["effect"] == effect for row in eligible_actions(catalog))
            return True
        except Exception:
            return False

    def _checked(self, request, spec):
        self.require_turn_revision(self._scope)
        self.require_task_context(request.context)
        own = self._specs.get(spec.kind)
        if own is None or own != spec or not self.action_is_available(spec):
            raise ValueError("runtime.workbench.action_unavailable")
        Draft202012Validator(own.input_schema).validate(dict(request.input_payload))
        return dict(request.input_payload)

    def _action(self, arguments, effect):
        snapshot = self.port.snapshot()
        if (arguments["owner_id"] != snapshot["owner_id"] or arguments["session_id"] != snapshot["session"]["session_id"]
                or arguments["target_instance_id"] != snapshot["session"]["target_instance_id"]
                or arguments["expected_revision"] != snapshot["revision"]):
            raise ValueError("runtime.workbench.stale_context")
        row = next((row for row in eligible_actions(self.port.actions())
                    if row["action_id"] == arguments["action_id"] and row["effect"] == effect), None)
        if row is None or not row["available"]:
            raise ValueError("runtime.workbench.action_unavailable")
        return snapshot, row

    def _preview_scope(self, request, spec):
        arguments = self._checked(request, spec)
        snapshot = self.port.snapshot()
        name = spec.kind.removeprefix(PREFIX)
        if name == "execute_action":
            _snapshot, row = self._action(arguments, "side_effecting")
            return {"identity": self._scope, "revision": snapshot["revision"], "action": row}
        if name == "cancel_command":
            if arguments["expected_revision"] != snapshot["revision"]:
                raise ValueError("runtime.workbench.stale_context")
            receipt = self.port.command_status(arguments["command_id"], arguments["correlation_id"])
            return {"identity": self._scope, "revision": snapshot["revision"],
                    "command_id": receipt["command_id"], "correlation_id": receipt["correlation_id"]}
        return self._scope

    def _preview_action(self, request, spec):
        arguments = self._checked(request, spec)
        name = spec.kind.removeprefix(PREFIX)
        if name in {"execute_action", "cancel_command"}:
            output = {"scope": self.port.snapshot(), "arguments": arguments,
                      "ack_is_terminal": False}
            if name == "execute_action":
                _snapshot, row = self._action(arguments, "side_effecting")
                output["action"] = row
            else:
                output["target_wide_stop"] = False
                output["command"] = self.port.command_status(arguments["command_id"], arguments["correlation_id"])
            return ActionResult(ActionStatus.PREVIEW, spec.kind, self.competence,
                message=QCoreApplication.translate("RunInspectionAgentAdapter", "Подготовлено действие для выбранного сеанса выполнения. Подтвердите его параметры и цель."),
                preview_payload=output, requires_confirmation=True)
        result = self._apply_action(request, spec)
        return ActionResult(ActionStatus.PREVIEW, spec.kind, self.competence, message=result.message,
                            preview_payload=result.output_payload) if result.status is ActionStatus.APPLIED else result

    def _apply_action(self, request, spec):
        try:
            return self._execute_action(request, spec)
        except (ValueError, RuntimeError, ValidationError) as exc:
            if spec.risk_level is not ActionRiskLevel.READ_ONLY:
                raise
            code = str(exc) if str(exc).startswith("runtime") and len(str(exc)) < 120 else "runtime.workbench.read_unavailable"
            return ActionResult.blocked(kind=spec.kind, competence=self.competence, code=code,
                message=QCoreApplication.translate("RunInspectionAgentAdapter", "Чтение недоступно: проверьте выбранного владельца, сессию и корреляцию команды."))

    def _execute_action(self, request, spec):
        arguments = self._checked(request, spec)
        name = spec.kind.removeprefix(PREFIX)
        if name == "inspect":
            output = self.port.snapshot()
        elif name == "actions":
            output = self.port.actions()
            eligible = {row["action_id"] for row in eligible_actions(output)}
            output["actions"] = [{**row, "agent_schema_eligible": row["action_id"] in eligible} for row in output["actions"]]
        elif name in {"read_action", "execute_action"}:
            self._action(arguments, "read_only" if name == "read_action" else "side_effecting")
            output = self.port.submit_action(arguments["action_id"], arguments["payload"],
                                             expected_revision=arguments["expected_revision"])
        elif name == "command_status":
            output = self.port.command_status(arguments["command_id"], arguments["correlation_id"])
        elif name == "cancel_command":
            output = self.port.cancel_command(arguments["command_id"], arguments["correlation_id"],
                                               expected_revision=arguments["expected_revision"])
        else:
            raise ValueError("runtime.workbench.action_unavailable")
        if name in {"read_action", "execute_action"} and output.get("ack_valid") is False:
            return ActionResult(ActionStatus.FAILED, spec.kind, self.competence,
                message=QCoreApplication.translate("RunInspectionAgentAdapter", "Владелец вернул неверную корреляцию ACK. Исход выполнения не подтверждён; проверьте свою команду."),
                output_payload=output, error_code="runtime.workbench.ack_identity_mismatch")
        return ActionResult(ActionStatus.APPLIED, spec.kind, self.competence,
            message=QCoreApplication.translate("RunInspectionAgentAdapter", "Получена квитанция выбранного сеанса выполнения. ACK не подтверждает завершение исполнения."), output_payload=output)

    def cancel_owned_command(self, command_id, correlation_id):
        """Host Stop; only this port's issued envelope can select the owner job."""
        # Catalog changes invalidate new model turns, not withdrawal of an
        # already issued command. The port still checks its exact attachment,
        # session and retained command/correlation before fresh revision CAS.
        snapshot = self.port.snapshot()
        if self.port.actions()["cancel_supported"] is not True:
            return False
        return self.port.cancel_command(command_id, correlation_id, expected_revision=snapshot["revision"])
