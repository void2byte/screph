"""Client-side transport helpers for an optional Screph Pro Agent."""

from __future__ import annotations

import json
import logging
import os
import shlex
import subprocess
import sys
import uuid
from dataclasses import dataclass
from functools import lru_cache
from importlib import util
from pathlib import Path
from typing import Any, Optional

from optional_features.codegen_context import build_codegen_context_payload


logger = logging.getLogger(__name__)

PRO_AGENT_ENABLED_ENV_NAMES = ("SCREPH_PRO_AGENT_ENABLED",)
PRO_AGENT_COMMAND_ENV_NAMES = ("SCREPH_PRO_AGENT_COMMAND",)
PRO_AGENT_TIMEOUT_ENV_NAMES = ("SCREPH_PRO_AGENT_TIMEOUT_MS",)
DEFAULT_PRO_AGENT_TIMEOUT_MS = 15000
PACKAGED_PRO_AGENT_DIR_NAME = "pro_agent"
PACKAGED_PRO_AGENT_EXE_NAME = "pro_agent.exe"


@dataclass(frozen=True)
class ProAgentStatus:
    available: bool
    reason: str = ""
    command: tuple[str, ...] = ()
    server_name: str = ""
    server_version: str = ""
    capabilities: tuple[str, ...] = ()
    codegen_enabled: bool = False


@dataclass(frozen=True)
class ProAgentCodegenInstance:
    pid: int
    started_at: str = ""
    executable: str = ""
    cwd: str = ""


@dataclass(frozen=True)
class ProAgentCodegenShutdownRequest:
    request_id: str
    reason: str = ""
    created_at: str = ""


class ProAgentError(RuntimeError):
    """Raised when an external Screph Pro Agent call fails."""


def _feature_enabled(*env_names: str, default: bool = True) -> bool:
    for env_name in env_names:
        raw_value = str(os.environ.get(env_name, "") or "").strip().lower()
        if not raw_value:
            continue
        return raw_value not in {"0", "false", "off", "no"}
    return default


def _read_env_value(*env_names: str) -> str:
    for env_name in env_names:
        value = str(os.environ.get(env_name, "") or "").strip()
        if value:
            return value
    return ""


def _parse_command_text(raw_value: str) -> tuple[str, ...]:
    raw_value = str(raw_value or "").strip()
    if not raw_value:
        return ()

    if raw_value.startswith("["):
        try:
            payload = json.loads(raw_value)
        except Exception:
            payload = None
        if isinstance(payload, list):
            parts = [str(item).strip() for item in payload if str(item).strip()]
            return tuple(parts)

    try:
        parts = shlex.split(raw_value, posix=(os.name != "nt"))
    except Exception:
        parts = [raw_value]
    return tuple(str(part).strip() for part in parts if str(part).strip())


def resolve_packaged_pro_agent_executable(
    executable: str | os.PathLike[str] | None = None,
) -> Path | None:
    raw_value = str(executable or getattr(sys, "executable", "") or "").strip()
    if not raw_value:
        return None

    base_path = Path(raw_value)
    if (
        base_path.name.lower() == PACKAGED_PRO_AGENT_EXE_NAME
        and base_path.parent.name.lower() == PACKAGED_PRO_AGENT_DIR_NAME
    ):
        return base_path
    if base_path.name.lower() == PACKAGED_PRO_AGENT_EXE_NAME:
        return base_path
    return base_path.parent / PACKAGED_PRO_AGENT_DIR_NAME / PACKAGED_PRO_AGENT_EXE_NAME


def resolve_pro_agent_command() -> tuple[str, ...]:
    explicit_command = _parse_command_text(_read_env_value(*PRO_AGENT_COMMAND_ENV_NAMES))
    if explicit_command:
        return explicit_command

    executable = str(getattr(sys, "executable", "") or "").strip()
    if not executable:
        return ()

    if bool(getattr(sys, "frozen", False)):
        packaged_executable = resolve_packaged_pro_agent_executable(executable)
        if packaged_executable is None:
            return ()
        return (str(packaged_executable),)

    try:
        spec = util.find_spec("ide_interaction.codegen.pro_agent_server")
    except Exception:
        spec = None
    if spec is None:
        return ()
    return (executable, "-m", "ide_interaction.codegen.pro_agent_server")


def get_pro_agent_timeout_ms() -> int:
    raw_value = _read_env_value(*PRO_AGENT_TIMEOUT_ENV_NAMES)
    try:
        timeout_ms = int(raw_value)
    except Exception:
        timeout_ms = DEFAULT_PRO_AGENT_TIMEOUT_MS
    return max(1000, timeout_ms)


def _make_json_rpc_request(method: str, params: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": uuid.uuid4().hex,
        "method": str(method or "").strip(),
        "params": dict(params or {}),
    }


def _parse_json_response(raw_stdout: str) -> dict[str, Any]:
    lines = [line.strip() for line in str(raw_stdout or "").splitlines() if line.strip()]
    if not lines:
        raise ProAgentError("Screph Pro Agent returned an empty response")

    for line in reversed(lines):
        try:
            payload = json.loads(line)
        except Exception:
            continue
        if isinstance(payload, dict):
            return payload

    raise ProAgentError("Screph Pro Agent response did not contain valid JSON")


def invoke_pro_agent(method: str, params: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    command = resolve_pro_agent_command()
    if not command:
        raise ProAgentError(
            f"Screph Pro Agent command is not configured via {', '.join(PRO_AGENT_COMMAND_ENV_NAMES)}"
        )

    request = _make_json_rpc_request(method, params)
    try:
        completed = subprocess.run(
            list(command),
            input=json.dumps(request, ensure_ascii=False),
            text=True,
            capture_output=True,
            timeout=get_pro_agent_timeout_ms() / 1000.0,
            check=False,
        )
    except FileNotFoundError as exc:
        raise ProAgentError(f"Screph Pro Agent executable was not found: {exc}") from exc
    except subprocess.TimeoutExpired as exc:
        raise ProAgentError(f"Screph Pro Agent call timed out: {exc}") from exc
    except Exception as exc:
        raise ProAgentError(f"Failed to invoke Screph Pro Agent: {exc}") from exc

    if completed.returncode != 0:
        stderr = str(completed.stderr or "").strip()
        raise ProAgentError(
            f"Screph Pro Agent exited with code {completed.returncode}: {stderr or 'no stderr'}"
        )

    response = _parse_json_response(completed.stdout)
    error_payload = response.get("error")
    if isinstance(error_payload, dict):
        message = str(error_payload.get("message") or "unknown error").strip()
        code = error_payload.get("code")
        raise ProAgentError(f"Screph Pro Agent error {code}: {message}")

    return dict(response.get("result") or {})


@lru_cache(maxsize=1)
def get_pro_agent_status() -> ProAgentStatus:
    if not _feature_enabled(*PRO_AGENT_ENABLED_ENV_NAMES):
        return ProAgentStatus(
            available=False,
            reason=f"Disabled by environment flag(s): {', '.join(PRO_AGENT_ENABLED_ENV_NAMES)}",
        )

    command = resolve_pro_agent_command()
    if not command:
        return ProAgentStatus(
            available=False,
            reason=f"Command is not configured via {', '.join(PRO_AGENT_COMMAND_ENV_NAMES)}",
        )

    try:
        result = invoke_pro_agent("initialize", {"client": "screph-core"})
    except Exception as exc:
        return ProAgentStatus(
            available=False,
            reason=str(exc),
            command=tuple(command),
        )

    server = result.get("server") or {}
    capabilities_payload = result.get("capabilities") or {}
    capability_names: list[str] = []
    for name, value in capabilities_payload.items():
        if isinstance(value, dict):
            if bool(value.get("enabled", False)):
                capability_names.append(str(name))
        elif value:
            capability_names.append(str(name))

    codegen_payload = capabilities_payload.get("codegen") or {}
    return ProAgentStatus(
        available=True,
        command=tuple(command),
        server_name=str(server.get("name") or ""),
        server_version=str(server.get("version") or ""),
        capabilities=tuple(sorted(capability_names)),
        codegen_enabled=bool(codegen_payload.get("enabled", False)),
    )


class ProAgentCodegenBackend:
    """Codegen backend proxy that talks to an external Screph Pro Agent."""

    mode = "codegen"
    display_name = "Screph Code"
    transport = "pro-agent"

    def __init__(self, settings_manager: Any = None):
        self.settings_manager = settings_manager
        self._session_id = ""
        self._workspace: Optional[Path] = None

    def is_enabled(self) -> bool:
        return get_pro_agent_status().codegen_enabled

    def open(self, workspace: Optional[Path] = None) -> bool:
        self._workspace = workspace
        try:
            result = invoke_pro_agent(
                "codegen.open",
                {
                    "workspace": str(workspace) if workspace is not None else None,
                },
            )
        except Exception as exc:
            logger.warning("Failed to open Screph Code through Screph Pro Agent: %s", exc)
            self._session_id = ""
            return False
        accepted = bool(result.get("accepted", True))
        self._session_id = str(result.get("session_id") or "").strip() if accepted else ""
        return accepted

    def send_context(
        self,
        workspace: Optional[Path],
        project_json_path: Optional[Path],
        guide_path: Optional[Path],
    ) -> Optional[Path]:
        effective_workspace = workspace if workspace is not None else self._workspace
        if not self._session_id and not self.open(effective_workspace):
            logger.warning("Cannot send Screph Code context without an active Screph Pro Agent session")
            return None

        try:
            envelope = build_codegen_context_payload(
                settings_manager=self.settings_manager,
                workspace=effective_workspace,
                project_json_path=project_json_path,
                guide_path=guide_path,
                mode=self.mode,
            )
            result = invoke_pro_agent(
                "codegen.send_context",
                {
                    "context": envelope.payload,
                    "workspace": str(effective_workspace) if effective_workspace is not None else None,
                    "session_id": self._session_id or None,
                },
            )
        except Exception as exc:
            logger.warning(
                "Failed to send Screph Code context through Screph Pro Agent: %s",
                exc,
            )
            return None

        request_path = str(result.get("request_path") or "").strip()
        if request_path:
            try:
                return Path(request_path)
            except Exception:
                logger.debug(
                    "Failed to coerce Screph Pro Agent request_path to Path: %s",
                    request_path,
                )
        return envelope.context_path


def list_pro_agent_codegen_instances(*, clean_stale: bool = True) -> list[ProAgentCodegenInstance]:
    result = invoke_pro_agent(
        "codegen.instances.list",
        {
            "clean_stale": bool(clean_stale),
        },
    )
    instances: list[ProAgentCodegenInstance] = []
    for item in result.get("instances") or []:
        if not isinstance(item, dict):
            continue
        try:
            pid = int(item.get("pid") or 0)
        except Exception:
            continue
        if pid <= 0:
            continue
        instances.append(
            ProAgentCodegenInstance(
                pid=pid,
                started_at=str(item.get("started_at") or ""),
                executable=str(item.get("executable") or ""),
                cwd=str(item.get("cwd") or ""),
            )
        )
    return instances


def request_pro_agent_codegen_shutdown(*, reason: str = "") -> ProAgentCodegenShutdownRequest:
    result = invoke_pro_agent(
        "codegen.request_shutdown",
        {
            "reason": str(reason or "").strip(),
        },
    )
    return ProAgentCodegenShutdownRequest(
        request_id=str(result.get("request_id") or ""),
        reason=str(result.get("reason") or "").strip(),
        created_at=str(result.get("created_at") or "").strip(),
    )


def terminate_pro_agent_codegen_instances(pids: list[int]) -> list[int]:
    result = invoke_pro_agent(
        "codegen.instances.terminate",
        {
            "pids": [int(pid) for pid in pids if str(pid).strip()],
        },
    )
    terminated: list[int] = []
    for raw_pid in result.get("terminated") or []:
        try:
            pid = int(raw_pid)
        except Exception:
            continue
        if pid > 0:
            terminated.append(pid)
    return terminated


def clear_pro_agent_cache() -> None:
    get_pro_agent_status.cache_clear()
