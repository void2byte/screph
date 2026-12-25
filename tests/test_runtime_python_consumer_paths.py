"""Exact interpreter paths survive consumer and process-launch boundaries."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from runtime.ml.streaming_inference.contracts import ImageModelRuntimeConfig
from runtime.process_host import (
    ControlledProcessHost,
    ProcessHostContractError,
    ProcessLaunchError,
    ProcessLaunchSpec,
    ProcessSubjectRef,
)


@pytest.fixture(scope="module")
def interpreter_paths(tmp_path_factory):
    root = tmp_path_factory.mktemp("python-consumer-paths")
    base = root / "base-python"
    base.write_bytes(b"base interpreter")
    relative = Path("Scripts/python.exe" if os.name == "nt" else "bin/python")
    selected, other = (root / name / relative for name in ("selected", "other"))
    for path in (selected, other):
        path.parent.mkdir(parents=True)
    native = True
    try:
        for path in (selected, other):
            path.symlink_to(base)
    except OSError:
        native = False
        for path in (selected, other):
            if path.is_symlink():
                path.unlink()
            path.write_bytes(base.read_bytes())
    return SimpleNamespace(base=base, selected=selected, other=other, native=native)


@pytest.fixture
def python_paths(interpreter_paths, monkeypatch, record_property):
    paths = interpreter_paths
    record_property("interpreter_link_evidence", "native" if paths.native else "mocked_resolve")
    if not paths.native:
        # Windows may deny symlink creation. Emulate only the interpreter's
        # realpath collapse; file existence and every project/artifact path
        # retain the real filesystem behavior.
        original = Path.resolve

        def resolve(path, *args, **kwargs):
            if path.expanduser().absolute() in {paths.selected, paths.other}:
                return original(paths.base, *args, **kwargs)
            return original(path, *args, **kwargs)

        monkeypatch.setattr(Path, "resolve", resolve)
    assert paths.selected.resolve(strict=True) == paths.base
    assert paths.other.resolve(strict=True) == paths.base
    return paths


def _config(tmp_path):
    return ImageModelRuntimeConfig(
        artifact_root=str(tmp_path), model_manifest_ref="model/manifest.json",
        model_manifest_digest="sha256:" + "a" * 64,
        device="cpu", confidence_threshold=.4,
    )


def _spec(tmp_path, executable):
    script = tmp_path / "program.py"
    script.write_bytes(b"pass\n")
    digest = "sha256:" + hashlib.sha256(script.read_bytes()).hexdigest()
    return ProcessLaunchSpec(
        launch_id="selected-python", executable=str(executable), argv=(str(script),),
        cwd=str(tmp_path), subject=ProcessSubjectRef(
            subject_id="program", subject_revision=digest,
            file_path=str(script), digest=digest,
        ),
    )


def test_process_spec_preserves_interpreter_but_keeps_subject_canonical(python_paths, tmp_path):
    spec = _spec(tmp_path, python_paths.selected)
    assert spec.executable == str(python_paths.selected)
    subject = ProcessSubjectRef(
        subject_id="identity", subject_revision="revision",
        file_path=str(python_paths.selected), digest="sha256:" + "a" * 64,
    )
    assert subject.file_path == str(python_paths.base)


def test_process_host_passes_selected_path_to_popen(python_paths, tmp_path, monkeypatch):
    from runtime.process_host import host

    captured = []

    def popen(argv, **options):
        captured.append(argv)
        raise OSError("intercepted process launch")

    monkeypatch.setattr(host.subprocess, "Popen", popen)
    if host.sys.platform == "win32":
        monkeypatch.setattr(
            "screph_process.windows_job.WindowsJob",
            lambda: SimpleNamespace(close=lambda: None),
        )
    spec = _spec(tmp_path, python_paths.selected)
    with pytest.raises(ProcessLaunchError, match="intercepted process launch"):
        ControlledProcessHost().start(spec)
    assert captured == [[str(python_paths.selected), *spec.argv]]


def test_process_spec_relative_and_missing_executable_policy_is_preserved(tmp_path):
    with pytest.raises(ProcessHostContractError, match="must be absolute"):
        _spec(tmp_path, "python")
    spec = _spec(tmp_path, tmp_path / "missing-python")
    with pytest.raises(ProcessLaunchError, match="executable does not exist"):
        ControlledProcessHost().start(spec)


def test_model_factory_and_streaming_worker_keep_selected_python(python_paths, tmp_path, monkeypatch):
    from runtime.ml.model_target import persistent_inference_session_factory
    from runtime.ml.streaming_inference import session
    from runtime.ml.streaming_inference.contracts import StreamingInferenceWorkerError

    captured = []

    def transport(command, **options):
        captured.append(command)
        raise OSError("intercepted worker transport")

    monkeypatch.setattr(session, "BoundedProcessTransport", transport)
    owner = persistent_inference_session_factory(python_paths.selected)(
        _config(tmp_path), frame_capacity=16,
    )
    try:
        with pytest.raises(StreamingInferenceWorkerError, match="worker startup failed"):
            owner.open()
        assert captured[0][0] == str(python_paths.selected)
        assert captured[0][1:3] == ("-m", "runtime.ml.streaming_inference.worker")
    finally:
        with pytest.raises(StreamingInferenceWorkerError):
            owner.close("owner_close")
    assert owner.cleanup_complete


def test_programmable_cv_builds_spec_with_selected_python(python_paths, tmp_path):
    from screen_selector.cv.programmable import code_process

    executable = code_process._resolve_python_executable(str(python_paths.selected))
    spec = code_process._launch_spec(
        executable=executable, worker_root=tmp_path,
        source_path=tmp_path / "source.py", source_bytes=b"pass\n",
        input_manifest=tmp_path / "input.json", output_root=tmp_path / "output",
        timeout_seconds=1, memory_limit_mb=256,
    )
    assert spec.executable == str(python_paths.selected)
    assert spec.argv[:2] == ("-I", "-B")


def test_cv_export_verification_passes_selected_python_to_candidate_spec(python_paths, tmp_path, monkeypatch):
    from screen_selector.cv.code_export import verification
    from screen_selector.cv.code_export.contracts import CVCodeBundle, CVCodeError, CVCodeSubject

    subject = CVCodeSubject("region", b"{}", b"{}")
    bundle = CVCodeBundle("region", files={"verify_candidate.py": b"pass\n"},
                          manifest={"plan_digest": "plan", "bundle_digest": "bundle"})
    monkeypatch.setattr(verification, "compile_subject", lambda _: SimpleNamespace(
        plan_digest="plan", payload={"source": {}},
    ))
    monkeypatch.setattr(verification, "runtime_identity", lambda: {})
    monkeypatch.setattr(verification, "reference_output", lambda *a, **kw: {"ports": {}})
    captured = []

    def execution(spec):
        captured.append(spec)
        raise CVCodeError("intercepted", "intercepted candidate execution")

    monkeypatch.setattr("ide_interaction.codegen.final_code_execution.FinalCodeExecutionService", execution)
    service = verification.CVVerificationService(
        subject, bundle, {"input": np.zeros((2, 2, 3), dtype=np.uint8)},
        python_executable=python_paths.selected, work_directory=tmp_path,
    )
    assert service.run()["status"] == "failed"
    assert captured[0].executable == str(python_paths.selected)
    assert captured[0].argv[0] == "-I"


def test_final_code_spec_keeps_selected_python(python_paths, tmp_path):
    from ide_interaction.codegen.runtime_launch import build_python_final_code_launch_spec

    script = tmp_path / "program.py"
    script.write_bytes(b"pass\n")
    spec = build_python_final_code_launch_spec(script, python_command=[str(python_paths.selected)])
    assert spec.executable == str(python_paths.selected)


@pytest.mark.parametrize("alternative", [False, True])
def test_handoff_verifier_binds_exact_environment_path(python_paths, tmp_path, monkeypatch, alternative):
    from ide_interaction.agent_handoff_v2 import verification
    from ide_interaction.agent_handoff_v2.errors import InvalidContractError

    (tmp_path / "main.py").write_bytes(b"pass\n")
    monkeypatch.setattr(verification, "verification_python_command", lambda *a: [str(python_paths.selected)])
    resolution = verification.VerificationCommandResolver().resolve(
        language="python", primary_file="main.py", workspace=tmp_path,
    )
    assert resolution.contract["argv"][0] == str(python_paths.selected)
    calls = []

    def run(argv, **options):
        calls.append(argv)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(verification.subprocess, "run", run)
    if alternative:
        resolution.contract["argv"][0] = str(python_paths.other)
    executor = verification.HostVerificationExecutor(workspace=tmp_path)
    if alternative:
        with pytest.raises(InvalidContractError, match="not a proven runtime"):
            executor.execute(task_target={"primary_file": "main.py"}, verification=[resolution.contract])
        assert not calls
    else:
        assert executor.execute(task_target={"primary_file": "main.py"}, verification=[resolution.contract])[0]["passed"]
        assert calls[0][0] == str(python_paths.selected)


def test_runtime_environment_resource_preserves_both_selected_python_paths(python_paths, tmp_path, monkeypatch):
    from ide_interaction.agent_handoff_v2 import runtime_environment

    canonical = tmp_path / "project.json"
    revision = SimpleNamespace(project_id="project", sha256_bytes="canonical", payload={})
    published = SimpleNamespace(
        manifest=SimpleNamespace(project_id="project", canonical={"sha256_bytes": "canonical"}, generation_id="generation"),
        manifest_sha256_bytes="manifest",
    )
    monkeypatch.setattr(runtime_environment.CanonicalProjectRevision, "capture", lambda _: revision)
    monkeypatch.setattr("ide_interaction.agent_handoff_v2.verification.verification_python_command", lambda *a: [str(python_paths.selected)])
    monkeypatch.setattr("runtime.dependencies.RuntimeDependencyService.python_command_for_component", lambda *a: [str(python_paths.other)])
    monkeypatch.setattr("ide_interaction.agent_handoff_v2.project_cv_runtime_guide.has_saved_project_cv_binding", lambda _: True)
    monkeypatch.setattr("screen_selector.selector.persistence.project_python_environment_adapter.load_project_python_environment", lambda _: None)
    resource = runtime_environment.build_runtime_environment_resource(
        canonical=canonical, published=published, workspace=tmp_path, settings_manager=None,
    )
    payload = json.loads(resource.data)
    for key, expected in (("host_program", python_paths.selected), ("cv_worker", python_paths.other)):
        assert payload[key]["status"] == "ready"
        assert payload[key]["python_executable"] == str(expected)


def test_explicit_project_probe_launches_selected_python_without_discovery(python_paths, tmp_path, monkeypatch):
    from screen_selector.selector.persistence import project_python_environment_adapter as adapter

    calls = []

    def run(argv, **options):
        calls.append((argv, options))
        return SimpleNamespace(returncode=0, stdout=json.dumps({
            "version": "3.12.1", "major": 3, "minor": 12, "base_prefix": str(python_paths.base.parent),
        }))

    monkeypatch.setattr(adapter.subprocess, "run", run)
    probe, available = adapter._resolve_bootstrap_python(
        settings_manager=None, explicit=python_paths.selected, target="internal",
        requested_version="3.12.1", uv_path=None, shared_runtime_root=tmp_path,
    )
    assert probe.executable == python_paths.selected
    assert available == (str(python_paths.selected),)
    assert calls[0][0][0] == str(python_paths.selected)
    assert calls[0][1]["cwd"] == str(python_paths.selected.parent)


def test_project_discovery_keeps_environments_with_same_base_distinct(python_paths, tmp_path, monkeypatch):
    from screen_selector.selector.persistence import project_python_environment_adapter as adapter

    monkeypatch.setattr("runtime.dependencies.RuntimeDependencyService.python_command_for_component", lambda *a: [str(python_paths.selected)])
    monkeypatch.setattr(adapter.sys, "executable", str(python_paths.other))
    monkeypatch.setattr(adapter.shutil, "which", lambda _: None)
    monkeypatch.setattr(adapter, "_detect_windows_python_candidates", lambda _: ())
    monkeypatch.setattr(adapter, "_resolve_python_launcher_candidates", lambda _: ())
    monkeypatch.setattr(adapter, "_probe_python", lambda path, **kw: SimpleNamespace(
        executable=path, version="3.12.0" if path == python_paths.selected else "3.12.1",
    ))
    probe, available = adapter._resolve_bootstrap_python(
        settings_manager=None, explicit=None, target="internal",
        requested_version="3.12.1", uv_path=None, shared_runtime_root=tmp_path,
    )
    assert probe.executable == python_paths.other
    assert available == (str(python_paths.selected), str(python_paths.other))


def test_saved_external_python_selection_is_read_lexically(python_paths, tmp_path):
    from screen_selector.selector.persistence import project_python_environment_adapter as adapter

    root = tmp_path / "profile"
    root.mkdir()
    data = json.dumps({"external": True, "profile_id": "profile", "external_python": str(python_paths.selected)}).encode()
    (root / ".screph-runtime-profile.json").write_bytes(data)
    contract = {"environment": {"python_source": "existing_runtime"}, "shared_store": {
        "kind": "runtime_profile", "relative_ref": "profile", "profile_id": "profile",
        "manifest_sha256": hashlib.sha256(data).hexdigest(),
    }}
    assert adapter._external_runtime_python_from_contract(contract, project_root=tmp_path) == python_paths.selected


def test_local_project_python_keeps_venv_path(python_paths):
    from screen_selector.selector.persistence import project_python_environment_adapter as adapter

    assert adapter._resolve_local_environment_python(python_paths.selected.parents[1]) == python_paths.selected


def test_uv_lookup_uses_selected_environment_scripts(python_paths, monkeypatch):
    from screen_selector.selector.persistence import project_python_environment_adapter as adapter

    uv = python_paths.selected.parent / ("uv.exe" if os.name == "nt" else "uv")
    uv.write_bytes(b"uv")
    monkeypatch.delenv("SCREPH_UV_EXECUTABLE", raising=False)
    monkeypatch.setattr("runtime.dependencies.RuntimeDependencyService.python_command_for_component", lambda *a: [str(python_paths.selected)])
    monkeypatch.setattr(adapter.shutil, "which", lambda _: None)
    monkeypatch.setattr(adapter.subprocess, "run", lambda argv, **kw: SimpleNamespace(returncode=0, stdout="uv 1"))
    assert adapter._resolve_uv(requested_manager="uv", explicit=None, settings_manager=None)[0] == uv


def test_project_operation_passes_selected_python_into_process_spec(python_paths, tmp_path, monkeypatch):
    from screen_selector.selector.persistence import project_python_environment_adapter as adapter

    captured = []

    class Session:
        def wait(self, **kwargs):
            return SimpleNamespace(exit_code=0)

        def close(self):
            pass

    def start(_self, spec):
        captured.append(spec)
        return Session()

    monkeypatch.setattr(ControlledProcessHost, "start", start)
    adapter._run_checked(
        [str(python_paths.selected), "-m", "venv", "new-environment"],
        cwd=tmp_path, env={}, timeout=1, label="synthetic environment operation",
    )
    assert captured[0].executable == str(python_paths.selected)
    assert captured[0].argv == ("-m", "venv", "new-environment")


@pytest.mark.parametrize("consumer", ["ml_factory", "ml_session", "cv_code", "cv_export", "final_code", "project_probe"])
@pytest.mark.parametrize("kind", ["missing", "directory"])
def test_consumers_reject_unavailable_python_without_fallback(tmp_path, consumer, kind):
    candidate = tmp_path / "unavailable-python"
    if kind == "directory":
        candidate.mkdir()
    from screen_selector.cv.programmable.code_process import CodeExecutionError, _resolve_python_executable
    from screen_selector.cv.code_export.contracts import CVCodeBundle, CVCodeError, CVCodeSubject
    from screen_selector.cv.code_export.verification import CVVerificationService
    from ide_interaction.codegen.runtime_launch import _resolve_executable, FinalCodeLaunchSpecError
    from runtime.ml.model_target import persistent_inference_session_factory
    from runtime.ml.streaming_inference.session import PersistentStreamingInferenceSession
    from screen_selector.selector.persistence.project_python_environment_adapter import _probe_python, ProjectPythonEnvironmentError

    actions = {
        "ml_factory": lambda: persistent_inference_session_factory(candidate),
        "ml_session": lambda: PersistentStreamingInferenceSession(_config(tmp_path), frame_capacity=16, python_executable=candidate),
        "cv_code": lambda: _resolve_python_executable(str(candidate)),
        "cv_export": lambda: CVVerificationService(CVCodeSubject("region", b"{}", b"{}"), CVCodeBundle("region", files={"candidate.py": b"pass\n"}), {"input": np.zeros((1, 1, 3), dtype=np.uint8)}, python_executable=candidate, work_directory=tmp_path),
        "final_code": lambda: _resolve_executable(str(candidate)),
        "project_probe": lambda: _probe_python(candidate, source="explicit"),
    }
    with pytest.raises((OSError, ValueError, CodeExecutionError, CVCodeError, FinalCodeLaunchSpecError, ProjectPythonEnvironmentError)):
        actions[consumer]()
