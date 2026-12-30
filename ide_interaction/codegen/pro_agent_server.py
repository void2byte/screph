"""Minimal JSON-RPC server of the Screph Pro Agent process for Screph Code."""

from __future__ import annotations

if __name__ == "__main__":  # before every other project import: a loaded module cannot be replaced
    from runtime.program_changes.startup import activate_worker

    activate_worker()

import json
import logging
import os
import shlex
import subprocess
import sys
import time
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Any

from utils.screph_version import __version__ as SCREPH_VERSION
from utils.runtime_detection import is_packaged_runtime
from ide_interaction.codegen.agent_runtime import (
    CODEGEN_LAUNCH_ID_ENV_NAME,
    CodegenInstance,
    build_codegen_shutdown_request,
    list_codegen_instances,
    require_registered_codegen_instance,
    terminate_codegen_instances,
    write_codegen_shutdown_request_file,
)
from ide_interaction.codegen.agent_ide.action_requests import (
    AgentIdeActionRequestStore,
)
from ide_interaction.codegen.agent_ide.contracts import (
    AgentIdeActionResolution,
    validate_bounded_id,
)
from ide_interaction.codegen.gui_entry import resolve_codegen_gui_entry_command
from ide_interaction.codegen.session_runtime import (
    build_codegen_session_paths,
    build_codegen_session_env,
    ensure_codegen_session,
)


logger = logging.getLogger(__name__)

SERVER_NAME = "screph-pro-agent"
CODEGEN_CAPABILITY_VERSION = "3.0.0"
CODEGEN_OPEN_COMMAND_ENV_NAMES = (
    "SCREPH_PRO_AGENT_CODEGEN_OPEN_COMMAND",
    "SCREPH_CODEGEN_OPEN_COMMAND",
)
JSON_RPC_VERSION = "2.0"
CODEGEN_OPEN_WAIT_FOR_SESSION_REGISTRATION_PARAM = "wait_for_session_registration"
CODEGEN_OPEN_STARTUP_GRACE_SECONDS = 1.0
CODEGEN_OPEN_SESSION_READY_TIMEOUT_SECONDS = 12.0
CODEGEN_OPEN_SESSION_READY_POLL_SECONDS = 0.2


def _packaged_pro_agent_exe_name() -> str:
    return "pro_agent.exe" if sys.platform == "win32" else "pro_agent"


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


def _resolve_frozen_pro_agent_executable() -> str:
    candidates: list[Path] = []

    executable_value = str(getattr(sys, "executable", "") or "").strip()
    if executable_value:
        candidates.append(Path(executable_value))

    argv = getattr(sys, "argv", None) or []
    if argv:
        argv0 = str(argv[0] or "").strip()
        if argv0:
            candidates.append(Path(argv0))

    try:
        bundle_candidate = Path(__file__).resolve().parents[2] / _packaged_pro_agent_exe_name()
        candidates.append(bundle_candidate)
    except Exception:
        pass

    seen: set[str] = set()
    for candidate in candidates:
        try:
            resolved = candidate.expanduser().resolve()
        except Exception:
            try:
                resolved = candidate.expanduser()
            except Exception:
                continue
        normalized = str(resolved).strip()
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        if resolved.exists():
            return normalized

    if candidates:
        try:
            return str(candidates[0].expanduser().resolve())
        except Exception:
            return str(candidates[0])
    return _packaged_pro_agent_exe_name()


def resolve_codegen_open_command() -> tuple[str, ...]:
    command = _parse_command_text(_read_env_value(*CODEGEN_OPEN_COMMAND_ENV_NAMES))
    if command:
        return command
    if is_packaged_runtime(module_globals=globals()):
        return (_resolve_frozen_pro_agent_executable(), "--codegen-gui")
    return resolve_codegen_gui_entry_command(executable=str(sys.executable))


def _prepend_pythonpath(env: dict[str, str], *entries: Path) -> dict[str, str]:
    resolved_entries: list[str] = []
    for entry in entries:
        try:
            resolved = str(Path(entry).resolve())
        except Exception:
            continue
        if resolved and resolved not in resolved_entries:
            resolved_entries.append(resolved)

    if not resolved_entries:
        return env

    existing = str(env.get("PYTHONPATH", "") or "").strip()
    path_parts = [part for part in existing.split(os.pathsep) if part] if existing else []
    combined: list[str] = []
    for part in resolved_entries + path_parts:
        if part and part not in combined:
            combined.append(part)
    env["PYTHONPATH"] = os.pathsep.join(combined)
    return env


def _build_codegen_open_env(
    session,
    *,
    trusted_workspace: Path | None = None,
) -> dict[str, str]:
    env = build_codegen_session_env(
        session,
        trusted_workspace=trusted_workspace,
    )
    env.setdefault("SCREPH_CODEGEN_ATTACH_PARENT_CONSOLE", "1")
    if not is_packaged_runtime(module_globals=globals()):
        project_root = Path(__file__).resolve().parents[2]
        _prepend_pythonpath(env, project_root)
    return env


def _apply_codegen_launch_stdio_isolation(popen_kwargs: dict[str, Any]) -> dict[str, Any]:
    # Keep the GUI child from inheriting the JSON-RPC pipes used by the caller.
    # Otherwise subprocess.run(... capture_output=True) can wait until the GUI exits.
    popen_kwargs["stdin"] = subprocess.DEVNULL
    popen_kwargs["stdout"] = subprocess.DEVNULL
    popen_kwargs["stderr"] = subprocess.DEVNULL
    return popen_kwargs


def _ensure_codegen_process_started(process: subprocess.Popen[Any], command: list[str]) -> None:
    deadline = time.monotonic() + CODEGEN_OPEN_STARTUP_GRACE_SECONDS
    while time.monotonic() < deadline:
        return_code = process.poll()
        if return_code is not None:
            raise RuntimeError(
                f"Screph Code exited during startup with code {return_code} (command: {command})"
            )
        time.sleep(0.1)


def _wait_for_codegen_session_registration(
    session_id: str,
    process: subprocess.Popen[Any],
    command: list[str],
    *,
    instance_id: str,
) -> Any | None:
    normalized_session_id = str(session_id or "").strip()
    deadline = time.monotonic() + CODEGEN_OPEN_SESSION_READY_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        return_code = process.poll()
        if return_code is not None:
            raise RuntimeError(
                f"Screph Code exited before session registration with code {return_code} (command: {command})"
            )

        for instance in list_codegen_instances(clean_stale=True):
            if instance.session_id == normalized_session_id and instance.instance_id == instance_id:
                return instance

        time.sleep(CODEGEN_OPEN_SESSION_READY_POLL_SECONDS)

    logger.info(
        "Screph Code session registration is still pending after startup timeout "
        "(session_id=%s, command=%s)",
        normalized_session_id,
        command,
    )
    return None


def _find_codegen_session_registration(session_id: str, *, instance_id: str) -> Any | None:
    normalized_session_id = str(session_id or "").strip()
    if not normalized_session_id:
        return None

    for instance in list_codegen_instances(clean_stale=True):
        if instance.session_id == normalized_session_id and instance.instance_id == instance_id:
            return instance
    return None


def _json_rpc_success(request_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {
        "jsonrpc": JSON_RPC_VERSION,
        "id": request_id,
        "result": result,
    }


def _json_rpc_error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {
        "jsonrpc": JSON_RPC_VERSION,
        "id": request_id,
        "error": {
            "code": int(code),
            "message": str(message or "").strip() or "unknown error",
        },
    }


def _persist_context_payload(context: dict[str, Any], *, default_path: Path | None = None) -> Path:
    context_path_value = str(context.get("context_path") or "").strip()
    context_path = Path(context_path_value) if context_path_value else default_path
    if context_path is None:
        raise RuntimeError("Codegen context path is not configured")
    context_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = context_path.with_name(f"{context_path.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp_path.write_text(
            json.dumps(context, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        tmp_path.replace(context_path)
    finally:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except Exception:
            pass
    return context_path


def handle_initialize(_params: dict[str, Any]) -> dict[str, Any]:
    return {
        "server": {
            "name": SERVER_NAME,
            "version": SCREPH_VERSION,
        },
        "capabilities": {
            "codegen": {
                "enabled": True,
                "transport": "stdio",
                "version": CODEGEN_CAPABILITY_VERSION,
            },
            "agent_handoff": {
                "enabled": True,
                "version": "2.0.0",
                "method": "codegen.send_task_v2",
            },
        },
    }


def handle_codegen_open(params: dict[str, Any]) -> dict[str, Any]:
    workspace_value = str(params.get("workspace") or "").strip()
    cwd = workspace_value if workspace_value and Path(workspace_value).exists() else None
    session = ensure_codegen_session(params.get("session_id"))
    command = list(resolve_codegen_open_command())
    wait_for_session_registration = bool(
        params.get(CODEGEN_OPEN_WAIT_FOR_SESSION_REGISTRATION_PARAM, False)
    )
    popen_kwargs: dict[str, Any] = {}
    if cwd:
        popen_kwargs["cwd"] = cwd
    child_env = _build_codegen_open_env(
        session,
        trusted_workspace=Path(cwd) if cwd else None,
    )
    # Readiness belongs to this launch, even when resuming an existing session.
    instance_id = uuid.uuid4().hex
    child_env[CODEGEN_LAUNCH_ID_ENV_NAME] = instance_id
    popen_kwargs["env"] = child_env
    _apply_codegen_launch_stdio_isolation(popen_kwargs)
    creationflags = int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if creationflags:
        popen_kwargs["creationflags"] = creationflags
    process = subprocess.Popen(command, **popen_kwargs)
    _ensure_codegen_process_started(process, command)
    registered_instance = (
        _wait_for_codegen_session_registration(
            session.session_id,
            process,
            command,
            instance_id=instance_id,
        )
        if wait_for_session_registration
        else _find_codegen_session_registration(session.session_id, instance_id=instance_id)
    )
    launcher_pid = int(getattr(process, "pid", 0) or 0)
    actual_pid = int(getattr(registered_instance, "pid", 0) or launcher_pid)
    return {
        "accepted": True,
        "pid": actual_pid,
        "launcher_pid": launcher_pid,
        "instance_id": instance_id,
        "command": command,
        "session_id": session.session_id,
        "context_path": str(session.context_path),
        "shutdown_request_path": str(session.shutdown_request_path),
        "session_registered": bool(registered_instance is not None),
    }


def handle_codegen_send_task_v2(params: dict[str, Any]) -> dict[str, Any]:
    allowed = {
        "contract_version",
        "task",
        "transport_path",
        "workspace",
        "session_id",
        "auto_generate",
    }
    unknown = set(params) - allowed
    missing = allowed - set(params)
    if unknown or missing:
        raise ValueError(
            "codegen.send_task_v2 has unknown or missing fields: "
            f"unknown={sorted(unknown)} missing={sorted(missing)}"
        )
    if type(params["auto_generate"]) is not bool:
        raise ValueError("auto_generate must be a host-selected boolean")
    if str(params.get("contract_version") or "") != "2.0.0":
        raise ValueError("schema_version_unsupported: v2.0.0 is required")
    session_id = str(params.get("session_id") or "").strip()
    default_context_path: Path | None = None
    if session_id:
        session = ensure_codegen_session(session_id)
        default_context_path = session.context_path
    if default_context_path is None:
        raise ValueError("codegen.send_task_v2 requires a session-scoped mailbox")
    from ide_interaction.agent_handoff_v2.adapters import (
        load_and_validate_delivery_bundle,
    )
    from ide_interaction.agent_handoff_v2.contracts import AgentTask

    task = AgentTask.from_dict(params.get("task"))
    workspace = Path(str(params.get("workspace") or "")).resolve(strict=True)
    transport_path = Path(str(params.get("transport_path") or ""))
    transport, validated_task, startup_paths = load_and_validate_delivery_bundle(
        transport_path=transport_path,
        workspace=workspace,
        expected_task=task,
    )
    if (
        validated_task != task
        or transport.get("adapter_profile", {}).get("id")
        != "screph_code"
        or transport.get("adapter_profile", {}).get("version") != "2.0.0"
    ):
        raise ValueError("invalid_contract: transport/task identity mismatch")
    from ide_interaction.agent_handoff_v2.control_store import ControlStore

    if (
        ControlStore().task_for_delivery(
            str(transport.get("delivery_id") or "")
        )
        != validated_task
    ):
        raise ValueError("invalid_contract: control-plane task mismatch")
    transport_path = transport_path.resolve(strict=True)
    bundle_root = transport_path.parent
    documents = transport.get("documents") or {}
    from ide_interaction.agent_handoff_v2.project_files import resolve_transport_project_ref
    canonical_path = resolve_transport_project_ref(
        transport_path, transport, str(documents.get("canonical_ref") or ""))
    simplified_documents = (
        transport.get("projection_strategy", {}).get("id")
        == "simplified_documents"
    )
    guide_refs = {
        str(resource.get("path_ref") or "")
        for resource in transport.get("resources", [])
        if resource.get("semantic_role") == "authoring_guide"
        and resource.get("availability") == "startup"
    }
    context = {
        "$schema": "screph.codegen_context.v2",
        "json_role": "codegen_agent_task",
        "schema_version": "2.0.0",
        "project_json": str(canonical_path),
        "output_dir": str(workspace),
        "guide_paths": [str(resolve_transport_project_ref(transport_path, transport, ref))
                        for ref in sorted(guide_refs)],
        "attachment_paths": [str(path) for path in startup_paths],
        "project_handoff": {
            "schema": "screph.agent_handoff.v2",
            "schema_version": "2.0.0",
            "task": task.to_dict(),
            "transport": transport,
            "transport_path": str(transport_path),
        },
        "include_project_json": not simplified_documents,
        "include_guides": True,
        "auto_generate": params["auto_generate"],
        "message": (
            task.objective
            + (
                "\n\nСледуй task.write_policy; сначала изучи startup "
                "agent_document_projection. Full canonical и index открывай "
                "только если coverage показывает нужное исключение/усечение."
                if simplified_documents
                else (
                    "\n\nСледуй task.write_policy; сначала изучи agent_index и "
                    "canonical snapshot. Изображения открывай только при "
                    "необходимости."
                )
            )
        ),
        "mode": "codegen",
        "context_path": str(default_context_path),
    }
    context_path = _persist_context_payload(context, default_path=default_context_path)
    return {
        "accepted": True,
        "request_path": str(context_path),
        "session_id": session_id,
        "task_id": task.task_id,
        "delivery_id": str(transport.get("delivery_id") or ""),
    }


def handle_codegen_instances_list(params: dict[str, Any]) -> dict[str, Any]:
    instances = list_codegen_instances(clean_stale=bool(params.get("clean_stale", True)))
    return {"instances": [asdict(instance) for instance in instances]}


def handle_codegen_request_shutdown(params: dict[str, Any]) -> dict[str, Any]:
    session_id = str(params.get("session_id") or "").strip()
    instances = [
        instance for instance in list_codegen_instances(clean_stale=True)
        if not session_id or instance.session_id == session_id
    ]
    request = build_codegen_shutdown_request(
        target_instance_ids=tuple(instance.instance_id for instance in instances),
        reason=params.get("reason", ""),
    )
    for path in {Path(instance.shutdown_request_path) for instance in instances}:
        write_codegen_shutdown_request_file(path, request)
    return {
        "request_id": request.request_id,
        "reason": request.reason,
        "created_at": request.created_at,
        "target_count": len(instances),
    }


def handle_codegen_instances_request_shutdown(params: dict[str, Any]) -> dict[str, Any]:
    """Publish graceful close only to an explicitly verified finite batch.

    The receiver owns document prompts and background-task drain. Publication
    is not acknowledgement or process exit; no force path is called here.
    """
    if set(params) - {"instances", "reason"} or "instances" not in params:
        raise ValueError("Complete explicit Codegen instance references are required")
    payloads = params["instances"]
    reason = params.get("reason", "")
    if not isinstance(payloads, list) or not 1 <= len(payloads) <= 32:
        raise ValueError("instances must contain 1..32 complete references")
    if not isinstance(reason, str) or len(reason) > 512 or "\0" in reason:
        raise ValueError("reason must be a string of at most 512 characters")
    requested = [CodegenInstance.from_reference(item) for item in payloads]
    if len({item.instance_id for item in requested}) != len(requested):
        raise ValueError("Duplicate Codegen instance references are not allowed")
    # Admission for the whole batch precedes the first publication. Never
    # discover additional targets or accept caller-supplied mailbox paths.
    instances = [require_registered_codegen_instance(item.reference()) for item in requested]
    groups: dict[Path, list[CodegenInstance]] = {}
    for instance in instances:
        groups.setdefault(Path(instance.shutdown_request_path), []).append(instance)
    request = build_codegen_shutdown_request(
        target_instance_ids=tuple(item.instance_id for item in instances), reason=reason)
    receipt = {"request_id": request.request_id, "status": "shutdown_requested",
               "reason": request.reason, "created_at": request.created_at,
               "instances": [item.reference() for item in instances],
               "published_instances": [], "unknown_instances": [],
               "not_dispatched_instances": [], "issues": [], "closure_status": "unknown"}
    paths = list(groups)
    for index, path in enumerate(paths):
        group = groups[path]
        remaining = [item.reference() for pending in paths[index:] for item in groups[pending]]
        try:
            for item in group:
                current = require_registered_codegen_instance(item.reference())
                if current.shutdown_request_path != item.shutdown_request_path:
                    raise ValueError("Codegen shutdown mailbox changed before publication")
        except Exception as exc:
            receipt.update(status="partial_dispatch" if receipt["published_instances"] else "blocked",
                           not_dispatched_instances=remaining)
            receipt["issues"].append({"code": "codegen.instance_changed",
                                      "message": str(exc)[:2000]})
            break
        try:
            write_codegen_shutdown_request_file(path, request)
        except Exception as exc:
            # The atomic writer may have published before reporting an error.
            # Preserve uncertainty and never retry or escalate to termination.
            receipt.update(status="dispatch_unknown",
                           unknown_instances=[item.reference() for item in group],
                           not_dispatched_instances=[item.reference()
                               for pending in paths[index + 1:] for item in groups[pending]])
            receipt["issues"].append({"code": "codegen.shutdown_publication_unknown",
                                      "message": str(exc)[:2000]})
            break
        receipt["published_instances"].extend(item.reference() for item in group)
    return receipt


def handle_codegen_instances_terminate(params: dict[str, Any]) -> dict[str, Any]:
    if set(params) != {"instances"}:
        raise ValueError("Termination requires instance references, not a PID list")
    payloads = params["instances"]
    if not isinstance(payloads, list) or len(payloads) > 256:
        raise ValueError("instances must be a list of at most 256 references")
    # Validate the entire command before the first side effect.
    instances = [CodegenInstance.from_reference(payload) for payload in payloads]
    return {"terminated": terminate_codegen_instances(instances)}


def _requested_action_session_ids(params: dict[str, Any]) -> tuple[str, ...]:
    requested = str(params.get("session_id") or "").strip()
    if requested:
        return (validate_bounded_id(requested, field_name="session_id"),)
    session_ids: list[str] = []
    for instance in list_codegen_instances(clean_stale=True):
        raw_session_id = str(getattr(instance, "session_id", "") or "").strip()
        if not raw_session_id:
            continue
        session_id = validate_bounded_id(raw_session_id, field_name="session_id")
        if session_id not in session_ids:
            session_ids.append(session_id)
    return tuple(session_ids)


def handle_codegen_action_requests_list(params: dict[str, Any]) -> dict[str, Any]:
    raw_targets = params.get("targets") or ("ai_agent", "screph")
    if not isinstance(raw_targets, (list, tuple)):
        raise ValueError("targets must be an array")
    targets = tuple(str(value or "").strip().lower() for value in raw_targets)
    if "feedback" in targets:
        raise ValueError("Feedback captures are private to the feedback UI")
    limit = max(1, min(200, int(params.get("limit") or 100)))
    records: list[dict[str, Any]] = []
    for session_id in _requested_action_session_ids(params):
        paths = build_codegen_session_paths(session_id)
        store = AgentIdeActionRequestStore(paths.action_requests_dir)
        for record in store.list_records(
            statuses=("pending",),
            targets=targets,
            session_id=session_id,
        ):
            records.append(record.as_dict())
    records.sort(
        key=lambda item: (
            str((item.get("request") or {}).get("created_at") or ""),
            str((item.get("request") or {}).get("request_id") or ""),
        )
    )
    return {"requests": records[-limit:]}


def handle_codegen_action_request_resolve(params: dict[str, Any]) -> dict[str, Any]:
    session_id = validate_bounded_id(
        params.get("session_id"), field_name="session_id"
    )
    request_id = validate_bounded_id(
        params.get("request_id"), field_name="request_id"
    )
    store = AgentIdeActionRequestStore(
        build_codegen_session_paths(session_id).action_requests_dir
    )
    current = store.get(request_id)
    if current.request.target == "feedback":
        raise ValueError("Feedback captures cannot be resolved by agent tools")
    if current.request.session_id != session_id:
        raise ValueError("action request does not belong to the requested session")
    expected_action_kind = str(params.get("action_kind") or "").strip().lower()
    if current.request.action_kind != expected_action_kind:
        raise ValueError("action request kind does not match the resolution")
    raw_payload = params.get("payload")
    if raw_payload is not None and not isinstance(raw_payload, dict):
        raise ValueError("payload must be an object")
    resolved = store.resolve(
        AgentIdeActionResolution.create(
            request_id=request_id,
            status=str(params.get("status") or "resolved"),
            responder=str(params.get("responder") or "ai_agent"),
            message=str(params.get("message") or ""),
            payload=dict(raw_payload or {}),
        )
    )
    return {"record": resolved.as_dict()}


METHOD_HANDLERS = {
    "initialize": handle_initialize,
    "codegen.open": handle_codegen_open,
    "codegen.send_task_v2": handle_codegen_send_task_v2,
    "codegen.instances.list": handle_codegen_instances_list,
    "codegen.request_shutdown": handle_codegen_request_shutdown,
    "codegen.instances.request_shutdown": handle_codegen_instances_request_shutdown,
    "codegen.instances.terminate": handle_codegen_instances_terminate,
    "codegen.action_requests.list": handle_codegen_action_requests_list,
    "codegen.action_requests.resolve": handle_codegen_action_request_resolve,
}


def dispatch_json_rpc_request(request: dict[str, Any]) -> dict[str, Any]:
    request_id = request.get("id")
    method = str(request.get("method") or "").strip()
    params = request.get("params") or {}
    if not isinstance(params, dict):
        return _json_rpc_error(request_id, 4000, "params must be an object")
    if not method:
        return _json_rpc_error(request_id, 4001, "method is required")

    handler = METHOD_HANDLERS.get(method)
    if handler is None:
        return _json_rpc_error(request_id, 4040, f"unknown method: {method}")

    try:
        result = handler(dict(params))
    except Exception as exc:
        logger.exception("Screph Pro Agent method failed: %s", method)
        return _json_rpc_error(request_id, 5000, str(exc))

    return _json_rpc_success(request_id, dict(result or {}))


def process_json_rpc_text(raw_request: str) -> str:
    try:
        payload = json.loads(str(raw_request or "").strip() or "{}")
    except Exception as exc:
        return json.dumps(
            _json_rpc_error(None, 4002, f"invalid JSON request: {exc}"),
            ensure_ascii=False,
        )

    if not isinstance(payload, dict):
        return json.dumps(
            _json_rpc_error(None, 4003, "request must be a JSON object"),
            ensure_ascii=False,
        )

    response = dispatch_json_rpc_request(payload)
    return json.dumps(response, ensure_ascii=False)


def main() -> int:
    # The one-shot stdio protocol is UTF-8, independent of the OS locale.
    sys.stdin.reconfigure(encoding="utf-8", errors="strict")
    sys.stdout.reconfigure(encoding="utf-8", errors="strict")
    sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
        raw_request = sys.stdin.read()
    except UnicodeDecodeError as exc:
        response_text = json.dumps(
            _json_rpc_error(None, 4002, f"invalid UTF-8 request: {exc}"),
            ensure_ascii=False,
        )
    else:
        response_text = process_json_rpc_text(raw_request)
    sys.stdout.write(response_text)
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
