"""Neutral, explicitly selected Workbench session port for trusted consumers."""
from collections import OrderedDict
from collections.abc import Mapping
from copy import deepcopy
import json
import re
from uuid import uuid4

from jsonschema import Draft202012Validator

from utils.qt_threading import require_qt_gui_thread


def _json_value(value):
    if isinstance(value, Mapping):
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_value(item) for item in value]
    return value


class RunInspectionPort:
    """One controller/session scope; no plugin lease, owner discovery or executor."""
    def __init__(self, owner):
        from .controller import RunInspectionController
        if not isinstance(owner, RunInspectionController):
            raise TypeError("runtime_workbench_controller_required")
        self._owner = owner
        self._owner_id = uuid4().hex
        self._session_identity = self._identity(owner.state.session)
        self._attachment_generation = owner.attachment_generation
        self._commands = OrderedDict()
        self._revoked = False

    @staticmethod
    def _identity(session):
        return ((session.target_instance_id, session.session_id, session.backend_contract_version)
                if session is not None else None)

    def _admit(self):
        if not require_qt_gui_thread("runtime.workbench.owner_port"):
            raise RuntimeError("runtime_service_requires_gui_thread")
        self._require_scope()
        if self._revoked:
            raise RuntimeError("runtime_scope_revoked")
        state = self._owner.state
        generation = self._owner.attachment_generation
        if self._attachment_generation is None:
            self._attachment_generation = generation
        elif generation != self._attachment_generation:
            raise RuntimeError("runtime_session_changed")
        identity = self._identity(state.session)
        if self._session_identity is None:
            self._session_identity = identity
        elif identity != self._session_identity:
            raise RuntimeError("runtime_session_changed")
        if state.lifecycle.value == "closed":
            raise RuntimeError("runtime_closed")
        return state

    def _require_scope(self):
        """An optional consumer lease is checked here, never given to a model."""

    def revoke(self):
        """Drop this consumer authority without stopping or closing its owner."""
        self._revoked = True

    def snapshot(self):
        self._admit()
        self._owner.refresh_state()
        state = self._admit()
        session, target = state.session, state.active_descriptor
        raw = state.control_snapshot.state if state.control_snapshot is not None else {}
        public = {}
        if isinstance(raw.get("state"), str) and re.fullmatch(r"[a-z][a-z0-9_.-]{0,79}", raw["state"]):
            public["state"] = raw["state"]
        for key in ("running", "cleanup_complete", "preview_only"):
            if type(raw.get(key)) is bool:
                public[key] = raw[key]
        return {"owner_id": self._owner_id, "attachment_generation": self._attachment_generation,
                "lifecycle": state.lifecycle.value, "state": public,
                "session": ({"session_id": session.session_id, "target_instance_id": session.target_instance_id,
                             "backend_contract_version": session.backend_contract_version} if session else None),
                "revision": session.state_revision if session else None,
                "target": ({"target_id": target.target_id, "provider_id": target.provider_id,
                            "target_version": target.target_version, "display_name": target.display_name,
                            "risk_class": target.risk_class.value} if target else None)}

    def actions(self):
        state = self._admit()
        rows = []
        observed, cancellable = False, False
        if state.session is not None:
            session, active, target, observed, cancellable = self._owner.describe_actions()
            if self._identity(session) != self._session_identity:
                raise RuntimeError("runtime_session_changed")
            if len(active.actions) > 128:
                raise ValueError("runtime_action_catalog_too_large")
            capabilities = {(item.capability_id, item.version): item for item in target.capabilities}
            for action in active.actions:
                capability = capabilities.get((action.capability_id, action.capability_version))
                rows.append({"action_id": action.action_id, "capability_id": action.capability_id,
                    "version": action.capability_version, "effect": capability.effect.value if capability else None,
                    "available": capability.available if capability else False,
                    "unavailable_reason": capability.unavailable_reason if capability else "capability_unavailable",
                    "payload_schema": _json_value(capability.command_payload_schema) if capability else None,
                    "safety": _json_value(capability.safety_metadata) if capability else {}})
        current = self._admit()
        return {"owner_id": self._owner_id, "session_id": current.session.session_id if current.session else None,
                "revision": current.session.state_revision if current.session else None,
                "observation_supported": observed, "cancel_supported": cancellable, "actions": rows}

    def describe(self):
        self._admit()
        return {"scope": "selected_runtime_session", "operations": {
            "snapshot": "read", "actions": "read", "submit_action": "execute",
            "command_status": "read", "cancel_command": "execute_if_owner_supported"},
            "write_precondition": "expected_revision", "max_payload_bytes": 65536,
            "opens_target": False, "unmount_stops_target": False}

    def submit_action(self, action_id, payload, *, expected_revision):
        state = self._admit()
        if state.session is None:
            raise RuntimeError("runtime_session_unavailable")
        if type(expected_revision) is not int or expected_revision < 0:
            raise ValueError("runtime_expected_revision_required")
        if type(payload) is not dict or len(json.dumps(payload, allow_nan=False).encode("utf-8")) > 65536:
            raise ValueError("runtime_invalid_payload")
        catalog = self.actions()
        row = next((item for item in catalog["actions"] if item["action_id"] == action_id), None)
        if row is None or not row["available"]:
            raise ValueError("runtime_action_unavailable")
        Draft202012Validator(row["payload_schema"]).validate(payload)
        # Never evict a pending/unknown command and silently lose its Stop scope.
        for identity, (_issued, retained) in tuple(self._commands.items()):
            if len(self._commands) < 64:
                break
            if retained.get("terminal") or retained.get("request_accepted") is False:
                del self._commands[identity]
        if len(self._commands) >= 64:
            raise RuntimeError("runtime_command_receipts_full")
        self._admit()
        command, ack = self._owner.submit_scoped_action(action_id, payload,
            expected_session=state.session, expected_revision=expected_revision,
            expected_generation=self._attachment_generation)
        # Retain the issued envelope, never an ACK-supplied arbitrary identity.
        valid = ack.command_id == command.command_id and ack.correlation_id == command.correlation_id
        receipt = {"owner_id": self._owner_id, "command_id": command.command_id,
            "correlation_id": command.correlation_id, "session_id": command.session.session_id,
            "target_instance_id": command.session.target_instance_id, "action_id": action_id,
            "status": ack.status.value, "ack_valid": valid, "revision": ack.resulting_state_revision,
            "owner_result_ref": ack.owner_result_ref if valid else None,
            "state": "unobserved", "terminal": False, "execution_verified": False,
            "request_accepted": ack.status.value in {"received", "accepted", "applied"} if valid else None,
            "observation_supported": catalog["observation_supported"], "cancel_supported": catalog["cancel_supported"],
            "error_code": "" if valid else "runtime_ack_identity_mismatch"}
        self._commands[command.command_id] = (command, receipt)
        return deepcopy(receipt)

    def _owned_command(self, command_id, correlation_id):
        self._admit()
        pair = self._commands.get(command_id)
        if pair is None or pair[0].correlation_id != correlation_id:
            raise ValueError("runtime_command_not_owned")
        return pair

    def command_status(self, command_id, correlation_id):
        command, receipt = self._owned_command(command_id, correlation_id)
        outcome = self._owner.command_operation(command, expected_generation=self._attachment_generation)
        self._admit()
        receipt.update(self._outcome(receipt, outcome))
        return deepcopy(receipt)

    def cancel_command(self, command_id, correlation_id, *, expected_revision):
        command, receipt = self._owned_command(command_id, correlation_id)
        outcome = self._owner.command_operation(command, cancel=True, expected_revision=expected_revision,
                                                expected_generation=self._attachment_generation)
        receipt.update(self._outcome(receipt, outcome))
        return deepcopy(receipt)

    @staticmethod
    def _outcome(receipt, outcome):
        result = deepcopy(receipt)
        if outcome is not None:
            terminal = outcome.state in {"completed", "failed", "cancelled"}
            result.update(state=outcome.state, cleanup_complete=outcome.cleanup_complete,
                terminal=terminal, execution_verified=terminal and outcome.state == "completed",
                result=_json_value(outcome.result), error_code=outcome.error_code,
                owner_result_ref=outcome.owner_result_ref or receipt["owner_result_ref"])
        return result
