"""Optional owner-issued outcomes for exact Workbench control commands.

This port observes the existing executor; it never creates a queue or turns an
ACK, event name or result reference into proof of completed execution.
"""
from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol, runtime_checkable

from runtime.control import RuntimeSessionRef
from runtime.portable_values import freeze_portable_mapping


@dataclass(frozen=True, slots=True)
class RuntimeCommandOutcome:
    session: RuntimeSessionRef
    command_id: str
    correlation_id: str
    state: str
    cleanup_complete: bool
    result: Mapping[str, Any] = field(default_factory=dict)
    error_code: str = ""
    owner_result_ref: str | None = None

    def __post_init__(self):
        if not isinstance(self.session, RuntimeSessionRef):
            raise ValueError("runtime_command_session_required")
        if any(not isinstance(value, str) or not value.strip()
               for value in (self.command_id, self.correlation_id)):
            raise ValueError("runtime_command_identity_required")
        if self.state not in {"pending", "running", "completed", "failed", "cancelled"}:
            raise ValueError("runtime_command_state_invalid")
        if type(self.cleanup_complete) is not bool:
            raise ValueError("runtime_command_cleanup_required")
        if self.state in {"completed", "failed", "cancelled"} and not self.cleanup_complete:
            raise ValueError("runtime_command_terminal_requires_cleanup")
        if not isinstance(self.error_code, str):
            raise ValueError("runtime_command_error_code_invalid")
        if self.owner_result_ref is not None and (not isinstance(self.owner_result_ref, str) or not self.owner_result_ref.strip()):
            raise ValueError("runtime_command_result_ref_invalid")
        object.__setattr__(self, "result", freeze_portable_mapping(self.result, "runtime command result"))


@runtime_checkable
class RuntimeCommandOperations(Protocol):
    """Explicitly published by a handle; callers cannot discover a backend.

    Implementations own exact command/correlation validation and cancellation.
    A target-wide ``stop`` action does not implement this scoped cancel port.
    """
    @property
    def supports_cancel(self) -> bool: ...

    def command_status(self, session: RuntimeSessionRef, command_id: str,
                       correlation_id: str) -> RuntimeCommandOutcome: ...

    def cancel_command(self, session: RuntimeSessionRef, command_id: str,
                       correlation_id: str, *, expected_revision: int) -> RuntimeCommandOutcome: ...
