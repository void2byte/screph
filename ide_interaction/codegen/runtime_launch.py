"""Build one exact controlled launch request for generated Python code."""

from __future__ import annotations

import copy
import hashlib
import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from runtime.process_host import (
    MAX_PROCESS_ARGUMENTS,
    ProcessLaunchSpec,
    ProcessProtocolMode,
    ProcessSubjectRef,
)
from runtime.process_host.contracts import MAX_PROCESS_ARGUMENT_CHARS
from screph_process.messages import translate


class FinalCodeLaunchSpecError(RuntimeError):
    """The generated-code artifact cannot be bound to an exact runtime."""


@dataclass(frozen=True)
class RuntimeDependencySettingsSnapshot:
    """Immutable settings facade safe to pass into background preflight."""

    components: dict[str, object]
    error: str = ""

    def get_setting(self, key, default=None, expected_type=None):
        if self.error:
            raise RuntimeError(self.error)
        if key != "runtime_dependencies.components":
            raise KeyError(f"Unsupported Final Code runtime setting: {key}")
        value = copy.deepcopy(self.components)
        if expected_type is not None and not isinstance(value, expected_type):
            raise TypeError(
                "runtime_dependencies.components has an invalid snapshot type"
            )
        return value


_PORTABLE_ENVIRONMENT_NAMES = (
    "PATH",
    "HOME",
    "TMPDIR",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
)
_WINDOWS_ENVIRONMENT_NAMES = (
    "SystemRoot",
    "WINDIR",
    "ComSpec",
    "PATHEXT",
    "TEMP",
    "TMP",
    "USERPROFILE",
    "HOMEDRIVE",
    "HOMEPATH",
    "LOCALAPPDATA",
    "APPDATA",
)
_FIXED_PYTHON_ENVIRONMENT = {
    "PYTHONIOENCODING": "utf-8",
    "PYTHONUTF8": "1",
    "PYTHONUNBUFFERED": "1",
}

_PYTHON_FINAL_CODE_BOOTSTRAP = """\
import hashlib
import os
import sys

source_path = sys.argv[1]
expected_digest = sys.argv[2]
source = sys.stdin.buffer.read()
actual_digest = "sha256:" + hashlib.sha256(source).hexdigest()
if actual_digest != expected_digest:
    raise SystemExit(
        f"Final Code payload digest mismatch: {actual_digest} != {expected_digest}"
    )
sys.argv = [source_path, *sys.argv[3:]]
if not sys.flags.safe_path:
    sys.path[0] = os.path.dirname(source_path)
namespace = {
    "__name__": "__main__",
    "__file__": source_path,
    "__package__": None,
    "__cached__": None,
    "__spec__": None,
}
exec(compile(source, source_path, "exec"), namespace, namespace)
"""


def snapshot_python_final_code_environment(
    source: Mapping[str, str] | None = None,
) -> Mapping[str, str]:
    """Freeze the non-secret environment allowlist used by a later preflight."""

    return MappingProxyType(_controlled_environment(source))


def snapshot_runtime_dependency_settings(
    settings_manager,
) -> RuntimeDependencySettingsSnapshot | None:
    """Freeze only the settings required by Final Code runtime selection."""

    if settings_manager is None:
        return None
    getter = getattr(settings_manager, "get_setting", None)
    if not callable(getter):
        return RuntimeDependencySettingsSnapshot(
            {},
            "Settings manager has no get_setting method for Final Code preflight.",
        )
    try:
        value = getter(
            "runtime_dependencies.components",
            {},
            expected_type=dict,
        )
        if not isinstance(value, dict):
            raise TypeError("runtime_dependencies.components must be a dictionary")
        return RuntimeDependencySettingsSnapshot(copy.deepcopy(value))
    except Exception as exc:
        return RuntimeDependencySettingsSnapshot(
            {},
            f"Runtime dependency settings could not be snapshotted: {exc}",
        )


def build_python_final_code_launch_spec(
    script_path: str | Path,
    *,
    settings_manager=None,
    python_command: Sequence[str] | None = None,
    script_arguments: Sequence[str] = (),
    environment_source: Mapping[str, str] | None = None,
) -> ProcessLaunchSpec:
    """Freeze a Python artifact, interpreter and minimal environment.

    ``python_command`` is an explicit composition seam for a caller that already
    owns interpreter selection.  Normal application composition leaves it unset
    and follows the saved project environment contract.  Only when no project
    contract exists is the configured ``script.runtime`` component consulted.
    ``script_arguments`` are frozen literal arguments for the program, never
    interpreter options or shell text. Source identity remains its byte digest;
    the runtime profile additionally binds the complete argv.
    """

    try:
        path = Path(script_path).expanduser().resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise FinalCodeLaunchSpecError(
            f"Generated code artifact is unavailable: {script_path}"
        ) from exc
    if not path.is_file():
        raise FinalCodeLaunchSpecError(
            f"Generated code artifact is not a file: {path}"
        )
    if path.suffix.casefold() != ".py":
        raise FinalCodeLaunchSpecError(
            f"Final-code Python target requires a .py artifact: {path}"
        )

    command = (
        _normalize_python_command(python_command)
        if python_command is not None
        else resolve_python_command(path, settings_manager=settings_manager)
    )
    executable = _resolve_executable(command[0])
    arguments = _normalize_script_arguments(script_arguments)
    source = _read_source(path)
    digest = hashlib.sha256(source).hexdigest()
    path_identity = hashlib.sha256(
        os.path.normcase(str(path)).encode("utf-8")
    ).hexdigest()
    subject_id = f"final-code:{path_identity}"
    revision = f"sha256:{digest}"
    launch_id = f"final-code:{path_identity[:16]}:{digest[:16]}"
    argv = (
        *command[1:], "-u", "-c", _PYTHON_FINAL_CODE_BOOTSTRAP,
        str(path), revision, *arguments,
    )
    if (len(argv) > MAX_PROCESS_ARGUMENTS
            or sum(len(value) for value in argv) > MAX_PROCESS_ARGUMENT_CHARS):
        raise FinalCodeLaunchSpecError("Final Code arguments exceed process limits")
    if arguments:
        argument_digest = hashlib.sha256(
            json.dumps(arguments, ensure_ascii=True).encode("utf-8")
        ).hexdigest()
        launch_id += f":{argument_digest[:16]}"

    return ProcessLaunchSpec(
        launch_id=launch_id,
        executable=str(executable),
        argv=argv,
        cwd=str(path.parent),
        subject=ProcessSubjectRef(
            subject_id=subject_id,
            subject_revision=revision,
            file_path=str(path),
            digest=revision,
        ),
        subject_payload=source,
        environment=_controlled_environment(environment_source),
        protocol_mode=ProcessProtocolMode.RAW,
        timeout_seconds=None,
        stop_grace_seconds=3.0,
        stdout_limit_bytes=1024 * 1024,
        stderr_limit_bytes=1024 * 1024,
    )


def _normalize_script_arguments(arguments: Sequence[str]) -> tuple[str, ...]:
    if isinstance(arguments, (str, bytes)) or not isinstance(arguments, Sequence):
        raise FinalCodeLaunchSpecError("Script arguments must be a sequence of text")
    values = tuple(arguments)
    if len(values) > MAX_PROCESS_ARGUMENTS:
        raise FinalCodeLaunchSpecError("Script arguments exceed process limits")
    for index, value in enumerate(values):
        if not isinstance(value, str) or "\0" in value:
            raise FinalCodeLaunchSpecError(f"Script argument {index} must be text without NUL")
    return values


def resolve_python_command(path: Path, *, settings_manager) -> tuple[str, ...]:
    """Resolve the authoritative project/runtime interpreter for Code consumers."""
    from screen_selector.selector.persistence.project_python_environment_adapter import (
        ProjectPythonEnvironmentError,
        project_python_command_for_path,
    )

    try:
        project_command = project_python_command_for_path(path)
    except ProjectPythonEnvironmentError as exc:
        raise FinalCodeLaunchSpecError(
            "The project Python environment contract is present but not ready. "
            "Repair it in project save settings before running final code."
        ) from exc
    if project_command is not None:
        return _normalize_python_command(project_command)

    from runtime.dependencies import RuntimeDependencyService
    from runtime.dependencies.service import RuntimeDependencyServiceError

    try:
        command = RuntimeDependencyService(
            settings_manager=settings_manager
        ).python_command_for_component("script.runtime")
    except RuntimeDependencyServiceError as exc:
        raise FinalCodeLaunchSpecError(
            translate(
                "CodeIntegrationMessages",
                "The project has no Python environment contract and script.runtime is not "
                "ready. Install or repair it in раздел «Зависимости».",
            )
        ) from exc
    return _normalize_python_command(command)


def _normalize_python_command(command: Sequence[str]) -> tuple[str, ...]:
    if isinstance(command, (str, bytes)):
        raise FinalCodeLaunchSpecError("Python command must be a sequence of arguments")
    values = tuple(command)
    if not values:
        raise FinalCodeLaunchSpecError("Python command must not be empty")
    for index, value in enumerate(values):
        if not isinstance(value, str) or not value or "\0" in value:
            raise FinalCodeLaunchSpecError(
                f"Python command argument {index} is invalid"
            )
    return values


def _resolve_executable(value: str) -> Path:
    candidate = Path(value).expanduser()
    if not candidate.is_absolute():
        raise FinalCodeLaunchSpecError(
            "The selected Python runtime did not provide an absolute executable path"
        )
    try:
        executable = candidate.absolute()
        executable.stat()
    except (OSError, RuntimeError) as exc:
        raise FinalCodeLaunchSpecError(
            f"The selected Python executable is unavailable: {candidate}"
        ) from exc
    if not executable.is_file():
        raise FinalCodeLaunchSpecError(
            f"The selected Python executable is not a file: {executable}"
        )
    return executable


def _read_source(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError as exc:
        raise FinalCodeLaunchSpecError(
            f"Generated code artifact could not be read: {path}"
        ) from exc


def _controlled_environment(
    source: Mapping[str, str] | None,
) -> dict[str, str]:
    raw = os.environ if source is None else source
    if not isinstance(raw, Mapping):
        raise FinalCodeLaunchSpecError("environment_source must be a mapping")
    by_identity: dict[str, tuple[str, str]] = {}
    for name, value in raw.items():
        if not isinstance(name, str) or not isinstance(value, str):
            continue
        by_identity[name.casefold()] = (name, value)

    requested = list(_PORTABLE_ENVIRONMENT_NAMES)
    if os.name == "nt":
        requested.extend(_WINDOWS_ENVIRONMENT_NAMES)
    environment: dict[str, str] = {}
    selected_identities: set[str] = set()
    for requested_name in requested:
        identity = requested_name.casefold()
        selected = by_identity.get(identity)
        if selected is None or identity in selected_identities:
            continue
        name, value = selected
        environment[name] = value
        selected_identities.add(identity)
    for name, value in _FIXED_PYTHON_ENVIRONMENT.items():
        for existing in tuple(environment):
            if existing.casefold() == name.casefold():
                del environment[existing]
        environment[name] = value
    return environment


__all__ = [
    "FinalCodeLaunchSpecError",
    "RuntimeDependencySettingsSnapshot",
    "build_python_final_code_launch_spec",
    "resolve_python_command",
    "snapshot_python_final_code_environment",
    "snapshot_runtime_dependency_settings",
]
