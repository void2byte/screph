"""Owned, cancellable shell-command execution for a Codegen workspace."""

from __future__ import annotations

import hashlib
import os
import shutil
import stat
import tempfile
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from runtime.process_host import (
    ControlledProcessHost,
    ProcessLaunchSpec,
    ProcessProtocolMode,
    ProcessSubjectRef,
    ProcessTerminalReceipt,
    ProcessTerminalState,
)


COMMAND_STOP_REASON = "workspace command cancelled"
_POLL_SECONDS = 0.05


@dataclass(frozen=True)
class WorkspaceCommandReceipt:
    shell: str
    receipt: ProcessTerminalReceipt

    @property
    def cancelled(self) -> bool:
        return self.receipt.state is ProcessTerminalState.CANCELLED


def run_workspace_command(
    *,
    workspace_root: Path,
    cwd: Path,
    command: str,
    timeout_seconds: float,
    should_stop: Callable[[], bool] | None = None,
) -> WorkspaceCommandReceipt | None:
    """Run one immutable script subject and wait for its owned process tree.

    ``None`` denotes a stop request observed before a child was launched.
    Every launched child is waited to its terminal process-host receipt before
    the temporary script directory is removed.
    """
    if should_stop is not None and should_stop():
        return None

    extension, shell, executable, argv_prefix = _command_launcher()
    script_text = str(command or "") + "\n"
    if extension == ".ps1":
        # Windows PowerShell 5.1 reads a BOM-marked script and otherwise emits
        # console text in a legacy code page, while the process host is UTF-8.
        script_text = (
            "$OutputEncoding = [Console]::OutputEncoding = "
            "[Text.UTF8Encoding]::new($false)\n"
            + script_text
        )
    payload = script_text.encode("utf-8-sig" if extension == ".ps1" else "utf-8")
    with tempfile.TemporaryDirectory(
        prefix=".screph-command-", dir=str(workspace_root)
    ) as temporary_directory:
        subject_path = Path(temporary_directory) / f"command{extension}"
        subject_path.write_bytes(payload)
        subject_path.chmod(stat.S_IREAD)
        digest = "sha256:" + hashlib.sha256(payload).hexdigest()
        spec = ProcessLaunchSpec(
            launch_id=f"workspace-command:{uuid.uuid4().hex}",
            executable=str(executable),
            argv=(*argv_prefix, str(subject_path)),
            cwd=str(cwd),
            subject=ProcessSubjectRef(
                subject_id="workspace-command-script",
                subject_revision=digest,
                file_path=str(subject_path),
                digest=digest,
                media_type="text/plain",
            ),
            inherited_environment=_inherited_environment_names(),
            protocol_mode=ProcessProtocolMode.RAW,
            timeout_seconds=float(timeout_seconds),
            stdout_limit_bytes=18_000,
            stderr_limit_bytes=18_000,
        )
        session = ControlledProcessHost().start(spec)
        try:
            while True:
                if should_stop is not None and should_stop():
                    return WorkspaceCommandReceipt(
                        shell=shell,
                        receipt=session.stop(COMMAND_STOP_REASON),
                    )
                try:
                    return WorkspaceCommandReceipt(
                        shell=shell,
                        receipt=session.wait(timeout=_POLL_SECONDS),
                    )
                except TimeoutError:
                    continue
        except BaseException:
            try:
                session.stop("workspace command execution interrupted")
            except Exception:
                pass
            raise


def _command_launcher() -> tuple[str, str, Path, tuple[str, ...]]:
    if os.name == "nt":
        executable = _required_executable("powershell.exe")
        return (
            ".ps1",
            "powershell",
            executable,
            (
                "-NoLogo",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
            ),
        )
    executable = _required_executable("bash")
    return ".sh", "bash", executable, ("--noprofile", "--norc")


def _required_executable(name: str) -> Path:
    value = shutil.which(name)
    if not value:
        raise RuntimeError(f"required command interpreter is unavailable: {name}")
    return Path(value).resolve(strict=True)


def _inherited_environment_names() -> tuple[str, ...]:
    names = (
        "SYSTEMROOT",
        "WINDIR",
        "COMSPEC",
        "PATH",
        "TEMP",
        "TMP",
        "HOME",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
    )
    return tuple(name for name in names if name in os.environ)


__all__ = [
    "COMMAND_STOP_REASON",
    "WorkspaceCommandReceipt",
    "run_workspace_command",
]
