from __future__ import annotations

import subprocess
import sys

import pytest

from runtime.control import (
    CORE_CONTRACT_VERSION,
    AckStatus,
    CapabilityEffect,
    CapabilityUnavailableError,
    ControlAck,
    ControlCapabilityDescriptor,
    ControlCommandEnvelope,
    OutOfOrderControlEventError,
    RuntimeControlEvent,
    RuntimeSessionRef,
    RuntimeTargetDescriptor,
    StaleStateRevisionError,
    TargetIdentityMismatchError,
    UnsupportedCapabilityError,
    validate_command_route,
    validate_next_event,
)


def _capability(
    *,
    available: bool = True,
) -> ControlCapabilityDescriptor:
    return ControlCapabilityDescriptor(
        capability_id="gui.runtime.stop",
        version="1.0",
        effect=CapabilityEffect.SIDE_EFFECTING,
        command_payload_schema={"type": "object", "additionalProperties": False},
        allowed_target_states=("starting", "running", "stopping"),
        available=available,
        unavailable_reason=None if available else "runner has no active process",
    )


def _target(
    capability: ControlCapabilityDescriptor | None = None,
) -> RuntimeTargetDescriptor:
    return RuntimeTargetDescriptor(
        target_kind="screph.gui_automation",
        target_instance_id="gui-runner-1",
        owner_id="automation_runtime.manager_gui",
        display_name="Automation Manager",
        state_schema_version="1.0",
        capabilities=(() if capability is None else (capability,)),
    )


def _session(*, revision: int = 4) -> RuntimeSessionRef:
    return RuntimeSessionRef(
        target_instance_id="gui-runner-1",
        session_id="session-1",
        state_revision=revision,
        backend_contract_version=CORE_CONTRACT_VERSION,
    )


def _command(
    session: RuntimeSessionRef,
    *,
    capability_version: str = "1.0",
) -> ControlCommandEnvelope:
    return ControlCommandEnvelope(
        command_id="command-1",
        correlation_id="ui-action-1",
        session=session,
        capability_id="gui.runtime.stop",
        capability_version=capability_version,
        expected_state_revision=session.state_revision,
    )


def test_command_and_capability_keep_owned_nested_values():
    schema = {"properties": {"target": {"enum": ["original"]}}}
    capability = ControlCapabilityDescriptor(
        capability_id="configure", version="1", effect=CapabilityEffect.SIDE_EFFECTING,
        command_payload_schema=schema,
    )
    payload = {"target": {"path": ["original"]}}
    from dataclasses import replace

    command = replace(_command(_session()), payload=payload)
    schema["properties"]["target"]["enum"].append("changed")
    payload["target"]["path"][0] = "changed"
    assert capability.command_payload_schema["properties"]["target"]["enum"] == ("original",)
    assert command.payload["target"]["path"] == ("original",)
    with pytest.raises(TypeError):
        command.payload["target"]["path"] = ("changed",)


def test_runtime_control_import_has_no_gui_cv_or_automation_side_effects():
    code = """
import sys
import runtime.control

blocked_prefixes = (
    "PySide6",
    "cv2",
    "automation_runtime",
    "vision",
)
loaded = sorted(
    name for name in sys.modules
    if name.startswith(blocked_prefixes)
)
if loaded:
    raise SystemExit("unexpected runtime-control imports: " + ", ".join(loaded))
"""
    result = subprocess.run(
        [sys.executable, "-c", code],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr or result.stdout


def test_command_route_requires_exact_capability_version_and_revision():
    target = _target(_capability())
    session = _session()
    command = _command(session)

    resolved = validate_command_route(
        target,
        command,
        actual_state_revision=session.state_revision,
    )

    assert resolved.capability_id == "gui.runtime.stop"
    assert resolved.version == "1.0"

    with pytest.raises(StaleStateRevisionError) as stale:
        validate_command_route(target, command, actual_state_revision=5)
    assert stale.value.expected_revision == 4
    assert stale.value.actual_revision == 5

    with pytest.raises(UnsupportedCapabilityError):
        validate_command_route(
            target,
            _command(session, capability_version="2.0"),
            actual_state_revision=4,
        )


def test_unavailable_capability_fails_closed_with_owner_reason():
    target = _target(_capability(available=False))
    command = _command(_session())

    with pytest.raises(CapabilityUnavailableError, match="no active process"):
        validate_command_route(target, command, actual_state_revision=4)


def test_command_for_another_target_is_rejected():
    foreign_session = RuntimeSessionRef(
        target_instance_id="other-target",
        session_id="session-1",
        state_revision=4,
        backend_contract_version=CORE_CONTRACT_VERSION,
    )

    with pytest.raises(TargetIdentityMismatchError):
        validate_command_route(
            _target(_capability()),
            _command(foreign_session),
            actual_state_revision=4,
        )


def test_control_events_are_contiguous_and_session_scoped():
    session = _session()
    first = RuntimeControlEvent(
        target_instance_id=session.target_instance_id,
        session_id=session.session_id,
        sequence=1,
        event_type="state.changed",
    )
    validate_next_event(session, 0, first)

    with pytest.raises(OutOfOrderControlEventError):
        validate_next_event(
            session,
            1,
            RuntimeControlEvent(
                target_instance_id=session.target_instance_id,
                session_id=session.session_id,
                sequence=3,
                event_type="state.changed",
            ),
        )

    with pytest.raises(TargetIdentityMismatchError):
        validate_next_event(
            session,
            1,
            RuntimeControlEvent(
                target_instance_id=session.target_instance_id,
                session_id="old-session",
                sequence=2,
                event_type="state.changed",
            ),
        )


def test_acknowledgement_keeps_accepted_and_applied_distinct():
    accepted = ControlAck(
        command_id="command-1",
        correlation_id="ui-action-1",
        status=AckStatus.ACCEPTED,
        resulting_state_revision=4,
    )
    applied = ControlAck(
        command_id="command-1",
        correlation_id="ui-action-1",
        status=AckStatus.APPLIED,
        resulting_state_revision=5,
    )

    assert accepted.status is AckStatus.ACCEPTED
    assert applied.status is AckStatus.APPLIED
    assert accepted.resulting_state_revision < applied.resulting_state_revision
