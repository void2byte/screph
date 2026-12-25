"""Qt-free contracts for bounded, exact controlled process execution."""

from __future__ import annotations

import hashlib
import math
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping

PROCESS_HOST_CONTRACT_VERSION = "1.0"
PROCESS_PROTOCOL_VERSION = "screph.process.v1"
MAX_PROCESS_ARGUMENTS = 256
MAX_PROCESS_ARGUMENT_CHARS = 32_768
MAX_PROCESS_ENVIRONMENT_ENTRIES = 256
MAX_PROCESS_ENVIRONMENT_VALUE_CHARS = 32_768
MAX_PROCESS_OUTPUT_BYTES = 16 * 1024 * 1024
MAX_PROCESS_PROTOCOL_LINE_BYTES = 1024 * 1024
MAX_PROCESS_SUBJECT_BYTES = 16 * 1024 * 1024

_SHA256_RE = re.compile(r"sha256:[0-9a-f]{64}")
# Environment mappings are passed directly to the process API, not a shell.
# Windows supplies names such as ProgramFiles(x86); identifier-only validation
# rejects valid inherited process environments.
_ENVIRONMENT_NAME_RE = re.compile(r"[^=\x00-\x1f]+")


class ProcessHostContractError(ValueError):
    """A process request or receipt is incomplete or ambiguous."""


class ProcessProtocolMode(str, Enum):
    RAW = "raw"
    RAW_DUPLEX = "raw_duplex"
    NDJSON_V1 = "ndjson_v1"


class ProcessStream(str, Enum):
    STDOUT = "stdout"
    STDERR = "stderr"


class ProcessTerminalState(str, Enum):
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    TIMED_OUT = "timed_out"
    PROTOCOL_ERROR = "protocol_error"


def _required_text(value: object, field_name: str, *, limit: int = 4096) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ProcessHostContractError(f"{field_name} must be a non-empty string")
    normalized = value.strip()
    if "\0" in normalized or len(normalized) > limit:
        raise ProcessHostContractError(f"{field_name} is invalid")
    return normalized


def _absolute_path(
    value: object, field_name: str, *, resolve_symlinks: bool = True,
) -> str:
    normalized = _required_text(value, field_name, limit=32_768)
    path = Path(normalized)
    if not path.is_absolute():
        raise ProcessHostContractError(f"{field_name} must be absolute")
    # A virtual environment's Python may link to the base interpreter. Its
    # selected path determines the environment used by Python at startup.
    return str(path.resolve(strict=False) if resolve_symlinks else path.absolute())


def _sha256(value: object, field_name: str) -> str:
    normalized = _required_text(value, field_name, limit=71).lower()
    if _SHA256_RE.fullmatch(normalized) is None:
        raise ProcessHostContractError(f"{field_name} must be an exact sha256 digest")
    return normalized


def _positive_limit(value: object, field_name: str, maximum: int) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or value <= 0
        or value > maximum
    ):
        raise ProcessHostContractError(f"{field_name} must be in 1..{maximum}")
    return value


def _portable(value: object, field_name: str, *, depth: int = 0) -> object:
    if depth > 16:
        raise ProcessHostContractError(f"{field_name} exceeds the nesting limit")
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ProcessHostContractError(f"{field_name} contains a non-finite number")
        return value
    if isinstance(value, Mapping):
        if any(not isinstance(key, str) for key in value):
            raise ProcessHostContractError(f"{field_name} mapping keys must be strings")
        return MappingProxyType(
            {
                key: _portable(item, f"{field_name}.{key}", depth=depth + 1)
                for key, item in value.items()
            }
        )
    if isinstance(value, (tuple, list)):
        return tuple(
            _portable(item, f"{field_name}[{index}]", depth=depth + 1)
            for index, item in enumerate(value)
        )
    raise ProcessHostContractError(
        f"{field_name} contains unsupported {type(value).__name__}"
    )


def _portable_mapping(
    value: Mapping[str, Any],
    field_name: str,
) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ProcessHostContractError(f"{field_name} must be a mapping")
    portable = _portable(value, field_name)
    if not isinstance(portable, Mapping):
        raise ProcessHostContractError(f"{field_name} must remain a mapping")
    return portable


def _aware_datetime(value: datetime, field_name: str) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ProcessHostContractError(f"{field_name} must be timezone-aware")
    return value


@dataclass(frozen=True, slots=True)
class ProcessSubjectRef:
    subject_id: str
    subject_revision: str
    file_path: str
    digest: str
    media_type: str = "text/x-python"

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "subject_id",
            _required_text(self.subject_id, "subject_id", limit=512),
        )
        object.__setattr__(
            self,
            "subject_revision",
            _required_text(
                self.subject_revision,
                "subject_revision",
                limit=512,
            ),
        )
        object.__setattr__(
            self,
            "file_path",
            _absolute_path(self.file_path, "file_path"),
        )
        object.__setattr__(self, "digest", _sha256(self.digest, "digest"))
        object.__setattr__(
            self,
            "media_type",
            _required_text(self.media_type, "media_type", limit=256),
        )


@dataclass(frozen=True, slots=True)
class ProcessLaunchSpec:
    launch_id: str
    executable: str
    argv: tuple[str, ...]
    cwd: str
    subject: ProcessSubjectRef
    subject_payload: bytes | None = None
    inherited_environment: tuple[str, ...] = ()
    environment: Mapping[str, str] = field(default_factory=dict)
    protocol_mode: ProcessProtocolMode = ProcessProtocolMode.RAW
    timeout_seconds: float | None = None
    stop_grace_seconds: float = 3.0
    stdout_limit_bytes: int = 1024 * 1024
    stderr_limit_bytes: int = 1024 * 1024
    protocol_line_limit_bytes: int = 256 * 1024
    linux_session_containment: bool = False
    contract_version: str = PROCESS_HOST_CONTRACT_VERSION

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "launch_id",
            _required_text(self.launch_id, "launch_id", limit=512),
        )
        object.__setattr__(
            self,
            "executable",
            _absolute_path(self.executable, "executable", resolve_symlinks=False),
        )
        object.__setattr__(self, "cwd", _absolute_path(self.cwd, "cwd"))
        if not isinstance(self.subject, ProcessSubjectRef):
            raise ProcessHostContractError("subject must be a ProcessSubjectRef")
        subject_payload = self.subject_payload
        if subject_payload is not None:
            if not isinstance(subject_payload, bytes):
                raise ProcessHostContractError("subject_payload must be bytes")
            if len(subject_payload) > MAX_PROCESS_SUBJECT_BYTES:
                raise ProcessHostContractError("subject_payload exceeds the byte limit")
            payload_digest = "sha256:" + hashlib.sha256(subject_payload).hexdigest()
            if payload_digest != self.subject.digest:
                raise ProcessHostContractError(
                    "subject_payload does not match the exact subject digest"
                )
        argv = tuple(self.argv)
        if len(argv) > MAX_PROCESS_ARGUMENTS:
            raise ProcessHostContractError("argv exceeds the argument limit")
        normalized_argv = []
        total_argument_chars = 0
        for index, value in enumerate(argv):
            if not isinstance(value, str) or "\0" in value:
                raise ProcessHostContractError(f"argv[{index}] must be text")
            total_argument_chars += len(value)
            normalized_argv.append(value)
        if total_argument_chars > MAX_PROCESS_ARGUMENT_CHARS:
            raise ProcessHostContractError("argv exceeds the character limit")
        object.__setattr__(self, "argv", tuple(normalized_argv))

        inherited = tuple(self.inherited_environment)
        normalized_inherited = []
        seen_names: set[str] = set()
        for name in inherited:
            normalized = _environment_name(name, "inherited_environment")
            identity = _environment_name_identity(normalized)
            if identity in seen_names:
                raise ProcessHostContractError(
                    "inherited_environment contains duplicate names"
                )
            seen_names.add(identity)
            normalized_inherited.append(normalized)
        environment = dict(self.environment)
        if len(environment) + len(normalized_inherited) > (
            MAX_PROCESS_ENVIRONMENT_ENTRIES
        ):
            raise ProcessHostContractError("environment exceeds the entry limit")
        normalized_environment: dict[str, str] = {}
        explicit_names: set[str] = set()
        for raw_name, raw_value in environment.items():
            name = _environment_name(raw_name, "environment")
            identity = _environment_name_identity(name)
            if identity in explicit_names:
                raise ProcessHostContractError(
                    "environment contains duplicate names"
                )
            if not isinstance(raw_value, str) or "\0" in raw_value:
                raise ProcessHostContractError(f"environment.{name} must be text")
            if len(raw_value) > MAX_PROCESS_ENVIRONMENT_VALUE_CHARS:
                raise ProcessHostContractError(
                    f"environment.{name} exceeds the value limit"
                )
            explicit_names.add(identity)
            normalized_environment[name] = raw_value
        object.__setattr__(
            self,
            "inherited_environment",
            tuple(normalized_inherited),
        )
        object.__setattr__(
            self,
            "environment",
            MappingProxyType(normalized_environment),
        )
        try:
            protocol_mode = ProcessProtocolMode(self.protocol_mode)
        except (TypeError, ValueError) as exc:
            raise ProcessHostContractError(
                f"unsupported protocol_mode: {self.protocol_mode}"
            ) from exc
        object.__setattr__(self, "protocol_mode", protocol_mode)
        if type(self.linux_session_containment) is not bool:
            raise ProcessHostContractError("linux_session_containment must be a boolean")
        if subject_payload is not None and protocol_mode is not ProcessProtocolMode.RAW:
            raise ProcessHostContractError("subject_payload requires raw protocol mode")
        if self.timeout_seconds is not None:
            timeout = _finite_seconds(
                self.timeout_seconds,
                "timeout_seconds",
                minimum=0.01,
                maximum=86_400.0,
            )
            object.__setattr__(self, "timeout_seconds", timeout)
        object.__setattr__(
            self,
            "stop_grace_seconds",
            _finite_seconds(
                self.stop_grace_seconds,
                "stop_grace_seconds",
                minimum=0.0,
                maximum=60.0,
            ),
        )
        for field_name in ("stdout_limit_bytes", "stderr_limit_bytes"):
            object.__setattr__(
                self,
                field_name,
                _positive_limit(
                    getattr(self, field_name),
                    field_name,
                    MAX_PROCESS_OUTPUT_BYTES,
                ),
            )
        object.__setattr__(
            self,
            "protocol_line_limit_bytes",
            _positive_limit(
                self.protocol_line_limit_bytes,
                "protocol_line_limit_bytes",
                MAX_PROCESS_PROTOCOL_LINE_BYTES,
            ),
        )
        if self.contract_version != PROCESS_HOST_CONTRACT_VERSION:
            raise ProcessHostContractError(
                f"unsupported process host contract: {self.contract_version}"
            )


def _environment_name_identity(name: str) -> str:
    # Match the process API's identity rules, as used by the host environment
    # builder. Linux permits distinct names such as HTTP_PROXY and http_proxy.
    return name.casefold() if sys.platform == "win32" else name


def _environment_name(value: object, field_name: str) -> str:
    normalized = _required_text(value, field_name, limit=256)
    if _ENVIRONMENT_NAME_RE.fullmatch(normalized) is None:
        raise ProcessHostContractError(
            f"{field_name} contains an invalid environment name"
        )
    return normalized


def _finite_seconds(
    value: object,
    field_name: str,
    *,
    minimum: float,
    maximum: float,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ProcessHostContractError(f"{field_name} must be numeric")
    normalized = float(value)
    if not math.isfinite(normalized) or not minimum <= normalized <= maximum:
        raise ProcessHostContractError(f"{field_name} must be in {minimum}..{maximum}")
    return normalized


@dataclass(frozen=True, slots=True)
class ProcessTerminalReceipt:
    launch_id: str
    subject_id: str
    subject_revision: str
    subject_digest: str
    state: ProcessTerminalState
    exit_code: int
    started_at: datetime
    completed_at: datetime
    duration_ms: int
    stdout_tail: str
    stderr_tail: str
    stdout_total_bytes: int
    stderr_total_bytes: int
    stdout_truncated: bool
    stderr_truncated: bool
    containment: str
    process_tree_cleanup: str
    process_tree_cleanup_error: str = ""
    protocol_terminal_status: str = ""
    protocol_terminal_summary: str = ""
    protocol_result: Mapping[str, Any] = field(default_factory=dict)
    protocol_error: str = ""
    stop_requested: bool = False
    stop_reason: str = ""
    forced_termination: bool = False
    contract_version: str = PROCESS_HOST_CONTRACT_VERSION

    def __post_init__(self) -> None:
        for field_name in (
            "launch_id",
            "subject_id",
            "subject_revision",
            "containment",
            "process_tree_cleanup",
        ):
            object.__setattr__(
                self,
                field_name,
                _required_text(getattr(self, field_name), field_name, limit=512),
            )
        object.__setattr__(
            self,
            "subject_digest",
            _sha256(self.subject_digest, "subject_digest"),
        )
        try:
            state = ProcessTerminalState(self.state)
        except (TypeError, ValueError) as exc:
            raise ProcessHostContractError(
                f"unsupported terminal state: {self.state}"
            ) from exc
        object.__setattr__(self, "state", state)
        if isinstance(self.exit_code, bool) or not isinstance(self.exit_code, int):
            raise ProcessHostContractError("exit_code must be an integer")
        started = _aware_datetime(self.started_at, "started_at")
        completed = _aware_datetime(self.completed_at, "completed_at")
        if completed < started:
            raise ProcessHostContractError("completed_at precedes started_at")
        if (
            isinstance(self.duration_ms, bool)
            or not isinstance(self.duration_ms, int)
            or self.duration_ms < 0
        ):
            raise ProcessHostContractError("duration_ms must be non-negative")
        for field_name in ("stdout_total_bytes", "stderr_total_bytes"):
            value = getattr(self, field_name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ProcessHostContractError(f"{field_name} must be non-negative")
        for field_name in (
            "stdout_truncated",
            "stderr_truncated",
            "stop_requested",
            "forced_termination",
        ):
            if not isinstance(getattr(self, field_name), bool):
                raise ProcessHostContractError(f"{field_name} must be boolean")
        for field_name in (
            "stdout_tail",
            "stderr_tail",
            "protocol_terminal_status",
            "protocol_terminal_summary",
            "protocol_error",
            "stop_reason",
            "process_tree_cleanup_error",
        ):
            value = getattr(self, field_name)
            if not isinstance(value, str):
                raise ProcessHostContractError(f"{field_name} must be text")
        object.__setattr__(
            self,
            "protocol_result",
            _portable_mapping(self.protocol_result, "protocol_result"),
        )
        if self.contract_version != PROCESS_HOST_CONTRACT_VERSION:
            raise ProcessHostContractError(
                f"unsupported receipt contract: {self.contract_version}"
            )

    def to_document(self) -> dict[str, Any]:
        return {
            "contract_version": self.contract_version,
            "launch_id": self.launch_id,
            "subject_id": self.subject_id,
            "subject_revision": self.subject_revision,
            "subject_digest": self.subject_digest,
            "state": self.state.value,
            "exit_code": self.exit_code,
            "started_at": self.started_at.isoformat(),
            "completed_at": self.completed_at.isoformat(),
            "duration_ms": self.duration_ms,
            "stdout_tail": self.stdout_tail,
            "stderr_tail": self.stderr_tail,
            "stdout_total_bytes": self.stdout_total_bytes,
            "stderr_total_bytes": self.stderr_total_bytes,
            "stdout_truncated": self.stdout_truncated,
            "stderr_truncated": self.stderr_truncated,
            "containment": self.containment,
            "process_tree_cleanup": self.process_tree_cleanup,
            "process_tree_cleanup_error": self.process_tree_cleanup_error,
            "protocol_terminal_status": self.protocol_terminal_status,
            "protocol_terminal_summary": self.protocol_terminal_summary,
            "protocol_result": _mutable(self.protocol_result),
            "protocol_error": self.protocol_error,
            "stop_requested": self.stop_requested,
            "stop_reason": self.stop_reason,
            "forced_termination": self.forced_termination,
        }


def _mutable(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(key): _mutable(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_mutable(item) for item in value]
    return value


__all__ = [
    "MAX_PROCESS_ARGUMENTS",
    "MAX_PROCESS_ENVIRONMENT_ENTRIES",
    "MAX_PROCESS_OUTPUT_BYTES",
    "MAX_PROCESS_PROTOCOL_LINE_BYTES",
    "MAX_PROCESS_SUBJECT_BYTES",
    "PROCESS_HOST_CONTRACT_VERSION",
    "PROCESS_PROTOCOL_VERSION",
    "ProcessHostContractError",
    "ProcessLaunchSpec",
    "ProcessProtocolMode",
    "ProcessStream",
    "ProcessSubjectRef",
    "ProcessTerminalReceipt",
    "ProcessTerminalState",
]
