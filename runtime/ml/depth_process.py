"""One depth operation in the explicitly selected ML Python process."""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import tempfile
import threading
import uuid

import numpy as np

from runtime.native_payload import NativePayloadError, stage_payload
from runtime.process_host import ControlledProcessHost, ProcessLaunchSpec, ProcessSubjectRef, ProcessTerminalState
from utils.app_paths import get_resource_file
from vision.depth import DepthMap, load_depth
from vision.depth.core import _shape


# Development runs copy this source closure. Packaged Linux runs stage the
# compiled closure instead. Third-party packages come from the selected Python.
WORKER_ASSETS = (
    "vision/__init__.py", "vision/model_artifacts.py",
    "vision/depth/__init__.py", "vision/depth/core.py",
    "vision/depth/storage.py", "vision/depth/inference.py", "vision/depth/worker.py",
)
_ACTIVE = threading.BoundedSemaphore(1)
_NATIVE_ABI_ERROR = "SCREPH_NATIVE_RUNTIME_INCOMPATIBLE"
_NATIVE_BOOTSTRAP = (
    "import platform,sys,sysconfig; "
    "compatible = (sys.implementation.name == 'cpython' and "
    "sys.version_info[:2] == (3, 12) and sys.platform == 'linux' and "
    "platform.machine() == 'x86_64' and "
    "sysconfig.get_config_var('SOABI') == 'cpython-312-x86_64-linux-gnu'); "
    f"compatible or sys.exit('{_NATIVE_ABI_ERROR}: packaged depth worker requires CPython 3.12 Linux x86_64'); "
    "sys.path.insert(0, sys.argv.pop(1)); "
    "from vision.depth.worker import main; raise SystemExit(main())"
)


class DepthRuntimeError(RuntimeError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


def _checkpoint(callback):
    if callback is not None and callback() is False:
        raise InterruptedError("Depth inference cancelled")


def _copy_worker_assets(target: Path) -> Path:
    try:
        native_root = stage_payload("depth-worker", target)
    except NativePayloadError as exc:
        raise DepthRuntimeError(
            "depth_worker_missing", "Packaged depth worker payload is missing or invalid"
        ) from exc
    if native_root is not None:
        return native_root
    for relative in WORKER_ASSETS:
        source = get_resource_file(*relative.split("/"))
        if not source.is_file() or source.is_symlink() or not 0 < source.stat().st_size <= 2 * 1024 * 1024:
            raise DepthRuntimeError("depth_worker_missing", f"Depth worker asset is missing or invalid: {relative}")
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(source.read_bytes())
    return target / "vision/depth/worker.py"


def _worker_argv(worker: Path, request_path: Path) -> tuple[str, ...]:
    if worker.is_dir():
        return ("-I", "-B", "-c", _NATIVE_BOOTSTRAP, str(worker), str(request_path))
    return ("-I", "-B", str(worker), str(request_path))


def _wait(process, checkpoint):
    while True:
        _checkpoint(checkpoint)
        try:
            return process.wait(timeout=0.05)
        except TimeoutError:
            continue


def estimate_depth_in_runtime(
    image_bgr: np.ndarray, *, model_path: str | Path, python_executable: str | Path,
    profile: str = "relative_small", device: str = "cpu", checkpoint=None,
    timeout_seconds: float = 180.0,
) -> DepthMap:
    """Blocking, Qt-free call; the CV job owns its cancellation checkpoint."""
    _checkpoint(checkpoint)
    if not isinstance(image_bgr, np.ndarray) or image_bgr.dtype != np.uint8 or image_bgr.ndim != 3 or image_bgr.shape[2] != 3:
        raise ValueError("Depth inference requires an HxWx3 uint8 BGR image")
    _shape(*image_bgr.shape[:2])
    if not isinstance(model_path, (str, Path)) or not str(model_path).strip():
        raise ValueError("Depth model_path must name an explicit local directory")
    if profile not in {"relative_small", "metric_indoor_small", "metric_outdoor_small"} or device not in {"cpu", "cuda"}:
        raise ValueError("Unsupported depth profile or device")
    model = Path(model_path).expanduser().resolve(strict=True)
    if not model.is_dir():
        raise ValueError("Depth model must be a local directory")
    if not isinstance(python_executable, (str, Path)) or not str(python_executable).strip():
        raise ValueError("Depth requires an explicitly selected ML Python executable")
    # Preserve venv symlinks: resolving to the base Python changes its environment.
    executable = Path(python_executable).expanduser().absolute()
    if not Path(python_executable).expanduser().is_absolute() or not executable.is_file():
        raise ValueError("The selected ML Python executable is unavailable; select it in Components and environments")
    if type(timeout_seconds) not in (int, float) or not math.isfinite(timeout_seconds) or not 0.05 <= timeout_seconds <= 600:
        raise ValueError("Depth timeout must be between 0.05 and 600 seconds")
    if not _ACTIVE.acquire(blocking=False):
        raise DepthRuntimeError("depth_busy", "Another depth inference is still running")
    root = None
    process = None
    drained = True
    try:
        root = Path(tempfile.mkdtemp(prefix="screph-depth-"))
        worker = _copy_worker_assets(root / "worker")
        image = np.ascontiguousarray(image_bgr)
        image_digest = hashlib.sha256(image.tobytes()).hexdigest()
        (root / "image.bgr").write_bytes(image.tobytes())
        request = {
            "schema": "screph.depth-request.v1", "shape": list(image.shape),
            "source_image_sha256": image_digest, "model_path": str(model),
            "profile": profile, "device": device,
        }
        request_path = root / "request.json"
        request_bytes = json.dumps(request, allow_nan=False).encode("utf-8")
        request_path.write_bytes(request_bytes)
        digest = "sha256:" + hashlib.sha256(request_bytes).hexdigest()
        spec = ProcessLaunchSpec(
            launch_id="depth-" + uuid.uuid4().hex, executable=str(executable),
            argv=_worker_argv(worker, request_path), cwd=str(root),
            subject=ProcessSubjectRef("depth", digest, str(request_path), digest, "application/json"),
            inherited_environment=tuple(name for name in ("SystemRoot", "WINDIR", "TEMP", "TMP", "HOME") if name in os.environ),
            environment={"PYTHONUTF8": "1", "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
                         "HF_HUB_DISABLE_TELEMETRY": "1", "HF_HOME": str(root / "cache")},
            timeout_seconds=float(timeout_seconds), stop_grace_seconds=0.5,
            stdout_limit_bytes=65536, stderr_limit_bytes=65536,
        )
        _checkpoint(checkpoint)
        process = ControlledProcessHost().start(spec)
        drained = False
        receipt = _wait(process, checkpoint)
        drained = not receipt.process_tree_cleanup_error
        if not drained:
            raise DepthRuntimeError("depth_cleanup_failed", receipt.process_tree_cleanup_error)
        _checkpoint(checkpoint)
        if receipt.state is ProcessTerminalState.TIMED_OUT:
            raise DepthRuntimeError("depth_timeout", "Depth inference exceeded its time limit")
        if receipt.state is ProcessTerminalState.CANCELLED:
            raise InterruptedError("Depth inference cancelled")
        report_path = root / "report.json"
        if worker.is_dir() and not report_path.is_file() and _NATIVE_ABI_ERROR in receipt.stderr_tail:
            raise DepthRuntimeError(
                "depth_runtime_incompatible",
                "Packaged depth worker requires a CPython 3.12 Linux x86_64 runtime",
            )
        if not report_path.is_file() or report_path.stat().st_size > 16384:
            raise DepthRuntimeError("depth_worker_failed", "Depth worker did not return a result. Check the selected ML Python environment. " + receipt.stderr_tail[-2048:])
        report = json.loads(report_path.read_text(encoding="utf-8"))
        if not isinstance(report, dict) or report.get("schema") != "screph.depth-report.v1":
            raise DepthRuntimeError("depth_invalid_result", "Invalid depth worker report")
        if report.get("status") == "configuration_error":
            raise ValueError(str(report.get("message", "Invalid depth configuration"))[:4096])
        if report.get("status") != "ok" or receipt.state is not ProcessTerminalState.COMPLETED:
            raise DepthRuntimeError("depth_worker_failed", str(report.get("message", "Depth worker failed"))[:4096])
        depth = load_depth(root / "depth.npz", expected_shape=image.shape[:2])
        if depth.provenance.get("source_image_sha256") != image_digest or depth.provenance.get("profile") != profile or depth.provenance.get("device") != device:
            raise DepthRuntimeError("depth_invalid_result", "Depth worker result differs from the requested source or model")
        provenance = dict(depth.provenance)
        for key in ("import_kind", "source_sha256", "sensor_verified"):
            provenance.pop(key, None)  # private transport is not a user import
        provenance["runtime"] = {
            "component": "ml.runtime", "python_executable": str(executable),
            "execution": "controlled_process", "process_tree_cleanup": receipt.process_tree_cleanup,
        }
        return DepthMap(depth.values, depth.valid_mask, depth.semantics, depth.units, provenance)
    finally:
        try:
            if process is not None and not drained:
                receipt = process.stop("Depth caller cancelled or failed")
                drained = not receipt.process_tree_cleanup_error
                if not drained:
                    raise DepthRuntimeError("depth_cleanup_failed", receipt.process_tree_cleanup_error)
        finally:
            # On failed containment retain the directory and keep the operation
            # blocked rather than deleting files still owned by a live process.
            if drained:
                try:
                    if root is not None:
                        shutil.rmtree(root)
                finally:
                    _ACTIVE.release()
