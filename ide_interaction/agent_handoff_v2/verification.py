"""Runtime-aware verification contracts and a bounded host executor."""

from __future__ import annotations

import os
import stat
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Any, Mapping

from .errors import InvalidContractError

MAX_VERIFICATION_OUTPUT_CHARS = 16_384
MAX_VERIFICATION_OUTPUT_BYTES = 64 * 1024
MAX_VERIFICATION_SOURCE_BYTES = 4 * 1024 * 1024
DEFAULT_VERIFICATION_TIMEOUT_SECONDS = 60
PYTHON_SYNTAX_CHECK_SCRIPT = (
    "from pathlib import Path; import sys; "
    "p=Path(sys.argv[1]); "
    f"n=p.stat().st_size; limit={MAX_VERIFICATION_SOURCE_BYTES}; "
    "data=p.open('rb').read(limit+1); "
    "n==len(data) and n<=limit or "
    "(_ for _ in ()).throw(ValueError('verification source changed or exceeds limit')); "
    "compile(data, str(p), 'exec')"
)


def _is_windows_store_stub(path: Path) -> bool:
    normalized = str(path).replace("\\", "/").casefold()
    return "/microsoft/windowsapps/" in normalized


def verification_python_command(workspace, settings_manager):
    """An explicit project environment takes precedence and cannot fall back if broken."""
    from screen_selector.selector.persistence.project_python_environment_adapter import project_python_command_for_path
    from runtime.dependencies import RuntimeDependencyService
    command = project_python_command_for_path(workspace)
    return command if command is not None else RuntimeDependencyService(
        settings_manager=settings_manager).python_command_for_component("script.runtime")


@dataclass(frozen=True)
class VerificationResolution:
    contract: dict[str, Any]

    @property
    def available(self) -> bool:
        return self.contract.get("kind") == "command"


class VerificationCommandResolver:
    """Resolve verification only from the configured managed runtime."""

    def __init__(self, *, settings_manager=None) -> None:
        self.settings_manager = settings_manager

    def resolve(
        self,
        *,
        language: str,
        primary_file: str,
        workspace: Path,
    ) -> VerificationResolution:
        normalized_language = str(language or "").strip().casefold()
        normalized_primary = str(primary_file or "").replace("\\", "/").strip()
        workspace_path = Path(workspace).resolve()
        if (
            not normalized_primary
            or Path(normalized_primary).is_absolute()
            or PureWindowsPath(normalized_primary).drive
            or ".." in Path(normalized_primary).parts
        ):
            raise InvalidContractError(
                "verification primary file must be workspace-relative"
            )
        if normalized_language not in {"python", "py"}:
            return self._unavailable(
                f"No host verifier is configured for language {normalized_language!r}."
            )
        try:
            command = verification_python_command(workspace_path, self.settings_manager)
            if len(command) != 1:
                raise ValueError("script.runtime must resolve to one executable")
            executable = Path(str(command[0])).expanduser().absolute()
            executable.stat()
            if not executable.is_file() or _is_windows_store_stub(executable):
                raise ValueError(
                    "script.runtime resolved to an unavailable WindowsApps stub"
                )
            if not workspace_path.is_dir():
                raise ValueError("verification workspace does not exist")
        except Exception as exc:
            return self._unavailable(
                f"script.runtime is not ready: {str(exc)[:1024]}"
            )
        return VerificationResolution(
            contract={
                "kind": "command",
                "purpose": "python_syntax_compile",
                "argv": [
                    str(executable),
                    "-I",
                    "-S",
                    "-B",
                    "-c",
                    PYTHON_SYNTAX_CHECK_SCRIPT,
                    normalized_primary,
                ],
                "cwd": "workspace://",
                "timeout_seconds": DEFAULT_VERIFICATION_TIMEOUT_SECONDS,
                "required": True,
            }
        )

    @staticmethod
    def _unavailable(reason: str) -> VerificationResolution:
        return VerificationResolution(
            contract={
                "kind": "unavailable",
                "code": "verification_unavailable",
                "reason": str(reason or "verification is unavailable")[:2048],
                "required": False,
            }
        )


class HostVerificationExecutor:
    """Execute only the narrow command shape emitted by the resolver."""

    def __init__(self, *, workspace: Path, settings_manager=None) -> None:
        self.workspace = Path(workspace).resolve(strict=True)
        self.settings_manager = settings_manager
        if not self.workspace.is_dir():
            raise InvalidContractError("verification workspace is not a directory")

    def execute(
        self,
        *,
        task_target: Mapping[str, Any],
        verification: tuple[dict[str, Any], ...] | list[dict[str, Any]],
    ) -> tuple[dict[str, Any], ...]:
        results: list[dict[str, Any]] = []
        for item in verification:
            if item.get("kind") == "unavailable":
                results.append(
                    {
                        "kind": "unavailable",
                        "code": "verification_unavailable",
                        "reason": str(item.get("reason") or "")[:2048],
                        "required": False,
                    }
                )
                continue
            results.append(
                self._execute_command(task_target=task_target, item=item)
            )
        return tuple(results)

    def _execute_command(
        self,
        *,
        task_target: Mapping[str, Any],
        item: Mapping[str, Any],
    ) -> dict[str, Any]:
        argv = tuple(str(value) for value in item.get("argv") or ())
        primary_file = str(task_target.get("primary_file") or "")
        if (
            item.get("kind") != "command"
            or item.get("purpose") != "python_syntax_compile"
            or item.get("cwd") != "workspace://"
            or len(argv) != 7
            or argv[1:]
            != (
                "-I",
                "-S",
                "-B",
                "-c",
                PYTHON_SYNTAX_CHECK_SCRIPT,
                primary_file,
            )
        ):
            raise InvalidContractError(
                "host verification command is outside the allowed shape"
            )
        executable = Path(argv[0]).expanduser()
        if not executable.is_absolute():
            raise InvalidContractError(
                "host verification executable must be absolute"
            )
        executable = executable.absolute()
        executable.stat()
        configured_command = verification_python_command(self.workspace, self.settings_manager)
        if len(configured_command) != 1:
            raise InvalidContractError(
                "configured script.runtime is not one exact executable"
            )
        configured_executable = Path(configured_command[0]).expanduser().absolute()
        configured_executable.stat()
        if (
            not executable.is_file()
            or _is_windows_store_stub(executable)
            or executable != configured_executable
        ):
            raise InvalidContractError(
                "host verification executable is not a proven runtime"
            )
        argv = (str(executable), *argv[1:])
        timeout_seconds = int(item.get("timeout_seconds") or 0)
        if not 1 <= timeout_seconds <= 300:
            raise InvalidContractError("verification timeout is out of bounds")
        self._secure_primary_file(primary_file)
        with tempfile.TemporaryFile() as stdout_file, tempfile.TemporaryFile() as (
            stderr_file
        ):
            try:
                completed = subprocess.run(
                    list(argv),
                    cwd=str(self.workspace),
                    env=self._sanitized_environment(),
                    shell=False,
                    stdout=stdout_file,
                    stderr=stderr_file,
                    timeout=timeout_seconds,
                    check=False,
                )
                exit_code: int | None = int(completed.returncode)
                timed_out = False
            except subprocess.TimeoutExpired:
                exit_code = None
                timed_out = True
            stdout = self._read_bounded_output(stdout_file)
            stderr = self._read_bounded_output(stderr_file)
        return {
            "kind": "command_result",
            "purpose": "python_syntax_compile",
            "argv": list(argv),
            "cwd": "workspace://",
            "required": bool(item.get("required")),
            "exit_code": exit_code,
            "timed_out": timed_out,
            "stdout": stdout,
            "stderr": stderr,
            "passed": exit_code == 0 and not timed_out,
        }

    def _secure_primary_file(self, primary_file: str) -> Path:
        candidate = self.workspace / Path(primary_file)
        current = self.workspace
        for part in Path(primary_file).parts:
            current = current / part
            try:
                info = current.lstat()
            except FileNotFoundError as exc:
                raise InvalidContractError(
                    f"verification target does not exist: {primary_file}"
                ) from exc
            attributes = int(getattr(info, "st_file_attributes", 0) or 0)
            reparse_flag = int(
                getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0) or 0
            )
            if stat.S_ISLNK(info.st_mode) or (
                reparse_flag and attributes & reparse_flag
            ):
                raise InvalidContractError(
                    "verification target crosses a symlink or reparse point"
                )
        resolved = candidate.resolve(strict=True)
        if not resolved.is_relative_to(self.workspace) or not resolved.is_file():
            raise InvalidContractError(
                "verification target is outside the workspace or not a file"
            )
        size = resolved.stat().st_size
        if size < 0 or size > MAX_VERIFICATION_SOURCE_BYTES:
            raise InvalidContractError(
                "verification target exceeds the source byte limit"
            )
        return resolved

    @staticmethod
    def _read_bounded_output(stream) -> str:
        stream.seek(0)
        raw = stream.read(MAX_VERIFICATION_OUTPUT_BYTES + 1)
        text = raw[:MAX_VERIFICATION_OUTPUT_BYTES].decode(
            "utf-8",
            errors="replace",
        )
        if len(raw) > MAX_VERIFICATION_OUTPUT_BYTES:
            text += "\n... [truncated]"
        return text[:MAX_VERIFICATION_OUTPUT_CHARS]

    @staticmethod
    def _sanitized_environment() -> dict[str, str]:
        allowed = (
            "SystemRoot",
            "WINDIR",
            "TEMP",
            "TMP",
            "LANG",
            "LC_ALL",
        )
        environment = {
            key: value
            for key in allowed
            if (value := os.environ.get(key))
        }
        environment["PYTHONIOENCODING"] = "utf-8"
        environment["PYTHONUTF8"] = "1"
        return environment


__all__ = [
    "HostVerificationExecutor",
    "VerificationCommandResolver",
    "VerificationResolution",
    "PYTHON_SYNTAX_CHECK_SCRIPT",
]
