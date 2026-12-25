"""Client-side transport helpers for an optional Screph Pro Agent."""

from __future__ import annotations

import json
import logging
import math
import os
import re
import shlex
import subprocess
import sys
import uuid
from dataclasses import dataclass
from importlib import util
from pathlib import Path
from time import monotonic
from typing import Any, Iterable, Optional

from utils.runtime_detection import is_packaged_runtime


logger = logging.getLogger(__name__)

PRO_AGENT_ENABLED_ENV_NAMES = ("SCREPH_PRO_AGENT_ENABLED",)
PRO_AGENT_COMMAND_ENV_NAMES = ("SCREPH_PRO_AGENT_COMMAND",)
PRO_AGENT_TIMEOUT_ENV_NAMES = ("SCREPH_PRO_AGENT_TIMEOUT_MS",)
DEFAULT_PRO_AGENT_TIMEOUT_MS = 15000
CODEGEN_CAPABILITY_VERSION = "3.0.0"
PRO_AGENT_CODEGEN_SESSION_REGISTRATION_GRACE_SECONDS = 15.0
PACKAGED_PRO_AGENT_DIR_NAME = "pro_agent"
_CACHED_PRO_AGENT_STATUS: "ProAgentStatus | None" = None
_LAST_PRO_AGENT_UNAVAILABLE_SIGNATURE: "tuple[str, tuple[str, ...]] | None" = None


def _packaged_pro_agent_exe_name() -> str:
    return "pro_agent.exe" if sys.platform == "win32" else "pro_agent"


def _path_key(path_value: Path | str) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(path_value)))


def _same_path(left: Path | str, right: Path | str) -> bool:
    return _path_key(left) == _path_key(right)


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
    process_create_time: float
    instance_id: str
    session_id: str
    started_at: str = ""
    executable: str = ""
    cwd: str = ""

    def __post_init__(self) -> None:
        if type(self.pid) is not int or self.pid <= 0:
            raise ProAgentError("Codegen instance has an invalid PID")
        if (
            type(self.process_create_time) not in (float, int)
            or not math.isfinite(self.process_create_time)
            or self.process_create_time <= 0
        ):
            raise ProAgentError("Codegen instance lacks an OS creation timestamp")
        try:
            valid_id = isinstance(self.instance_id, str) and uuid.UUID(self.instance_id).hex == self.instance_id
        except ValueError:
            valid_id = False
        if (not valid_id or not isinstance(self.session_id, str) or not self.session_id.strip()
                or len(self.session_id) > 4096 or "\0" in self.session_id):
            raise ProAgentError("Codegen instance lacks a valid launch/session identity")

    def reference(self) -> dict[str, Any]:
        return {
            "pid": self.pid,
            "process_create_time": self.process_create_time,
            "instance_id": self.instance_id,
            "session_id": self.session_id,
        }

    @classmethod
    def from_reference(cls, payload: Any) -> ProAgentCodegenInstance:
        if not isinstance(payload, dict) or set(payload) != {
                "pid", "process_create_time", "instance_id", "session_id"}:
            raise ProAgentError("A complete Codegen instance reference is required")
        return cls(**payload)


@dataclass(frozen=True)
class ProAgentCodegenShutdownRequest:
    request_id: str
    reason: str = ""
    created_at: str = ""


@dataclass(frozen=True)
class ProAgentCodegenActionRequest:
    request_id: str
    session_id: str
    conversation_id: str
    target: str
    kind: str
    title: str
    prompt: str
    action_kind: str = ""
    payload: dict[str, Any] | None = None
    requires_confirmation: bool = True
    created_at: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "session_id": self.session_id,
            "conversation_id": self.conversation_id,
            "target": self.target,
            "kind": self.kind,
            "title": self.title,
            "prompt": self.prompt,
            "action_kind": self.action_kind,
            "payload": dict(self.payload or {}),
            "requires_confirmation": self.requires_confirmation,
            "created_at": self.created_at,
        }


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


def _iter_packaged_executable_candidates(
    executable: str | os.PathLike[str] | None = None,
) -> list[Path]:
    raw_candidates: list[str] = []
    for raw_value in (
        executable,
        getattr(sys, "executable", ""),
        (getattr(sys, "argv", None) or [""])[0],
    ):
        text = str(raw_value or "").strip()
        if text:
            raw_candidates.append(text)

    candidates: list[Path] = [Path(value).expanduser() for value in raw_candidates]
    try:
        bundle_root = Path(__file__).resolve().parents[1]
        candidates.append(bundle_root)
        main_name = "screph.exe" if sys.platform == "win32" else "screph"
        candidates.append(bundle_root / main_name)
        candidates.append(bundle_root / PACKAGED_PRO_AGENT_DIR_NAME / _packaged_pro_agent_exe_name())
    except Exception:
        pass
    return candidates


def resolve_packaged_pro_agent_executable(
    executable: str | os.PathLike[str] | None = None,
) -> Path | None:
    seen: set[str] = set()
    fallback: Path | None = None

    for candidate in _iter_packaged_executable_candidates(executable):
        try:
            resolved = candidate.resolve()
        except Exception:
            resolved = candidate
        normalized = str(resolved).strip()
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)

        if resolved.name.lower() == _packaged_pro_agent_exe_name():
            if resolved.exists():
                return resolved
            if fallback is None:
                fallback = resolved
            continue

        base_dir = resolved if resolved.is_dir() else resolved.parent
        packaged_executable = base_dir / PACKAGED_PRO_AGENT_DIR_NAME / _packaged_pro_agent_exe_name()
        if packaged_executable.exists():
            try:
                return packaged_executable.resolve()
            except Exception:
                return packaged_executable
        if fallback is None:
            fallback = packaged_executable

    return fallback


def _log_pro_agent_unavailable_once(reason: str, command: tuple[str, ...]) -> None:
    global _LAST_PRO_AGENT_UNAVAILABLE_SIGNATURE
    signature = (str(reason or "").strip(), tuple(command))
    if _LAST_PRO_AGENT_UNAVAILABLE_SIGNATURE == signature:
        return
    logger.info("Screph Pro Agent unavailable: %s (command=%s)", signature[0], signature[1])
    _LAST_PRO_AGENT_UNAVAILABLE_SIGNATURE = signature


def resolve_pro_agent_command() -> tuple[str, ...]:
    explicit_command = _parse_command_text(_read_env_value(*PRO_AGENT_COMMAND_ENV_NAMES))
    if explicit_command:
        return explicit_command

    executable = str(getattr(sys, "executable", "") or "").strip()
    if not executable:
        return ()

    if is_packaged_runtime(module_globals=globals()):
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


def _decode_pro_agent_stderr(raw_stderr: bytes | None) -> str:
    """Keep diagnostic bytes visible without accepting malformed protocol data."""
    if not raw_stderr:
        return ""
    try:
        return raw_stderr.decode("utf-8").strip()
    except UnicodeDecodeError:
        return (
            "[stderr is not UTF-8; invalid bytes escaped] "
            + raw_stderr.decode("utf-8", errors="backslashreplace").strip()
        )


def invoke_pro_agent(method: str, params: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    command = resolve_pro_agent_command()
    if not command:
        raise ProAgentError(
            f"Screph Pro Agent command is not configured via {', '.join(PRO_AGENT_COMMAND_ENV_NAMES)}"
        )

    request = _make_json_rpc_request(method, params)
    # Scope Python stdio encoding to this child; do not change the desktop.
    environment = dict(os.environ, PYTHONIOENCODING="utf-8")
    try:
        completed = subprocess.run(
            list(command),
            input=json.dumps(request, ensure_ascii=False).encode("utf-8"),
            # Decode only after communicate: Windows reader threads keep bytes.
            env=environment,
            capture_output=True,
            timeout=get_pro_agent_timeout_ms() / 1000.0,
            check=False,
        )
    except FileNotFoundError as exc:
        raise ProAgentError(f"Screph Pro Agent executable was not found: {exc}") from exc
    except subprocess.TimeoutExpired as exc:
        stderr = _decode_pro_agent_stderr(exc.stderr)
        detail = f"; stderr: {stderr}" if stderr else ""
        raise ProAgentError(f"Screph Pro Agent call timed out: {exc}{detail}") from exc
    except Exception as exc:
        raise ProAgentError(f"Failed to invoke Screph Pro Agent: {exc}") from exc

    stderr = _decode_pro_agent_stderr(completed.stderr)
    if completed.returncode != 0:
        raise ProAgentError(
            f"Screph Pro Agent exited with code {completed.returncode}: {stderr or 'no stderr'}"
        )

    detail = f"; stderr: {stderr}" if stderr else ""
    try:
        stdout = completed.stdout.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ProAgentError(
            f"Screph Pro Agent stdout is not valid UTF-8: {exc}{detail}"
        ) from exc
    try:
        response = _parse_json_response(stdout)
    except ProAgentError as exc:
        raise ProAgentError(f"{exc}{detail}") from exc
    error_payload = response.get("error")
    if isinstance(error_payload, dict):
        message = str(error_payload.get("message") or "unknown error").strip()
        code = error_payload.get("code")
        raise ProAgentError(f"Screph Pro Agent error {code}: {message}{detail}")

    if stderr:
        logger.warning("Screph Pro Agent stderr: %s", stderr)
    return dict(response.get("result") or {})


def get_pro_agent_status() -> ProAgentStatus:
    global _CACHED_PRO_AGENT_STATUS
    global _LAST_PRO_AGENT_UNAVAILABLE_SIGNATURE
    if _CACHED_PRO_AGENT_STATUS is not None:
        return _CACHED_PRO_AGENT_STATUS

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
        status = ProAgentStatus(
            available=False,
            reason=str(exc),
            command=tuple(command),
        )
        _log_pro_agent_unavailable_once(status.reason, status.command)
        return status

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
    if codegen_payload.get("enabled") and codegen_payload.get("version") != CODEGEN_CAPABILITY_VERSION:
        return ProAgentStatus(
            available=False,
            command=tuple(command),
            reason=f"Screph Code lifecycle protocol {CODEGEN_CAPABILITY_VERSION} is required; update Pro Agent",
        )
    status = ProAgentStatus(
        available=True,
        command=tuple(command),
        server_name=str(server.get("name") or ""),
        server_version=str(server.get("version") or ""),
        capabilities=tuple(sorted(capability_names)),
        codegen_enabled=bool(codegen_payload.get("enabled", False)),
    )
    _LAST_PRO_AGENT_UNAVAILABLE_SIGNATURE = None
    _CACHED_PRO_AGENT_STATUS = status
    return status


class ProAgentCodegenBackend:
    """Codegen backend proxy that talks to an external Screph Pro Agent."""

    mode = "codegen"
    display_name = "Screph Code"
    transport = "pro-agent"

    def __init__(self, settings_manager: Any = None):
        self.settings_manager = settings_manager
        self._session_id = ""
        self._workspace: Optional[Path] = None
        self._session_opened_at_monotonic: float | None = None

    def is_enabled(self) -> bool:
        return get_pro_agent_status().codegen_enabled

    @property
    def navigation_session_id(self) -> str:
        """Exact Codegen session opened by this backend instance."""

        return str(self._session_id or "").strip()

    def _has_live_session(self, workspace: Optional[Path] = None) -> bool:
        session_id = str(self._session_id or "").strip()
        if not session_id:
            return False

        instances = list_pro_agent_codegen_instances(clean_stale=True)

        for instance in instances:
            if str(getattr(instance, "session_id", "") or "").strip() != session_id:
                continue
            if workspace is None:
                return True
            instance_cwd = str(getattr(instance, "cwd", "") or "").strip()
            if instance_cwd and _same_path(instance_cwd, workspace):
                return True
            logger.info(
                "Active Screph Code session belongs to another workspace; "
                "a new session will be opened. session_id=%s active_cwd=%s "
                "target_workspace=%s",
                session_id,
                instance_cwd,
                workspace,
            )
            return False
        return False

    def _is_session_registration_pending(
        self,
        workspace: Optional[Path] = None,
    ) -> bool:
        """Accept the session mailbox while the new GUI registers itself.

        ``codegen.open`` creates the session-scoped mailbox before launching
        the GUI.  A generation request may therefore be delivered immediately
        after the accepted open response; opening a second GUI during this
        bounded registration window would duplicate the user's workspace.
        """

        session_id = str(self._session_id or "").strip()
        opened_at = self._session_opened_at_monotonic
        if not session_id or opened_at is None:
            return False
        if workspace is not None:
            if self._workspace is None or not _same_path(self._workspace, workspace):
                return False
        elapsed = monotonic() - opened_at
        return 0 <= elapsed <= PRO_AGENT_CODEGEN_SESSION_REGISTRATION_GRACE_SECONDS

    def open(self, workspace: Optional[Path] = None) -> bool:
        target_workspace = Path(workspace) if workspace is not None else self._workspace
        try:
            has_live_session = self._has_live_session(target_workspace)
        except ProAgentError as exc:
            logger.warning("Cannot verify the existing Screph Code session: %s", exc)
            return False
        if has_live_session:
            self._session_opened_at_monotonic = None
            if target_workspace is not None:
                self._workspace = target_workspace
            logger.info(
                "Reusing active Screph Code session instead of launching a duplicate window: %s",
                self._session_id,
            )
            return True
        self._session_id = ""
        self._session_opened_at_monotonic = None
        self._workspace = target_workspace
        try:
            result = invoke_pro_agent(
                "codegen.open",
                {
                    "workspace": str(self._workspace) if self._workspace is not None else None,
                },
            )
        except Exception as exc:
            logger.warning("Failed to open Screph Code through Screph Pro Agent: %s", exc)
            self._session_id = ""
            self._session_opened_at_monotonic = None
            return False
        accepted = bool(result.get("accepted", True))
        self._session_id = str(result.get("session_id") or "").strip() if accepted else ""
        self._session_opened_at_monotonic = monotonic() if self._session_id else None
        if not accepted:
            self._workspace = None
        return accepted

    def send_context(
        self,
        workspace: Optional[Path],
        project_json_path: Optional[Path],
        guide_path: Optional[Path],
        *,
        _publish: bool = True,
        _task_context: dict[str, Any] | None = None,
        _delivery_resources: Iterable[Any] = (),
        _objective: str | None = None,
        _auto_generate: bool = True,
        _coding_scope=None,
        project_file_policy: dict | None = None,
    ) -> Optional[Path]:
        effective_workspace = workspace if workspace is not None else self._workspace
        effective_workspace = (
            Path(effective_workspace) if effective_workspace is not None else None
        )
        if _coding_scope is not None:
            from ide_interaction.agent_handoff_v2.coding_scope import CodingScope
            from screen_selector.selector.persistence.project_location import safe_project_path
            if not isinstance(_coding_scope, CodingScope):
                raise ValueError("coding_scope must be issued by the host")
            _coding_scope.revalidate()
            if effective_workspace is None or safe_project_path(effective_workspace) != _coding_scope.workspace:
                raise ValueError("Screph Code workspace does not match the host coding scope")
        try:
            has_live_session = self._has_live_session(effective_workspace)
        except ProAgentError as exc:
            logger.warning("Cannot verify the Screph Code context destination: %s", exc)
            return None
        registration_pending = (
            not has_live_session
            and self._is_session_registration_pending(effective_workspace)
        )
        if (
            not has_live_session
            and not registration_pending
            and not self.open(effective_workspace)
        ):
            logger.warning("Cannot send Screph Code context without an active Screph Pro Agent session")
            return None

        try:
            from ide_interaction.agent_handoff_v2 import prepare_agent_handoff
            from ide_interaction.agent_handoff_v2.receipts import (
                export_delivery_receipt,
            )

            if effective_workspace is None or project_json_path is None:
                raise ProAgentError(
                    "Screph Code v2 requires workspace and canonical project"
                )
            if _task_context is not None and guide_path is None:
                guide_paths = None
            elif guide_path is None:
                guide_paths = ()
            else:
                guide_paths = (Path(guide_path),)
            preparation = prepare_agent_handoff(
                workspace=effective_workspace,
                canonical_project_path=Path(project_json_path),
                guide_paths=guide_paths,
                adapter_profile_id="screph_code",
                objective=(
                    str(_objective or "").strip()
                    or (
                        "Изучи переданные файлы проекта и подготовься к "
                        "следующей задаче; не изменяй код без отдельного intent."
                        if _publish
                        else (
                            "Сгенерируй или обнови рабочий код автоматизации в "
                            "пределах write_policy и сообщи о реально выполненной "
                            "проверке."
                        )
                    )
                ),
                settings_manager=self.settings_manager,
                task_context=_task_context,
                delivery_resources=tuple(_delivery_resources),
                coding_scope=_coding_scope,
                project_file_policy=project_file_policy,
            )
            store = preparation.control_store
            claimed = store.claim_delivery(
                preparation.intent.delivery.delivery_id,
                lease_owner=f"pro_agent:{self._session_id}",
            )
            try:
                if _coding_scope is not None:
                    _coding_scope.revalidate()
                result = invoke_pro_agent(
                    "codegen.send_task_v2",
                    {
                        "contract_version": "2.0.0",
                        "task": preparation.intent.task.to_dict(),
                        "transport_path": str(
                            preparation.bundle.transport_path
                        ),
                        "workspace": str(effective_workspace),
                        "session_id": self._session_id or None,
                        "auto_generate": _auto_generate,
                    },
                )
                if (
                    str(result.get("task_id") or "")
                    != preparation.intent.task.task_id
                    or str(result.get("delivery_id") or "")
                    != preparation.intent.delivery.delivery_id
                ):
                    raise ProAgentError(
                        "Screph Pro Agent returned mismatched v2 identity"
                    )
                store.add_evidence(
                    claimed=claimed,
                    kind="transport_accepted",
                    producer="screph-pro-agent",
                    strength="host",
                    summary={
                        "session_id": self._session_id,
                        "request_path": str(result.get("request_path") or ""),
                    },
                )
                store.complete_attempt(
                    claimed,
                    delivery_state="adapter_accepted",
                    transport_request_id=self._session_id,
                )
                export_delivery_receipt(
                    store,
                    preparation.intent.delivery.delivery_id,
                )
            except Exception as exc:
                store.fail_attempt(
                    claimed,
                    error_code=str(
                        getattr(exc, "code", "") or "adapter_unavailable"
                    ),
                    error_message=str(exc),
                    retryable=False,
                )
                raise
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
        return None

    def send_generation_request(
        self,
        workspace: Optional[Path],
        project_json_path: Optional[Path],
        guide_path: Optional[Path],
        *,
        delivery_resources: Iterable[Any] = (),
        objective: str | None = None,
        auto_generate: bool = True,
        coding_scope=None,
        project_file_policy: dict | None = None,
    ) -> Optional[Path]:
        """Submit one generation intent; the envelope already sets auto_generate."""

        return self.send_context(
            workspace=workspace,
            project_json_path=project_json_path,
            guide_path=guide_path,
            _publish=False,
            _delivery_resources=tuple(delivery_resources),
            _objective=objective,
            _auto_generate=auto_generate,
            _coding_scope=coding_scope,
            project_file_policy=project_file_policy,
        )

    def send_selection_request_v2(
        self,
        *,
        workspace: Path,
        project_json_path: Path,
        task_context: dict[str, Any],
        delivery_resources: Iterable[Any] = (),
        project_file_policy: dict | None = None,
    ) -> Optional[Path]:
        """Submit one staged selection through the existing v2 task mailbox."""

        return self.send_context(
            workspace=workspace,
            project_json_path=project_json_path,
            guide_path=None,
            _publish=False,
            _task_context=dict(task_context),
            _delivery_resources=tuple(delivery_resources),
            project_file_policy=project_file_policy,
            _objective=(
                "Используй staged selection из task_context как текущий "
                "предмет задачи. Измени код только в пределах write_policy и "
                "сообщи о реально выполненной проверке."
            ),
        )


def list_pro_agent_codegen_instances(*, clean_stale: bool = True) -> list[ProAgentCodegenInstance]:
    result = invoke_pro_agent(
        "codegen.instances.list",
        {
            "clean_stale": bool(clean_stale),
        },
    )
    payloads = result.get("instances")
    if not isinstance(payloads, list):
        raise ProAgentError("Codegen discovery did not return an instance list")
    instances = []
    for item in payloads:
        if not isinstance(item, dict):
            raise ProAgentError("Invalid Codegen instance record")
        try:
            instances.append(ProAgentCodegenInstance(
                pid=item["pid"],
                process_create_time=item["process_create_time"],
                instance_id=item["instance_id"],
                session_id=item["session_id"],
                started_at=str(item.get("started_at") or ""),
                executable=str(item.get("executable") or ""),
                cwd=str(item.get("cwd") or ""),
            ))
        except KeyError as exc:
            raise ProAgentError(f"Incomplete Codegen instance identity: {exc}") from exc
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


def request_pro_agent_codegen_instances_shutdown(
    instances: list[ProAgentCodegenInstance], *, reason: str = "",
) -> dict[str, Any]:
    if (not isinstance(instances, list) or not 1 <= len(instances) <= 32
            or any(not isinstance(item, ProAgentCodegenInstance) for item in instances)):
        raise ProAgentError("Shutdown requires 1..32 complete Codegen references")
    if len({item.instance_id for item in instances}) != len(instances):
        raise ProAgentError("Duplicate Codegen instance references are not allowed")
    if not isinstance(reason, str) or len(reason) > 512 or "\0" in reason:
        raise ProAgentError("Invalid Codegen shutdown reason")
    references = [item.reference() for item in instances]
    result = invoke_pro_agent("codegen.instances.request_shutdown",
                             {"instances": references, "reason": reason})
    required = {"request_id", "status", "reason", "created_at", "instances",
                "published_instances", "unknown_instances", "not_dispatched_instances",
                "issues", "closure_status"}
    if (not isinstance(result, dict) or set(result) != required or result["instances"] != references
            or not isinstance(result["status"], str)
            or result["status"] not in {"shutdown_requested", "blocked", "partial_dispatch", "dispatch_unknown"}
            or result["closure_status"] != "unknown"
            or not isinstance(result["request_id"], str)
            or re.fullmatch(r"[a-f0-9]{32}", result["request_id"]) is None
            or result["reason"] != reason.strip()
            or not isinstance(result["created_at"], str)
            or not isinstance(result["issues"], list) or len(result["issues"]) > 32):
        raise ProAgentError("Invalid Codegen graceful shutdown receipt; outcome unknown")
    observed = []
    for key in ("published_instances", "unknown_instances", "not_dispatched_instances"):
        rows = result[key]
        if not isinstance(rows, list):
            raise ProAgentError("Invalid Codegen graceful shutdown targets; outcome unknown")
        for row in rows:
            item = ProAgentCodegenInstance.from_reference(row).reference()
            if item not in references or item in observed:
                raise ProAgentError("Unexpected Codegen graceful shutdown target; outcome unknown")
            observed.append(item)
    if len(observed) != len(references):
        raise ProAgentError("Incomplete Codegen graceful shutdown receipt; outcome unknown")
    if any(not isinstance(issue, dict) or set(issue) != {"code", "message"}
           or not isinstance(issue["code"], str) or len(issue["code"]) > 128
           or not isinstance(issue["message"], str) or len(issue["message"]) > 2000
           for issue in result["issues"]):
        raise ProAgentError("Invalid Codegen graceful shutdown issue; outcome unknown")
    published, unknown, pending = (result[key] for key in
        ("published_instances", "unknown_instances", "not_dispatched_instances"))
    valid_outcome = {
        "shutdown_requested": bool(published) and not unknown and not pending and not result["issues"],
        "blocked": not published and not unknown and bool(pending) and bool(result["issues"]),
        "partial_dispatch": bool(published) and not unknown and bool(pending) and bool(result["issues"]),
        "dispatch_unknown": bool(unknown) and bool(result["issues"]),
    }
    if not valid_outcome[result["status"]]:
        raise ProAgentError("Inconsistent Codegen graceful shutdown outcome; outcome unknown")
    return result


def terminate_pro_agent_codegen_instances(instances: list[ProAgentCodegenInstance]) -> list[int]:
    result = invoke_pro_agent(
        "codegen.instances.terminate",
        {"instances": [instance.reference() for instance in instances]},
    )
    terminated = result.get("terminated")
    requested = {instance.pid for instance in instances}
    if not isinstance(terminated, list) or any(
        type(pid) is not int or pid not in requested for pid in terminated
    ):
        raise ProAgentError("Invalid Codegen termination receipt")
    return terminated


def list_pro_agent_codegen_action_requests(
    *,
    session_id: str = "",
    targets: Iterable[str] = ("ai_agent", "screph"),
    limit: int = 100,
) -> list[ProAgentCodegenActionRequest]:
    result = invoke_pro_agent(
        "codegen.action_requests.list",
        {
            "session_id": str(session_id or "").strip(),
            "targets": [str(target or "").strip() for target in targets],
            "limit": max(1, min(200, int(limit))),
        },
    )
    requests: list[ProAgentCodegenActionRequest] = []
    for raw_record in result.get("requests") or []:
        if not isinstance(raw_record, dict):
            continue
        raw_request = raw_record.get("request")
        if not isinstance(raw_request, dict):
            continue
        raw_payload = raw_request.get("payload")
        if not isinstance(raw_payload, dict):
            raise ProAgentError("Codegen action request payload must be an object")
        requests.append(
            ProAgentCodegenActionRequest(
                request_id=str(raw_request.get("request_id") or "").strip(),
                session_id=str(raw_request.get("session_id") or "").strip(),
                conversation_id=str(
                    raw_request.get("conversation_id") or ""
                ).strip(),
                target=str(raw_request.get("target") or "").strip(),
                kind=str(raw_request.get("kind") or "").strip(),
                title=str(raw_request.get("title") or "").strip(),
                prompt=str(raw_request.get("prompt") or "").strip(),
                action_kind=str(raw_request.get("action_kind") or "").strip(),
                payload=dict(raw_payload),
                requires_confirmation=bool(
                    raw_request.get("requires_confirmation", True)
                ),
                created_at=str(raw_request.get("created_at") or "").strip(),
            )
        )
    return requests


def resolve_pro_agent_codegen_action_request(
    *,
    session_id: str,
    request_id: str,
    status: str,
    responder: str,
    action_kind: str = "",
    message: str = "",
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    result = invoke_pro_agent(
        "codegen.action_requests.resolve",
        {
            "session_id": str(session_id or "").strip(),
            "request_id": str(request_id or "").strip(),
            "status": str(status or "").strip(),
            "responder": str(responder or "").strip(),
            "action_kind": str(action_kind or "").strip(),
            "message": str(message or ""),
            "payload": dict(payload or {}),
        },
    )
    record = result.get("record")
    if not isinstance(record, dict):
        raise ProAgentError("Codegen action resolution returned no record")
    return dict(record)


def clear_pro_agent_cache() -> None:
    global _CACHED_PRO_AGENT_STATUS
    global _LAST_PRO_AGENT_UNAVAILABLE_SIGNATURE
    _CACHED_PRO_AGENT_STATUS = None
    _LAST_PRO_AGENT_UNAVAILABLE_SIGNATURE = None
