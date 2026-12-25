"""Selected-runtime, cancellation and worker-boundary regressions (no weights)."""

import json
from pathlib import Path
import sys
import time
from types import SimpleNamespace

import numpy as np
import pytest

from runtime.ml import depth_process
from runtime.qt_jobs import JobCancelled
from screen_selector.cv.methods.depth.runtime_selection import selected_depth_python


def test_depth_selection_is_exact_and_never_uses_desktop_fallback():
    class Settings:
        def get_setting(self, key, default=None, expected_type=None):
            assert key == "runtime_dependencies.components"
            return {"ml.runtime": {"enabled": True, "selected_source": "custom", "custom_path": sys.executable}}

    panel = SimpleNamespace(mw=SimpleNamespace(settings_manager=Settings()))
    assert selected_depth_python(panel=panel) == sys.executable
    assert selected_depth_python(python_executable=sys.executable) == sys.executable
    with pytest.raises(ValueError, match="ML"):
        selected_depth_python()

    class Skipped(Settings):
        def get_setting(self, *args, **kwargs):
            return {"ml.runtime": {"enabled": True, "selected_source": "skip"}}

    with pytest.raises(ValueError, match="skipped"):
        selected_depth_python(panel=SimpleNamespace(mw=SimpleNamespace(settings_manager=Skipped())))


def _fake_worker(monkeypatch, source):
    workspaces = []

    def copy(target):
        target.mkdir(parents=True)
        path = target / "worker.py"
        path.write_text(source, encoding="utf-8")
        workspaces.append(target.parent)
        return path

    monkeypatch.setattr(depth_process, "_copy_worker_assets", copy)
    return workspaces


def _run(tmp_path, **kwargs):
    return depth_process.estimate_depth_in_runtime(
        np.zeros((4, 6, 3), np.uint8), model_path=tmp_path,
        python_executable=sys.executable, **kwargs)


def test_depth_worker_error_removes_workspace_and_releases_slot(tmp_path, monkeypatch):
    roots = _fake_worker(monkeypatch, """
import json, pathlib, sys
root = pathlib.Path(sys.argv[1]).parent
(root/'report.json').write_text(json.dumps({'schema':'screph.depth-report.v1', 'status':'configuration_error', 'message':'Transformers is incompatible'}))
sys.exit(1)
""")
    for _ in range(2):
        with pytest.raises(ValueError, match="Transformers is incompatible"):
            _run(tmp_path)
    assert all(not path.exists() for path in roots)


@pytest.mark.parametrize("raising", [False, True])
def test_depth_cancellation_drains_process_and_descendants(tmp_path, monkeypatch, raising):
    marker = tmp_path / "started"
    orphan = tmp_path / "orphan"
    source = f"""
import pathlib, subprocess, sys, time
subprocess.Popen([sys.executable, '-c', "import pathlib,time; time.sleep(1.2); pathlib.Path({str(orphan)!r}).write_text('orphan')"])
pathlib.Path({str(marker)!r}).write_text('started')
time.sleep(20)
"""
    roots = _fake_worker(monkeypatch, source)

    def checkpoint():
        if marker.exists():
            if raising:
                raise JobCancelled("stop")
            return False

    with pytest.raises(JobCancelled if raising else InterruptedError):
        _run(tmp_path, checkpoint=checkpoint, timeout_seconds=10)
    time.sleep(1.3)
    assert not orphan.exists()
    assert all(not path.exists() for path in roots)
    assert depth_process._ACTIVE.acquire(blocking=False)
    depth_process._ACTIVE.release()


def test_depth_timeout_and_crash_are_explicit(tmp_path, monkeypatch):
    roots = _fake_worker(monkeypatch, "import time; time.sleep(20)")
    with pytest.raises(depth_process.DepthRuntimeError) as failure:
        _run(tmp_path, timeout_seconds=0.15)
    assert failure.value.code == "depth_timeout"
    assert all(not path.exists() for path in roots)
    _fake_worker(monkeypatch, "import os; os._exit(31)")
    with pytest.raises(depth_process.DepthRuntimeError) as failure:
        _run(tmp_path)
    assert failure.value.code == "depth_worker_failed"


@pytest.mark.build_tooling
def test_worker_closure_works_in_selected_python_and_is_packaged(tmp_path):
    # Genuine child interpreter with invalid model: confirms executable/source
    # closure and error transport, not model-inference qualification.
    with pytest.raises(ValueError, match="config.json"):
        _run(tmp_path)
    manifest = json.loads(Path("scripts/nuitka_build_manifest.json").read_text(encoding="utf-8"))
    shipped = {entry["source"].replace("\\", "/") for entry in manifest["targets"]["main"]["data_files"]}
    assert set(depth_process.WORKER_ASSETS) <= shipped


def test_depth_method_passes_selected_python_and_checkpoint(tmp_path, monkeypatch):
    from screen_selector.cv.methods.depth import method as module
    from screen_selector.cv.methods.core.types import CVExecutionContext, CVFrame
    from vision.depth import DepthMap

    calls = []
    def inference(image, **kwargs):
        calls.append(kwargs)
        return DepthMap(np.ones(image.shape[:2], np.float32), np.ones(image.shape[:2], bool),
                        "relative_inverse_depth", "relative", {})
    monkeypatch.setattr(module, "estimate_depth_in_runtime", inference)
    callback = lambda: None
    result = module.DepthCVMethod().run_node_result(CVFrame.from_roi_image(np.zeros((4, 6, 3), np.uint8)),
        {"model_path": str(tmp_path)}, context=CVExecutionContext(python_executable=sys.executable, checkpoint=callback))
    assert "depth_map" in result.artifacts
    assert calls[0]["python_executable"] == sys.executable
    assert calls[0]["checkpoint"] is callback


def test_depth_method_preserves_job_cancellation():
    from screen_selector.cv.methods.depth.method import DepthCVMethod
    from screen_selector.cv.methods.core.types import CVExecutionContext, CVFrame

    def cancelled():
        raise JobCancelled("stopped")
    with pytest.raises(JobCancelled):
        DepthCVMethod().run_node_result(CVFrame.from_roi_image(np.zeros((2, 2, 3), np.uint8)),
            {}, context=CVExecutionContext(checkpoint=cancelled))


def test_explicit_depth_runner_transports_selected_runtime(monkeypatch):
    from screen_selector.cv.processing import algorithms_runner as runner
    from screen_selector.cv.methods.depth import method
    from vision.depth import DepthMap

    selected = []
    def inference(image, **kwargs):
        selected.append(kwargs["python_executable"])
        return DepthMap(np.ones(image.shape[:2], np.float32), np.ones(image.shape[:2], bool),
                        "relative_inverse_depth", "relative", {})
    monkeypatch.setattr(method, "estimate_depth_in_runtime", inference)
    result = runner.run_explicit_mode_frame(mode="Depth", ui_mode="single",
        roi_img=np.zeros((3, 4, 3), np.uint8), python_executable=sys.executable)
    assert "depth_map" in result.artifacts
    assert selected == [sys.executable]

    def cancelled():
        raise JobCancelled("stopped")
    with pytest.raises(JobCancelled):
        runner.run_explicit_mode_frame(mode="Depth", ui_mode="single",
            roi_img=np.zeros((3, 4, 3), np.uint8), python_executable=sys.executable,
            checkpoint=cancelled)
