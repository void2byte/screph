"""Identity-bound registry for detached Screph Code GUI processes.

The short-lived Pro Agent RPC process does not own a ControlledProcessSession
for these windows. A registry reference identifies a launch; it never grants
permission to signal an arbitrary PID supplied by a client.
"""

from __future__ import annotations

import json
import logging
import math
import os
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psutil

from utils.app_paths import get_runtime_file

logger = logging.getLogger(__name__)
CODEGEN_RUNTIME_DIR = get_runtime_file("runtime", "codegen")
CODEGEN_INSTANCES_DIR = CODEGEN_RUNTIME_DIR / "instances"
CODEGEN_LAUNCH_ID_ENV_NAME = "SCREPH_CODEGEN_LAUNCH_ID"
REGISTRY_VERSION = 1
MAX_RUNTIME_RECORD_BYTES = 64 * 1024


class CodegenRegistryError(RuntimeError):
    """Instance discovery failed; an empty process list cannot be asserted."""


def _launch_id(value: Any) -> str:
    if not isinstance(value, str) or uuid.UUID(value).hex != value:
        raise ValueError("instance_id must be a lowercase UUID hex string")
    return value


@dataclass(frozen=True)
class CodegenInstance:
    pid: int
    process_create_time: float
    instance_id: str
    session_id: str
    started_at: str = ""
    executable: str = ""
    cwd: str = ""
    context_path: str = ""
    shutdown_request_path: str = ""

    def __post_init__(self) -> None:
        if type(self.pid) is not int or self.pid <= 0:
            raise ValueError("pid must be a positive integer")
        if (
            type(self.process_create_time) not in (int, float)
            or not math.isfinite(self.process_create_time)
            or self.process_create_time <= 0
        ):
            raise ValueError("process_create_time must be a positive finite OS timestamp")
        _launch_id(self.instance_id)
        if not isinstance(self.session_id, str) or not self.session_id.strip():
            raise ValueError("session_id is required")
        for name in ("session_id", "started_at", "executable", "cwd", "context_path", "shutdown_request_path"):
            value = getattr(self, name)
            if not isinstance(value, str) or len(value) > 4096 or "\0" in value:
                raise ValueError(f"Invalid {name}")

    def reference(self) -> dict[str, Any]:
        return {
            "pid": self.pid,
            "process_create_time": self.process_create_time,
            "instance_id": self.instance_id,
            "session_id": self.session_id,
        }

    @classmethod
    def from_reference(cls, payload: Any) -> CodegenInstance:
        fields = {"pid", "process_create_time", "instance_id", "session_id"}
        if not isinstance(payload, dict) or set(payload) != fields:
            raise ValueError("A complete Codegen instance reference is required")
        return cls(**payload)


@dataclass(frozen=True)
class CodegenShutdownRequest:
    request_id: str
    target_instance_ids: tuple[str, ...]
    reason: str = ""
    created_at: str = ""


def _instance_file(instance_id: str) -> Path:
    return CODEGEN_INSTANCES_DIR / f"{_launch_id(instance_id)}.json"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _read_json(path: Path) -> dict[str, Any]:
    with path.open("rb") as stream:
        raw = stream.read(MAX_RUNTIME_RECORD_BYTES + 1)
    if len(raw) > MAX_RUNTIME_RECORD_BYTES:
        raise ValueError("Runtime record exceeds the size limit")
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ValueError("Runtime record must be an object")
    return payload


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> Path:
    raw = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    if len(raw) > MAX_RUNTIME_RECORD_BYTES:
        raise ValueError("Runtime record exceeds the size limit")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp_path.write_bytes(raw)
        tmp_path.replace(path)
        return path
    finally:
        tmp_path.unlink(missing_ok=True)


def is_process_running(pid: int) -> bool:
    try:
        pid = int(pid)
    except (TypeError, ValueError, OverflowError):
        return False
    # os.kill(pid, 0) terminates the process on Windows.
    return pid > 0 and psutil.pid_exists(pid)


def create_codegen_instance(
    *, session_id: str, context_path: str, shutdown_request_path: str,
) -> CodegenInstance:
    """Prepare this process's identity before constructing its receiving window."""
    process = psutil.Process()
    return CodegenInstance(
        pid=process.pid,
        process_create_time=process.create_time(),
        instance_id=os.environ.get(CODEGEN_LAUNCH_ID_ENV_NAME) or uuid.uuid4().hex,
        session_id=session_id,
        started_at=_utc_now_iso(),
        executable=process.exe(),
        cwd=process.cwd(),
        context_path=str(Path(context_path).resolve()),
        shutdown_request_path=str(Path(shutdown_request_path).resolve()),
    )


def register_codegen_instance(instance: CodegenInstance) -> Path:
    """Publish readiness after the GUI exists. Only a process may register itself."""
    if instance.pid != os.getpid() or _matching_process(instance) is None:
        raise ValueError("Only the current Codegen process can register itself")
    path = _instance_file(instance.instance_id)
    if path.exists():
        raise CodegenRegistryError("Codegen launch identity is already registered")
    return _write_json_atomic(path, {"registry_version": REGISTRY_VERSION, **asdict(instance)})


def unregister_codegen_instance(instance: CodegenInstance) -> None:
    # UUID filenames mean a late cleanup cannot remove a replacement PID's record.
    _instance_file(instance.instance_id).unlink(missing_ok=True)


def _read_instance(path: Path) -> CodegenInstance:
    payload = _read_json(path)
    if payload.pop("registry_version", None) != REGISTRY_VERSION:
        raise ValueError("Unsupported Codegen registry version; restart the old Codegen window")
    instance = CodegenInstance(**payload)
    if path.name != f"{instance.instance_id}.json":
        raise ValueError("Codegen registry filename does not match its launch identity")
    if not Path(instance.shutdown_request_path).is_absolute():
        raise ValueError("Codegen shutdown path must be absolute")
    return instance


def _matching_process(instance: CodegenInstance) -> psutil.Process | None:
    try:
        process = psutil.Process(instance.pid)
        if process.create_time() != instance.process_create_time or not process.is_running():
            return None
        return process
    except psutil.NoSuchProcess:
        return None


def require_registered_codegen_instance(reference: dict[str, Any]) -> CodegenInstance:
    """Validate one explicitly bound launch without discovering other windows."""
    requested = CodegenInstance.from_reference(reference)
    registered = _read_instance(_instance_file(requested.instance_id))
    if registered.reference() != requested.reference() or _matching_process(registered) is None:
        raise CodegenRegistryError("The bound Code window is no longer registered.")
    return registered


def list_codegen_instances(*, clean_stale: bool = True) -> list[CodegenInstance]:
    instances = []
    for path in sorted(CODEGEN_INSTANCES_DIR.glob("*.json")):
        try:
            # Retired PID-named records are never accepted as process authority.
            # Only an absent OS process makes such a tombstone safe to discard.
            if path.stem.isdecimal() and not is_process_running(int(path.stem)):
                if clean_stale:
                    path.unlink(missing_ok=True)
                continue
            instance = _read_instance(path)
            if _matching_process(instance) is None:
                if clean_stale:
                    unregister_codegen_instance(instance)
            else:
                instances.append(instance)
        except FileNotFoundError:
            # The owner may unregister between directory enumeration and read.
            continue
        except (OSError, ValueError, TypeError, psutil.Error) as exc:
            raise CodegenRegistryError(f"Cannot verify Codegen registry record '{path}': {exc}") from exc
    return instances


def build_codegen_shutdown_request(
    *, target_instance_ids: tuple[str, ...], reason: str = "",
) -> CodegenShutdownRequest:
    targets = tuple(dict.fromkeys(_launch_id(value) for value in target_instance_ids))
    if len(targets) > 256 or not isinstance(reason, str) or len(reason) > 4096:
        raise ValueError("Codegen shutdown request exceeds the limit")
    return CodegenShutdownRequest(uuid.uuid4().hex, targets, reason.strip(), _utc_now_iso())


def write_codegen_shutdown_request_file(path: Path, request: CodegenShutdownRequest) -> Path:
    return _write_json_atomic(path, asdict(request))


def get_codegen_shutdown_request_from_path(path: Path) -> CodegenShutdownRequest | None:
    try:
        payload = _read_json(path)
        if set(payload) != {"request_id", "target_instance_ids", "reason", "created_at"}:
            raise ValueError("Invalid shutdown request fields")
        targets = payload["target_instance_ids"]
        if not isinstance(targets, list) or len(targets) > 256:
            raise ValueError("Invalid shutdown targets")
        if any(not isinstance(payload[field], str) for field in ("reason", "created_at")):
            raise ValueError("Invalid shutdown metadata")
        return CodegenShutdownRequest(
            _launch_id(payload["request_id"]),
            tuple(_launch_id(value) for value in targets),
            payload["reason"], payload["created_at"],
        )
    except FileNotFoundError:
        return None
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        logger.debug("Cannot read Codegen shutdown request '%s': %s", path, exc)
        return None


def terminate_codegen_instances(instances: list[CodegenInstance]) -> list[int]:
    """Stop only registered, matching launches and their observed descendants.

    psutil Process objects retain creation identity and check PID reuse again
    before kill. A bounded wait verifies exit; a timeout is not reported as a
    successful termination. This is not containment of an arbitrary worker tree;
    execution workers continue to use runtime.process_host for that guarantee.
    """
    terminated = []
    seen: set[str] = set()
    if len(instances) > 256 or any(not isinstance(target, CodegenInstance) for target in instances):
        raise TypeError("Termination requires at most 256 Codegen instance references, not PIDs")
    deadline = time.monotonic() + 2.0
    for target in instances:
        if target.instance_id in seen:
            continue
        seen.add(target.instance_id)
        try:
            registered = _read_instance(_instance_file(target.instance_id))
        except FileNotFoundError:
            continue
        if registered.reference() != target.reference():
            continue
        process = _matching_process(registered)
        if process is None:
            unregister_codegen_instance(registered)
            continue
        if process.pid == os.getpid():
            raise ValueError("Pro Agent cannot force-terminate its own process")
        try:
            children = process.children(recursive=True)
            if not process.is_running():
                continue
            processes = [*reversed(children), process]
            for child in processes:
                try:
                    child.kill()
                except psutil.NoSuchProcess:
                    pass
            _, alive = psutil.wait_procs(processes, timeout=max(0.0, deadline - time.monotonic()))
            if not alive:
                unregister_codegen_instance(registered)
                terminated.append(registered.pid)
        except psutil.NoSuchProcess:
            # It exited between discovery and inspection. No other PID is targeted.
            continue
    return terminated
