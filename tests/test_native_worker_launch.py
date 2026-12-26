"""Selected-interpreter launch plans for private Linux native worker closures."""

import subprocess
import sys

import pytest

from runtime.ml import depth_process
from runtime.native_payload import NativePayloadError
from screen_selector.cv.programmable import code_process


@pytest.mark.parametrize("module,group", [
    (code_process, "cv-worker"), (depth_process, "depth-worker"),
])
def test_native_workers_stage_compiled_payload_without_reading_source(tmp_path, monkeypatch, module, group):
    staged = []

    def stage(actual_group, destination):
        assert actual_group == group
        destination.mkdir(exist_ok=True)
        (destination / ("code_worker" + code_process.SUFFIX)).write_bytes(b"native payload fixture")
        staged.append(destination)
        return destination

    monkeypatch.setattr(module, "stage_payload", stage)
    monkeypatch.setattr(module, "get_resource_file", lambda *args: pytest.fail("native worker must not read source"))
    target = tmp_path / "worker"
    if module is code_process:
        import hashlib
        root, digest, native = module._worker_assets(target)
        assert root == target and native and digest == hashlib.sha256(b"native payload fixture").hexdigest()
    else:
        assert module._copy_worker_assets(target) == target
    assert staged == [target]
    assert not list(target.rglob("*.py"))


@pytest.mark.parametrize("module,code", [
    (code_process, "worker_asset_invalid"), (depth_process, "depth_worker_missing"),
])
def test_native_worker_payload_failure_never_falls_back_to_source(tmp_path, monkeypatch, module, code):
    def invalid(*args):
        raise NativePayloadError("payload manifest missing or corrupt")

    monkeypatch.setattr(module, "stage_payload", invalid)
    monkeypatch.setattr(module, "get_resource_file", lambda *args: pytest.fail("invalid package must fail closed"))
    with pytest.raises(RuntimeError) as failure:
        if module is code_process:
            module._worker_assets(tmp_path / "worker")
        else:
            module._copy_worker_assets(tmp_path / "worker")
    assert failure.value.code == code


@pytest.mark.parametrize("module,assets", [
    (code_process, code_process._WORKER_ASSETS),
    (depth_process, depth_process.WORKER_ASSETS),
])
def test_development_workers_keep_source_closure(tmp_path, monkeypatch, module, assets):
    monkeypatch.setattr(module, "stage_payload", lambda *args: None)
    source = tmp_path / "source.py"
    source.write_text("# development worker fixture\n", encoding="utf-8")
    monkeypatch.setattr(module, "get_resource_file", lambda *args: source)
    target = tmp_path / "worker"
    target.mkdir()
    if module is code_process:
        monkeypatch.setattr(module, "_WORKER_CACHE", None)
        target, _, native = module._worker_assets(target)
        assert not native
    else:
        assert module._copy_worker_assets(target) == target / "vision/depth/worker.py"
    assert all((target / asset).read_bytes() == source.read_bytes() for asset in assets)


def test_native_cv_launch_uses_exact_selected_python_and_isolated_bootstrap(tmp_path):
    spec = code_process._launch_spec(
        executable=tmp_path / "selected-python", worker_root=tmp_path / "worker",
        work_root=tmp_path, identity={"request_id": "a" * 32, "worker_sha256": "b" * 64, "source_sha256": "c" * 64},
        timeout_seconds=2, memory_limit_mb=128, native_payload=True,
    )
    assert spec.executable == str(tmp_path / "selected-python")
    assert spec.argv[:4] == ("-I", "-B", "-c", code_process._NATIVE_BOOTSTRAP)
    assert spec.argv[4:6] == (str(tmp_path / "worker"), "--identity")
    assert "--source" not in spec.argv and spec.subject.file_path.endswith(code_process.SUFFIX)
    assert "from code_worker import main" in spec.argv[3]
    assert str(tmp_path / "worker/code_worker.py") not in spec.argv
    assert spec.timeout_seconds == 2
    assert spec.stop_grace_seconds == 0.5


def test_depth_launch_distinguishes_native_and_development_payload(tmp_path):
    payload = tmp_path / "native"
    payload.mkdir()
    request = tmp_path / "request.json"
    assert depth_process._worker_argv(payload, request) == (
        "-I", "-B", "-c", depth_process._NATIVE_BOOTSTRAP, str(payload), str(request),
    )
    source = tmp_path / "worker.py"
    assert depth_process._worker_argv(source, request) == ("-I", "-B", str(source), str(request))


@pytest.mark.parametrize("module", [code_process, depth_process])
def test_native_bootstrap_rejects_incompatible_abi_before_import(tmp_path, module):
    # Execute the real bootstrap in a child interpreter, overriding only its ABI
    # observation. A module lookup would otherwise fail on this empty payload.
    bootstrap = "import sysconfig; sysconfig.get_config_var = lambda name: 'unsupported'; " + module._NATIVE_BOOTSTRAP
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-c", bootstrap, str(tmp_path)],
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode != 0
    assert module._NATIVE_ABI_ERROR in result.stderr
    assert "ModuleNotFoundError" not in result.stderr


@pytest.mark.parametrize("module,expected_code", [
    (code_process, "runtime_incompatible"), (depth_process, "depth_runtime_incompatible"),
])
def test_native_abi_error_reaches_caller_and_releases_workspace(tmp_path, monkeypatch, module, expected_code):
    workspaces = []

    def stage(group, destination):
        destination.mkdir(parents=True, exist_ok=True)
        if group == "cv-worker":
            (destination / ("code_worker" + code_process.SUFFIX)).write_bytes(b"native payload fixture")
        workspaces.append(destination.parent)
        return destination

    monkeypatch.setattr(module, "stage_payload", stage)
    monkeypatch.setattr(module, "_NATIVE_BOOTSTRAP",
                        "import sysconfig; sysconfig.get_config_var = lambda name: 'unsupported'; " + module._NATIVE_BOOTSTRAP)
    with pytest.raises(RuntimeError) as failure:
        if module is code_process:
            module.execute_code("def process(inputs): return {}", {}, python_executable=sys.executable)
        else:
            import numpy as np
            module.estimate_depth_in_runtime(
                np.zeros((4, 6, 3), np.uint8), model_path=tmp_path, python_executable=sys.executable,
            )
    assert failure.value.code == expected_code
    assert workspaces and all(not path.exists() for path in workspaces)
    if module is depth_process:
        assert module._ACTIVE.acquire(blocking=False)
        module._ACTIVE.release()
