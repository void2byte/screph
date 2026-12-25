"""Explicit verified CV Python selection inside a disposable managed Lab run."""

from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from time import monotonic

from PySide6.QtWidgets import QApplication

from .base import PrerequisiteUnavailable
from .local_tasks import worker

PROBE_SOURCE = (
    "import sys,json,numpy,cv2,PIL; "
    "print(json.dumps({'python_executable':sys.executable, 'imports':"
    "{'numpy':numpy.__version__,'cv2':cv2.__version__,'PIL':PIL.__version__}}))"
)


def require_disposable_settings(ex):
    config = os.environ.get("SCREPH_CONFIG_DIR", "")
    app = QApplication.instance()
    settings = ex.selector.settings_manager
    path = getattr(settings, "settings_path", None)
    if (not config or app is None or app.property("screph.test_mode") is not True
            or not hasattr(ex.context, "model_budget") or path is None
            or not Path(path).resolve().is_relative_to(Path(config).resolve())):
        raise PrerequisiteUnavailable("CV runtime selection requires managed Lab disposable settings; no model request was sent")
    return settings


def probe_cv_python(executable, output, *, should_stop=lambda: False):
    try:
        expected = Path(executable).resolve(strict=True)
    except OSError as error:
        raise PrerequisiteUnavailable("The explicit Lab Python executable is unavailable; no model request was sent") from error
    if not expected.is_file():
        raise PrerequisiteUnavailable("The explicit Lab Python executable is unavailable; no model request was sent")
    output.mkdir(parents=True, exist_ok=False)
    from .explorer_items_program import _launch
    process, streams = _launch([str(expected), "-I", "-c", PROBE_SOURCE], output)
    deadline = monotonic() + 20
    try:
        while process.poll() is None:
            if should_stop() or monotonic() >= deadline or any((output / name).stat().st_size > 16_384
                                                             for name in ("stdout.txt", "stderr.txt")):
                raise PrerequisiteUnavailable("CV dependency probe cancelled, timed out or exceeded its limit; no model request was sent")
            try:
                process.wait(timeout=.1)
            except subprocess.TimeoutExpired:
                pass
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        streams.close()
    if process.returncode or any((output / name).stat().st_size > 16_384 for name in ("stdout.txt", "stderr.txt")):
        raise PrerequisiteUnavailable("Explicit Lab Python cannot import numpy/cv2/PIL; no model request was sent")
    try:
        receipt = json.loads((output / "stdout.txt").read_text(encoding="utf-8"))
        if (Path(receipt["python_executable"]).resolve() != expected or set(receipt["imports"]) != {"numpy", "cv2", "PIL"}
                or not all(isinstance(value, str) and value.strip() for value in receipt["imports"].values())):
            raise ValueError("Runtime identity differs")
    except (KeyError, ValueError, TypeError) as error:
        raise PrerequisiteUnavailable("CV dependency probe returned invalid identity; no model request was sent") from error
    return {"status": "passed", "python_executable": str(expected), "imports": receipt["imports"],
            "process_exit_code": process.returncode, "probe_sha256": sha256(PROBE_SOURCE.encode()).hexdigest(),
            "stdout_path": str(output / "stdout.txt"), "owned_process_stopped": process.poll() is not None}


def select_verified_cv_python(ex, probe):
    settings = require_disposable_settings(ex)
    from runtime.dependencies import RuntimeDependencyService
    from screen_selector.cv.programmable.runtime_selection import selected_cv_python
    service = RuntimeDependencyService(settings_manager=settings)
    # Register the normal Lab restoration before the owner mutates its typed policy.
    ex.preserve_setting("runtime_dependencies.components", service.load_policy())
    # Handoff captures the Code verification runtime at publication time.
    # Select it before Save/Handoff, not only before the final CLI run.
    for runtime_id in ("cv.runtime", "script.runtime"):
        service.set_component_custom_path(runtime_id, probe["python_executable"])
        service.set_component_enabled(runtime_id, True)
    actual = selected_cv_python(panel=ex.panel)
    if Path(actual).resolve() != Path(probe["python_executable"]).resolve():
        raise PrerequisiteUnavailable("CV owner did not select the verified Lab Python; no model request was sent")
    probe.update(runtime_id="cv.runtime", selected_source="custom", owner_python_executable=actual,
                 script_runtime_id="script.runtime",
                 disposable_settings_path=str(settings.settings_path), restoration_registered=True)
    return probe


def prepare_cv_runtime(ex):
    require_disposable_settings(ex)
    ex.final_evidence["cv_runtime_preflight"] = {"status": "checking", "model_request_sent": False}
    try:
        probe = yield from worker(ex, lambda: probe_cv_python(ex.context.python_executable,
            ex.output / "cv-runtime-preflight", should_stop=lambda: ex.cancel_requested), operation="explorer.cv_runtime_preflight")
        ex.final_evidence["cv_runtime_preflight"] = select_verified_cv_python(ex, probe)
    except Exception as error:
        ex.final_evidence["cv_runtime_preflight"].update(status="failed", reason=str(error), model_request_sent=False)
        raise
