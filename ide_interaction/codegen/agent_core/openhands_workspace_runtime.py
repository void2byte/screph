from __future__ import annotations

import logging
import secrets
import shlex
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Mapping
from urllib.parse import urlparse


OPENHANDS_WORKSPACE_MODES = frozenset({"local", "remote_shared"})
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class OpenHandsWorkspaceConfiguration:
    mode: str = "local"
    remote_host: str = ""
    remote_working_dir: str = "/workspace"
    remote_api_key_secret_id: str = "codegen.openhands.remote_api_key"
    remote_read_timeout_s: int = 600

    def __post_init__(self) -> None:
        if self.mode not in OPENHANDS_WORKSPACE_MODES:
            raise ValueError(f"Unsupported OpenHands workspace mode: {self.mode}")
        if type(self.remote_read_timeout_s) is not int or not (
            30 <= self.remote_read_timeout_s <= 3600
        ):
            raise ValueError(
                "OpenHands remote_read_timeout_s must be an integer in [30, 3600]."
            )
        if not str(self.remote_api_key_secret_id or "").strip():
            raise ValueError("OpenHands remote_api_key_secret_id is required.")
        if self.mode != "remote_shared":
            return
        parsed = urlparse(str(self.remote_host or "").strip())
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError(
                "OpenHands remote_shared mode requires an absolute HTTP(S) host."
            )
        if (
            parsed.username is not None
            or parsed.password is not None
            or parsed.path not in {"", "/"}
            or parsed.params
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError(
                "OpenHands remote_host must be an HTTP(S) origin without "
                "credentials, path, query or fragment."
            )
        remote_dir = PurePosixPath(str(self.remote_working_dir or ""))
        if not remote_dir.is_absolute() or ".." in remote_dir.parts:
            raise ValueError(
                "OpenHands remote_working_dir must be an absolute POSIX path."
            )


@dataclass(frozen=True)
class OpenHandsRemoteWorkspaceDiagnostics:
    host: str
    working_dir: str
    server_info: Mapping[str, Any]
    shared_mount_verified: bool
    local_to_remote_verified: bool
    remote_to_local_verified: bool
    screph_tools_importable: bool


def load_openhands_workspace_configuration(
    *,
    settings_manager: Any,
) -> OpenHandsWorkspaceConfiguration:
    if settings_manager is None:
        raise ValueError("OpenHands workspace configuration requires SettingsManager.")
    return OpenHandsWorkspaceConfiguration(
        mode=settings_manager.get_setting(
            "codegen.openhands.workspace_mode",
            "local",
            expected_type=str,
        ),
        remote_host=settings_manager.get_setting(
            "codegen.openhands.remote_host",
            "",
            expected_type=str,
        ),
        remote_working_dir=settings_manager.get_setting(
            "codegen.openhands.remote_working_dir",
            "/workspace",
            expected_type=str,
        ),
        remote_api_key_secret_id=settings_manager.get_setting(
            "codegen.openhands.remote_api_key_secret_id",
            "codegen.openhands.remote_api_key",
            expected_type=str,
        ),
        remote_read_timeout_s=settings_manager.get_setting(
            "codegen.openhands.remote_read_timeout_s",
            600,
            expected_type=int,
        ),
    )


def create_remote_shared_workspace(
    *,
    primitives: Mapping[str, Any],
    configuration: OpenHandsWorkspaceConfiguration,
    secret_reader: Callable[[str, str], str],
) -> Any:
    if configuration.mode != "remote_shared":
        raise ValueError("Remote workspace requested for a non-remote configuration.")
    api_key = str(
        secret_reader(configuration.remote_api_key_secret_id, "") or ""
    ).strip() or None
    return primitives["RemoteWorkspace"](
        host=configuration.remote_host,
        api_key=api_key,
        working_dir=configuration.remote_working_dir,
        read_timeout=float(configuration.remote_read_timeout_s),
    )


def verify_remote_shared_workspace(
    *,
    workspace: Any,
    local_workspace_root: Path,
) -> OpenHandsRemoteWorkspaceDiagnostics:
    """Prove that the server sees this workspace and can import Screph tools."""

    if not bool(workspace.alive):
        raise RuntimeError(
            f"OpenHands remote workspace is unreachable: {workspace.host}"
        )
    server_info = workspace.get_server_info()
    if not isinstance(server_info, Mapping):
        raise RuntimeError("OpenHands agent server returned invalid server_info.")

    local_root = Path(local_workspace_root).resolve()
    if not local_root.is_dir():
        raise RuntimeError(
            f"OpenHands local workspace root is not a directory: {local_root}"
        )
    probe_dir = local_root / ".screph_openhands" / "remote_probe"
    probe_dir.mkdir(parents=True, exist_ok=True)
    probe_id = secrets.token_hex(12)
    local_token = secrets.token_hex(24)
    remote_token = f"remote:{local_token}"
    local_probe_path = probe_dir / f"{probe_id}.local"
    remote_probe_path = probe_dir / f"{probe_id}.remote"
    relative_local_probe = local_probe_path.relative_to(local_root).as_posix()
    relative_remote_probe = remote_probe_path.relative_to(local_root).as_posix()
    local_probe_path.write_text(local_token, encoding="utf-8")
    try:
        script = (
            "from pathlib import Path; "
            "import ide_interaction.codegen.agent_core.openhands_screph_native_tools; "
            f"source = Path({relative_local_probe!r}); "
            f"target = Path({relative_remote_probe!r}); "
            f"target.write_text({remote_token!r}, encoding='utf-8'); "
            "print(source.read_text(encoding='utf-8'), end='')"
        )
        result = workspace.execute_command(
            f"python -c {shlex.quote(script)}",
            cwd=workspace.working_dir,
            timeout=30.0,
        )
        if int(getattr(result, "exit_code", -1)) != 0:
            raise RuntimeError(
                "OpenHands remote workspace preflight failed: "
                + str(getattr(result, "stderr", "") or "unknown error")
            )
        local_to_remote_verified = (
            str(getattr(result, "stdout", "") or "") == local_token
        )
        try:
            remote_to_local_verified = (
                remote_probe_path.read_text(encoding="utf-8") == remote_token
            )
        except OSError:
            remote_to_local_verified = False
        if not local_to_remote_verified:
            raise RuntimeError(
                "OpenHands remote workspace cannot read the configured local root."
            )
        if not remote_to_local_verified:
            raise RuntimeError(
                "OpenHands remote workspace changes are not visible in the local root."
            )
        return OpenHandsRemoteWorkspaceDiagnostics(
            host=str(workspace.host),
            working_dir=str(workspace.working_dir),
            server_info=dict(server_info),
            shared_mount_verified=True,
            local_to_remote_verified=True,
            remote_to_local_verified=True,
            screph_tools_importable=True,
        )
    finally:
        cleanup_script = (
            "from pathlib import Path; "
            f"Path({relative_remote_probe!r}).unlink(missing_ok=True)"
        )
        try:
            workspace.execute_command(
                f"python -c {shlex.quote(cleanup_script)}",
                cwd=workspace.working_dir,
                timeout=10.0,
            )
        except Exception as exc:
            logger.warning(
                "codegen.openhands.remote_probe_cleanup_failed host=%s path=%s error=%s",
                workspace.host,
                relative_remote_probe,
                exc,
            )
        local_probe_path.unlink(missing_ok=True)
        remote_probe_path.unlink(missing_ok=True)
        try:
            probe_dir.rmdir()
        except OSError:
            pass


__all__ = [
    "OPENHANDS_WORKSPACE_MODES",
    "OpenHandsRemoteWorkspaceDiagnostics",
    "OpenHandsWorkspaceConfiguration",
    "create_remote_shared_workspace",
    "load_openhands_workspace_configuration",
    "verify_remote_shared_workspace",
]
