"""Managed subprocess execution for trusted programmable CV code.

The code is intentionally unrestricted trusted Python. Process separation is
for lifecycle, responsiveness and resource ownership; it is not a security
sandbox and does not restrict filesystem or network access.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
import sys
import os
from pathlib import Path
import tempfile
import uuid
from collections.abc import Callable, Mapping

from runtime.native_payload import NativePayloadError, SUFFIX, stage_payload
from runtime.process_host import (
    ControlledProcessHost,
    ProcessLaunchSpec,
    ProcessProtocolMode,
    ProcessSubjectRef,
    ProcessTerminalState,
)
from utils.app_paths import get_resource_file

from .wire import (RemoteExecutionError, WireError, decode_memory_message, encode_memory_message,
                   MAX_MEMORY_ENVELOPE_BYTES, validate_failure_diagnostics)


MAX_SOURCE_BYTES = 4 * 1024 * 1024
MIN_TIMEOUT_SECONDS = 0.05
MAX_TIMEOUT_SECONDS = 300.0
MIN_MEMORY_LIMIT_MB = 64
MAX_MEMORY_LIMIT_MB = 32_768
_WORKER_ASSETS = ("code_worker.py", "wire.py", "process_limits.py")


_NATIVE_ABI_ERROR = "SCREPH_NATIVE_RUNTIME_INCOMPATIBLE"
_NATIVE_BOOTSTRAP = (
    "import platform,sys,sysconfig; "
    "compatible = (sys.implementation.name == 'cpython' and "
    "sys.version_info[:2] == (3, 12) and sys.platform == 'linux' and "
    "platform.machine() == 'x86_64' and "
    "sysconfig.get_config_var('SOABI') == 'cpython-312-x86_64-linux-gnu'); "
    f"compatible or sys.exit('{_NATIVE_ABI_ERROR}: packaged CV worker requires CPython 3.12 Linux x86_64'); "
    "sys.path.insert(0, sys.argv.pop(1)); "
    "from code_worker import main; raise SystemExit(main())"
)


class CodeExecutionError(RuntimeError):
    """A managed CV code operation failed with a stable machine-readable code."""

    def __init__(self, code: str, message: str, *, diagnostics=None) -> None:
        self.code = str(code)
        self.message = str(message)[:1024]
        self.diagnostics = validate_failure_diagnostics(diagnostics)
        super().__init__(self.message)


def execute_code(
    source: str,
    inputs: Mapping[str, object],
    *,
    timeout_seconds: float = 10.0,
    memory_limit_mb: int = 1024,
    cancel_requested: Callable[[], bool] | None = None,
    python_executable: str | None = None,
) -> dict[str, object]:
    """Execute ``process(inputs)`` in one bounded managed Python subprocess.

    This is a blocking, Qt-free boundary. GUI consumers must call it from their
    existing background-job owner so the GUI thread remains responsive.
    """

    source_bytes = _validated_source(source)
    timeout = _validated_timeout(timeout_seconds)
    memory = _validated_memory(memory_limit_mb)
    if cancel_requested is not None and not callable(cancel_requested):
        raise CodeExecutionError("invalid_cancel", "cancel_requested must be callable")
    executable = _resolve_python_executable(python_executable)

    try:
        execution = _CodeExecutionOwner()
        try:
            work_root = Path(execution.workspace.name)
            worker_root, worker_digest, native_payload = _worker_assets(work_root / "worker")
            identity = dict(request_id=uuid.uuid4().hex, worker_sha256=worker_digest,
                            source_sha256=hashlib.sha256(source_bytes).hexdigest())
            # The worker always receives source, frames and results through RAM.
            payload = encode_memory_message(inputs, identity=identity, source=source_bytes.decode("utf-8"))
            collector = _MemoryOutput()
            spec = _launch_spec(executable=executable, worker_root=worker_root,
                                work_root=work_root, identity=identity, native_payload=native_payload,
                                timeout_seconds=timeout, memory_limit_mb=memory)
            try:
                process = ControlledProcessHost().start(spec, on_output=collector.observe)
                execution.process = process
            except Exception as exc:
                raise CodeExecutionError("launch_failed", "CV code worker could not be started") from exc
            _send_request(process, len(payload).to_bytes(8, "big"), payload, cancel_requested)
            receipt = _wait_for_process(process, cancel_requested)
            execution.receipt = receipt
            if receipt.process_tree_cleanup_error:
                raise CodeExecutionError("process_cleanup_failed", "CV process cleanup is unconfirmed")
            if receipt.state is ProcessTerminalState.TIMED_OUT:
                raise CodeExecutionError("timeout", "CV code execution exceeded its time limit")
            if receipt.state is ProcessTerminalState.CANCELLED:
                raise CodeExecutionError("cancelled", "CV code execution was cancelled")
            response = collector.bytes()
            if response:
                try:
                    result, source = decode_memory_message(response, expected_identity=identity)
                    if source is not None:
                        raise WireError("invalid_manifest", "CV result unexpectedly contains source")
                except RemoteExecutionError as exc:
                    raise CodeExecutionError(exc.code, exc.message, diagnostics=exc.diagnostics or None) from exc
                except WireError as exc:
                    raise CodeExecutionError("invalid_result", "CV code worker returned an invalid memory result") from exc
                if receipt.state is not ProcessTerminalState.COMPLETED:
                    raise CodeExecutionError("worker_failed", "CV code worker failed after publishing a result")
                if cancel_requested is not None and cancel_requested():
                    raise CodeExecutionError("cancelled", "CV execution cancelled before result publication")
                return result
            if native_payload and _NATIVE_ABI_ERROR in receipt.stderr_tail:
                raise CodeExecutionError(
                    "runtime_incompatible",
                    "Packaged CV worker requires a CPython 3.12 Linux x86_64 runtime",
                )
            if receipt.state is ProcessTerminalState.PROTOCOL_ERROR:
                code = "process_protocol_error"
            elif receipt.process_tree_cleanup_error:
                code = "process_cleanup_failed"
            else:
                code = "worker_crashed"
            raise CodeExecutionError(code, "CV code worker ended without a valid result")
        finally:
            execution.close(sys.exc_info()[1])
    except CodeExecutionError:
        raise
    except WireError as exc:
        raise CodeExecutionError(exc.code, exc.message) from exc
    except (OSError, UnicodeError) as exc:
        raise CodeExecutionError("execution_setup_failed", "CV execution could not be prepared") from exc


class _MemoryOutput:
    def __init__(self):
        self._data = bytearray()
        self._error = False
        self._lock = threading.Lock()

    def observe(self, stream, text):
        if stream.value != "stdout":
            return
        raw = text.encode("utf-8")
        with self._lock:
            if len(self._data) + len(raw) > MAX_MEMORY_ENVELOPE_BYTES:
                self._error = True
                return
            self._data.extend(raw)

    def bytes(self):
        with self._lock:
            if self._error:
                raise CodeExecutionError("invalid_result", "CV memory result exceeds its byte limit")
            return bytes(self._data)


def _send_request(process, header, payload, cancel_requested):
    for data in (header, payload):
        for start in range(0, len(data), 65536):
            chunk = data[start:start + 65536]
            while True:
                if cancel_requested is not None and cancel_requested():
                    process.request_stop("CV memory transfer cancelled")
                    raise CodeExecutionError("cancelled", "CV memory transfer was cancelled")
                try:
                    if not process.send_input(chunk):
                        return
                    break
                except BufferError:
                    try:
                        process.wait(timeout=.005)
                        return
                    except TimeoutError:
                        continue


_WORKER_LOCK = threading.Lock()
_WORKER_CACHE = None


def _asset_version(path):
    info = path.stat()
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _worker_assets(target):
    try:
        native_root = stage_payload("cv-worker", target)
    except NativePayloadError as exc:
        raise CodeExecutionError("worker_asset_invalid", "Packaged CV worker payload is invalid") from exc
    if native_root is None:
        root, digest = _prepared_worker_assets()
        return root, digest, False
    worker = native_root / ("code_worker" + SUFFIX)
    return native_root, hashlib.sha256(worker.read_bytes()).hexdigest(), True


def _prepared_worker_assets():
    global _WORKER_CACHE
    with _WORKER_LOCK:
        if _WORKER_CACHE is None:
            root_owner = tempfile.TemporaryDirectory(prefix="screph_cv_worker_")
            root = Path(root_owner.name).resolve(strict=True)
            versions = []
            try:
                for name in _WORKER_ASSETS:
                    source = get_resource_file("screen_selector", "cv", "programmable", name)
                    if not source.is_file() or source.is_symlink():
                        raise CodeExecutionError("worker_asset_missing", "CV worker asset is unavailable")
                    before = _asset_version(source)
                    data = source.read_bytes()
                    if not data or len(data) > 2 * 1024 * 1024 or _asset_version(source) != before:
                        raise CodeExecutionError("worker_asset_invalid", "CV worker asset changed")
                    target = root / name
                    target.write_bytes(data)
                    digest = hashlib.sha256(data).hexdigest()
                    if hashlib.sha256(target.read_bytes()).hexdigest() != digest:
                        raise CodeExecutionError("worker_asset_invalid", "CV staged asset differs")
                    versions.append((source, before, target, _asset_version(target), digest))
            except BaseException:
                root_owner.cleanup()
                raise
            _WORKER_CACHE = (root_owner, root, tuple(versions))
        _, root, versions = _WORKER_CACHE
        for source, version, target, copied_version, digest in versions:
            if (_asset_version(source) != version or _asset_version(target) != copied_version
                    or source.is_symlink() or target.is_symlink()):
                raise CodeExecutionError("worker_asset_changed", "CV worker assets require new preparation")
        return root, versions[0][-1]


def _wait_for_process(process, cancel_requested):
    cancel_sent = False
    cancel_deadline = None
    while True:
        if not cancel_sent and cancel_requested is not None and cancel_requested():
            cancel_sent = process.request_stop("CV code execution cancelled") or True
            cancel_deadline = time.monotonic() + 15
        if cancel_deadline is not None and time.monotonic() >= cancel_deadline:
            raise CodeExecutionError("cleanup_incomplete", "CV process did not confirm cancellation cleanup")
        try:
            return process.wait(timeout=0.05)
        except TimeoutError:
            continue


_RETAINED_EXECUTIONS = set()


class _CodeExecutionOwner:
    def __init__(self):
        if len(_RETAINED_EXECUTIONS) >= 8:
            raise CodeExecutionError("cleanup_incomplete", "Existing CV process cleanup requires reconciliation")
        self.workspace = tempfile.TemporaryDirectory(prefix="screph_cv_code_")
        self.process = None
        self.receipt = None
        self.cleanup_complete = False

    def close(self, primary=None):
        try:
            if self.process is not None and self.receipt is None:
                if getattr(primary, "code", None) == "cleanup_incomplete":
                    raise TimeoutError("CV process cleanup is still incomplete")
                self.process.request_stop("CV execution scope ended")
                self.receipt = self.process.wait(timeout=15.0)
            if self.receipt is not None and self.receipt.process_tree_cleanup_error:
                self.receipt = self.process.retry_cleanup(timeout=2.0)
            if self.receipt is not None and self.receipt.process_tree_cleanup_error:
                raise RuntimeError("CV process tree cleanup is unconfirmed")
            self.workspace.cleanup()
            self.cleanup_complete = True
            _RETAINED_EXECUTIONS.discard(self)
        except BaseException as cleanup:
            _RETAINED_EXECUTIONS.add(self)
            if primary is not None:
                primary.cv_execution_owner = self
                primary.cv_cleanup_complete = False
                primary.add_note("CV cleanup remains owned: " + type(cleanup).__name__)
                return False
            error = CodeExecutionError("cleanup_incomplete", "CV process or workspace cleanup is unconfirmed")
            error.cv_execution_owner = self
            error.cv_cleanup_complete = False
            raise error from cleanup
        return True


def _launch_spec(*, executable, worker_root, work_root, identity, timeout_seconds, memory_limit_mb,
                 native_payload):
    worker = worker_root / ("code_worker" + (SUFFIX if native_payload else ".py"))
    entry = ("-c", _NATIVE_BOOTSTRAP, str(worker_root)) if native_payload else (str(worker),)
    inherited = tuple(name for name in ("SystemRoot", "WINDIR", "TEMP", "TMP", "HOME") if name in os.environ)
    return ProcessLaunchSpec(
        launch_id="cv-code-" + identity["request_id"], executable=str(executable),
        argv=("-I", "-B", *entry, "--identity", json.dumps(identity, separators=(",", ":")),
              "--memory-limit-mb", str(memory_limit_mb)),
        cwd=str(work_root),
        subject=ProcessSubjectRef(subject_id="cv-code",
            subject_revision="sha256:" + identity["source_sha256"], file_path=str(worker),
            digest="sha256:" + identity["worker_sha256"]),
        inherited_environment=inherited,
        environment={"PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"},
        protocol_mode=ProcessProtocolMode.RAW_DUPLEX, timeout_seconds=timeout_seconds,
        stop_grace_seconds=0.5, stdout_limit_bytes=64 * 1024, stderr_limit_bytes=64 * 1024,
    )


def _resolve_python_executable(value: str | None) -> Path:
    if value is None:
        raise CodeExecutionError(
            "runtime_required", "CV code execution requires a selected Python runtime"
        )
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise CodeExecutionError(
            "invalid_runtime", "python_executable must name an exact executable"
        )
    return _existing_executable(Path(value).expanduser())


def _existing_executable(path: Path) -> Path:
    if not path.is_absolute():
        raise CodeExecutionError("runtime_invalid", "Python executable must be absolute")
    try:
        executable = path.absolute()
        executable.stat()
    except (OSError, RuntimeError) as exc:
        raise CodeExecutionError(
            "runtime_unavailable", "The selected Python executable is unavailable"
        ) from exc
    if not executable.is_file():
        raise CodeExecutionError(
            "runtime_unavailable", "The selected Python executable is unavailable"
        )
    return executable


def _validated_source(source: str) -> bytes:
    if not isinstance(source, str):
        raise CodeExecutionError("invalid_source", "source must be text")
    try:
        encoded = source.encode("utf-8")
    except UnicodeError as exc:
        raise CodeExecutionError("invalid_source", "source is not valid UTF-8 text") from exc
    if not encoded or len(encoded) > MAX_SOURCE_BYTES:
        raise CodeExecutionError("invalid_source", "source exceeds its byte limit")
    return encoded


def _validated_timeout(value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CodeExecutionError("invalid_timeout", "timeout_seconds must be numeric")
    timeout = float(value)
    if not MIN_TIMEOUT_SECONDS <= timeout <= MAX_TIMEOUT_SECONDS:
        raise CodeExecutionError(
            "invalid_timeout", "timeout_seconds is outside the supported range"
        )
    return timeout


def _validated_memory(value: int) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not MIN_MEMORY_LIMIT_MB <= value <= MAX_MEMORY_LIMIT_MB
    ):
        raise CodeExecutionError(
            "invalid_memory_limit", "memory_limit_mb is outside the supported range"
        )
    return value


__all__ = ["CodeExecutionError", "execute_code"]
