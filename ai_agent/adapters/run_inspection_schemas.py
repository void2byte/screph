"""Finite schemas compiled only from the explicitly selected runtime surface."""
from copy import deepcopy
import json

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP

from ai_agent.contracts import ActionRiskLevel, ActionSpec


PREFIX = "runtime.workbench."


def _object(properties=None, required=()):
    return {"type": "object", "properties": properties or {}, "required": list(required), "additionalProperties": False}


def finite_payload_schema(schema):
    """Reject unbounded or externally resolved schemas instead of guessing args."""
    if not isinstance(schema, dict) or len(json.dumps(schema, allow_nan=False).encode("utf-8")) > 65536:
        raise ValueError("runtime_schema_unavailable")
    Draft202012Validator.check_schema(schema)
    budget = [2048]
    def check(node, depth=0):
        budget[0] -= 1
        if budget[0] < 0 or depth > 16 or not isinstance(node, dict) or "$ref" in node or "$dynamicRef" in node:
            raise ValueError("runtime_schema_not_finite")
        kinds = node.get("type", [])
        kinds = [kinds] if isinstance(kinds, str) else kinds
        if not kinds and not any(key in node for key in ("enum", "const", "oneOf", "anyOf", "allOf")):
            raise ValueError("runtime_schema_type_required")
        if any(kind not in {"object", "array", "string", "integer", "number", "boolean", "null"} for kind in kinds):
            raise ValueError("runtime_schema_type_invalid")
        if "object" in kinds:
            if node.get("additionalProperties") is not False or node.get("patternProperties"):
                raise ValueError("runtime_schema_object_not_closed")
            for child in node.get("properties", {}).values():
                check(child, depth + 1)
        if "array" in kinds:
            check(node.get("items"), depth + 1)
        for name in ("oneOf", "anyOf", "allOf"):
            for child in node.get(name, []):
                check(child, depth + 1)
    check(schema)
    if schema.get("type") != "object":
        raise ValueError("runtime_payload_object_required")
    return deepcopy(schema)


def eligible_actions(catalog):
    rows = []
    for row in catalog.get("actions", []):
        if row.get("effect") not in {"read_only", "side_effecting"}:
            continue
        try:
            schema = finite_payload_schema(row.get("payload_schema"))
        except (ValueError, TypeError, SchemaError):
            continue
        rows.append({**deepcopy(row), "payload_schema": schema})
    return rows


def run_inspection_specs(port=None):
    snapshot = port.snapshot() if port is not None else {}
    catalog = port.actions() if port is not None else {}
    rows = eligible_actions(catalog)
    scope = snapshot.get("session") or {}
    command = {"command_id": {"type": "string", "minLength": 1}, "correlation_id": {"type": "string", "minLength": 1}}
    natural = {"type": "integer", "minimum": 0}
    specs = []
    for name, title in (
        ("inspect", QT_TRANSLATE_NOOP("RunInspectionAgentAdapter", "Состояние выбранного сеанса выполнения")),
        ("actions", QT_TRANSLATE_NOOP("RunInspectionAgentAdapter", "Возможности выбранного сеанса выполнения")),
        ("command_status", QT_TRANSLATE_NOOP("RunInspectionAgentAdapter", "Результат своей команды")),
        ("cancel_command", QT_TRANSLATE_NOOP("RunInspectionAgentAdapter", "Отменить свою команду")),
    ):
        cancel = name == "cancel_command"
        schema = (_object({**command, **({"expected_revision": natural} if cancel else {})},
                          (*command, *(("expected_revision",) if cancel else ()))) if name.endswith("command") or name == "command_status" else _object())
        specs.append(ActionSpec(kind=PREFIX + name, competence="automation", adapter_key="runtime_workbench",
            title=QCoreApplication.translate("RunInspectionAgentAdapter", title), input_schema=schema,
            risk_level=ActionRiskLevel.HIGH if cancel else ActionRiskLevel.READ_ONLY,
            permission_required=cancel, policy_gate="automation_execution" if cancel else "",
            summary="Explicit selected session owner only. Command ACK/result reference is not terminal execution. Cancellation is exact owned command/correlation only, never target-wide Stop."))
    for name, effect in (("read_action", "read_only"), ("execute_action", "side_effecting")):
        variants = [_object({"owner_id": {"const": snapshot.get("owner_id")},
            "session_id": {"const": scope.get("session_id")}, "target_instance_id": {"const": scope.get("target_instance_id")},
            "expected_revision": natural, "action_id": {"const": row["action_id"]}, "payload": row["payload_schema"]},
            ("owner_id", "session_id", "target_instance_id", "expected_revision", "action_id", "payload"))
            for row in rows if row["effect"] == effect]
        risk = (snapshot.get("target") or {}).get("risk_class")
        if effect == "side_effecting" and risk == "read_only":
            variants = []
        schema = {"oneOf": variants} if variants else {**_object(), "not": {}}
        level = (ActionRiskLevel.READ_ONLY if effect == "read_only" else
                 ActionRiskLevel.DESTRUCTIVE if risk == "physical_control" else
                 ActionRiskLevel.HIGH if risk == "gui_actuation" else ActionRiskLevel.MEDIUM)
        specs.append(ActionSpec(kind=PREFIX + name, competence="automation", adapter_key="runtime_workbench",
            title=QCoreApplication.translate("RunInspectionAgentAdapter", "Действие для выбранного сеанса выполнения"),
            summary="Invoke only the published exact action/schema/session at the observed revision. No target discovery/open, generic eval or permission lease. Side effects require owner preview and task review; ACK is not terminal.",
            input_schema=schema, risk_level=level, permission_required=effect == "side_effecting",
            policy_gate="automation_execution" if effect == "side_effecting" else ""))
    return tuple(specs)
