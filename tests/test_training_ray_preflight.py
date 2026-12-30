from __future__ import annotations

import subprocess
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QLabel

from gui.training_execution_settings_tab import TrainingExecutionSettingsTab
from learning_workspace.training_controller import (
    RAY_PREFLIGHT_TTL_SECONDS,
    ImageTrainingController,
)
from learning_workspace.training_panel import TrainingLaunchRequest
from project_core import canonical_json_bytes
from utils.screph_version import __version__ as SCREPH_VERSION
from training_experiments.execution import TrainingExecutionRequest, ray_cluster_path
from training_experiments.ray_executor import RayJobInfo
import training_experiments.ray_preflight as ray_preflight
from training_experiments.ray_preflight import (
    RayClusterPreflightError,
    RayClusterPreflightResult,
    RayPreflightInvocation,
    RayPreflightReceipt,
    RayPreflightRequest,
    RayPreflightWorkerReport,
    decode_ray_preflight_invocation,
    ray_preflight_execution_digest,
    read_ray_preflight_receipt,
    read_ray_preflight_request,
    run_ray_cluster_preflight,
)
import training_experiments.ray_preflight_runner as ray_preflight_runner


_CREATED_AT = "2026-08-25T00:00:00Z"
_RECORD_DIGEST = "sha256:" + "b" * 64
_STORAGE_DIGEST = "sha256:" + "c" * 64


class _Settings:
    def get_setting(self, _key: str, default=None):
        return default

    def set_setting(self, _key: str, _value: object) -> bool:
        return True

    def save_settings(self) -> None:
        return None


def _execution(root: Path, *, workers: int = 2, use_gpu: bool = False):
    return TrainingExecutionRequest(
        executor="ray",
        ray_dashboard_url="https://ray-head:8265",
        local_exchange_root=str(root),
        cluster_exchange_root=root.as_posix(),
        ray_storage_path="s3://test-bucket/ray-train",
        ray_num_workers=workers,
        ray_use_gpu=use_gpu,
    )


def _request(execution: TrainingExecutionRequest) -> RayPreflightRequest:
    return RayPreflightRequest(
        probe_id="ray-preflight:" + "1" * 32,
        nonce="2" * 32,
        execution_digest=ray_preflight_execution_digest(execution),
        ray_storage_path=execution.ray_storage_path,
        ray_num_workers=execution.ray_num_workers,
        ray_use_gpu=execution.ray_use_gpu,
        dashboard_ray_version=ray_preflight.SUPPORTED_RAY_RELEASE,
        expected_worker_version=SCREPH_VERSION,
        expected_worker_record_digest=_RECORD_DIGEST,
        expected_python_abi=f"{sys.version_info.major}.{sys.version_info.minor}",
        expected_ray_release=ray_preflight.SUPPORTED_RAY_RELEASE,
        expected_torch_release=ray_preflight.SUPPORTED_TORCH_RELEASE,
        expected_torchvision_release=ray_preflight.SUPPORTED_TORCHVISION_RELEASE,
        created_at=_CREATED_AT,
    )


def _ready_receipt(
    request: RayPreflightRequest,
    invocation: RayPreflightInvocation,
) -> RayPreflightReceipt:
    workers = tuple(
        RayPreflightWorkerReport(
            worker_index=index,
            node_id=f"node-{index}",
            python_implementation="CPython",
            python_version=f"{request.expected_python_abi}.11",
            ray_version=request.expected_ray_release,
            torch_version=request.expected_torch_release + "+cpu",
            torchvision_version=request.expected_torchvision_release + "+cpu",
            worker_version=request.expected_worker_version,
            worker_record_digest=_RECORD_DIGEST,
            cuda_available=request.ray_use_gpu,
            accelerator_ids=((str(index),) if request.ray_use_gpu else ()),
            request_digest=invocation.request_digest,
            issues=(),
        )
        for index in range(request.ray_num_workers)
    )
    return RayPreflightReceipt(
        probe_id=request.probe_id,
        submission_id=invocation.submission_id,
        request_digest=invocation.request_digest,
        execution_digest=request.execution_digest,
        created_at=_CREATED_AT,
        status="ready",
        dashboard_ray_version=request.dashboard_ray_version,
        driver_python_implementation="CPython",
        driver_python_version=f"{request.expected_python_abi}.11",
        driver_ray_version=request.expected_ray_release,
        driver_torch_version=request.expected_torch_release + "+cpu",
        driver_torchvision_version=request.expected_torchvision_release + "+cpu",
        driver_worker_version=request.expected_worker_version,
        driver_worker_record_digest=_RECORD_DIGEST,
        storage_roundtrip_digest=_STORAGE_DIGEST,
        cpu_capacity=float(request.ray_num_workers),
        cpu_available=float(request.ray_num_workers),
        gpu_capacity=(
            float(request.ray_num_workers)
            if request.ray_use_gpu
            else 0.0
        ),
        gpu_available=(
            float(request.ray_num_workers)
            if request.ray_use_gpu
            else 0.0
        ),
        workers=workers,
        issues=(),
    )


def _ready_result(
    execution: TrainingExecutionRequest,
    root: Path,
) -> RayClusterPreflightResult:
    request = _request(execution)
    invocation = RayPreflightInvocation(
        probe_id=request.probe_id,
        submission_id="screph_preflight_" + "3" * 48,
        request_path=(root / "request.json").as_posix(),
        receipt_path=(root / "receipt.json").as_posix(),
        request_digest="sha256:" + "a" * 64,
    )
    return RayClusterPreflightResult(
        request=request,
        receipt=_ready_receipt(request, invocation),
        request_path=invocation.request_path,
        receipt_path=invocation.receipt_path,
        receipt_digest="sha256:" + "d" * 64,
        qualified_monotonic=time.monotonic(),
    )


def test_preflight_base_modules_do_not_import_ml_or_ray_sdks() -> None:
    repository = Path(__file__).resolve().parents[1]
    script = """
import sys
import training_experiments.execution
import training_experiments.ray_executor
import training_experiments.ray_preflight
loaded = {name for name in sys.modules if name == 'ray' or name.startswith('ray.') or name == 'torch' or name.startswith('torch.') or name == 'torchvision' or name.startswith('torchvision.')}
assert not loaded, sorted(loaded)
"""
    completed = subprocess.run(
        [sys.executable, "-c", script],
        cwd=repository,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr


def test_ray_cluster_path_has_one_strict_mapping(tmp_path: Path) -> None:
    execution = _execution(tmp_path)
    nested = tmp_path / "jobs" / "run" / "request.json"

    assert ray_cluster_path(execution, nested) == (
        f"{tmp_path.as_posix()}/jobs/run/request.json"
    )
    with pytest.raises(ValueError, match="outside local_exchange_root"):
        ray_cluster_path(execution, tmp_path.parent / "foreign.json")


def test_cluster_request_does_not_serialize_local_paths_or_credentials(
    tmp_path: Path,
) -> None:
    token_path = tmp_path / "ray.token"
    execution = replace(
        _execution(tmp_path),
        ray_auth_token_path=str(token_path),
    )

    document = _request(execution).to_document()

    assert "execution" not in document
    assert "ray_dashboard_url" not in document
    assert "ray_auth_token_path" not in document
    assert "local_exchange_root" not in document
    assert document["ray_storage_path"] == execution.ray_storage_path


def test_full_preflight_publishes_and_accepts_exact_ready_receipt(
    tmp_path: Path,
    monkeypatch,
) -> None:
    execution = _execution(tmp_path)
    instances = []

    class _Client:
        def __init__(
            self,
            _url: str,
            *,
            timeout_seconds: float,
            auth_token_path: str,
        ) -> None:
            assert auth_token_path == ""
            self.metadata = {}
            self.submission_id = ""
            instances.append(self)

        def version(self):
            return {"ray_version": ray_preflight.SUPPORTED_RAY_RELEASE}

        def submit_job(
            self,
            *,
            submission_id: str,
            entrypoint: str,
            metadata,
            runtime_env,
        ) -> str:
            assert runtime_env == {"env_vars": {"RAY_TRAIN_V2_ENABLED": "1"}}
            self.submission_id = submission_id
            self.metadata = dict(metadata)
            invocation = decode_ray_preflight_invocation(
                entrypoint.split("--request ", 1)[1]
            )
            request = read_ray_preflight_request(
                invocation.request_path,
                expected_digest=invocation.request_digest,
            )
            destination = Path(invocation.receipt_path)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(
                canonical_json_bytes(_ready_receipt(request, invocation).to_document())
            )
            return submission_id

        def get_job_info(self, submission_id: str):
            return RayJobInfo(
                submission_id=submission_id,
                status="SUCCEEDED",
                message="",
                metadata=tuple(sorted(self.metadata.items())),
            )

        def stop_job(self, _submission_id: str) -> None:
            raise AssertionError("Ready preflight must not be stopped")

    monkeypatch.setattr(ray_preflight, "RayJobsClient", _Client)

    result = run_ray_cluster_preflight(
        execution,
        expected_worker_version=SCREPH_VERSION,
        expected_worker_record_digest=_RECORD_DIGEST,
        checkpoint=lambda: None,
        timeout_seconds=5.0,
        poll_interval_seconds=0.1,
    )

    assert result.receipt.ready
    assert len(result.receipt.workers) == execution.ray_num_workers
    assert Path(result.request_path).is_file()
    assert Path(result.receipt_path).is_file()
    assert len(instances) == 1


def test_preflight_timeout_stops_disposable_ray_job(
    tmp_path: Path,
    monkeypatch,
) -> None:
    execution = _execution(tmp_path, workers=1)
    state = {"stopped": False, "metadata": {}, "clock": 0.0}

    class _Client:
        def __init__(
            self,
            _url: str,
            *,
            timeout_seconds: float,
            auth_token_path: str,
        ) -> None:
            assert auth_token_path == ""
            return None

        def version(self):
            return {"ray_version": ray_preflight.SUPPORTED_RAY_RELEASE}

        def submit_job(self, *, submission_id, entrypoint, metadata, runtime_env):
            state["metadata"] = dict(metadata)
            return submission_id

        def get_job_info(self, submission_id: str):
            return RayJobInfo(
                submission_id=submission_id,
                status="STOPPED" if state["stopped"] else "RUNNING",
                message="",
                metadata=tuple(sorted(state["metadata"].items())),
            )

        def stop_job(self, _submission_id: str) -> None:
            state["stopped"] = True

    def _monotonic() -> float:
        state["clock"] += 10.0
        return state["clock"]

    monkeypatch.setattr(ray_preflight, "RayJobsClient", _Client)
    monkeypatch.setattr(ray_preflight.time, "monotonic", _monotonic)

    with pytest.raises(RayClusterPreflightError) as captured:
        run_ray_cluster_preflight(
            execution,
            expected_worker_version=SCREPH_VERSION,
            expected_worker_record_digest=_RECORD_DIGEST,
            checkpoint=lambda: None,
            timeout_seconds=5.0,
            poll_interval_seconds=0.1,
        )

    assert captured.value.code == "preflight_timeout"
    assert state["stopped"] is True


def test_ready_gpu_receipt_cannot_hide_missing_worker_assignment(
    tmp_path: Path,
) -> None:
    execution = _execution(tmp_path, workers=1, use_gpu=True)
    request = _request(execution)
    request_digest = "sha256:" + "a" * 64
    invocation = RayPreflightInvocation(
        probe_id=request.probe_id,
        submission_id="screph_preflight_" + "3" * 48,
        request_path=(tmp_path / "request.json").as_posix(),
        receipt_path=(tmp_path / "receipt.json").as_posix(),
        request_digest=request_digest,
    )
    receipt = _ready_receipt(request, invocation)
    worker = receipt.workers[0]
    invalid = replace(
        receipt,
        workers=(
            replace(worker, cuda_available=False, accelerator_ids=()),
        ),
    )
    receipt_path = tmp_path / "receipt.json"
    receipt_path.write_bytes(canonical_json_bytes(invalid.to_document()))

    with pytest.raises(ValueError, match="lacks a worker GPU"):
        read_ray_preflight_receipt(
            receipt_path,
            request=request,
            invocation=invocation,
        )


def test_ready_receipt_requires_the_local_worker_build(tmp_path: Path) -> None:
    execution = _execution(tmp_path, workers=1)
    request = _request(execution)
    invocation = RayPreflightInvocation(
        probe_id=request.probe_id,
        submission_id="screph_preflight_" + "3" * 48,
        request_path=(tmp_path / "request.json").as_posix(),
        receipt_path=(tmp_path / "receipt.json").as_posix(),
        request_digest="sha256:" + "a" * 64,
    )
    receipt = replace(
        _ready_receipt(request, invocation),
        driver_worker_record_digest="sha256:" + "e" * 64,
    )
    receipt_path = tmp_path / "receipt.json"
    receipt_path.write_bytes(canonical_json_bytes(receipt.to_document()))

    with pytest.raises(ValueError, match="incompatible driver"):
        read_ray_preflight_receipt(
            receipt_path,
            request=request,
            invocation=invocation,
        )


def test_preflight_runner_uses_the_real_exact_config_torch_trainer() -> None:
    source = Path(ray_preflight_runner.__file__).read_text(encoding="utf-8")

    assert "TorchTrainer(" in source
    assert "ScalingConfig(" in source
    assert "num_workers=request.ray_num_workers" in source
    assert "FailureConfig(" in source
    assert "max_failures=0" in source
    assert "controller_failure_limit=0" in source
    assert "trainer.fit()" in source
    assert "placement_group" not in source
    assert "ray.remote" not in source


def test_settings_title_retranslates_without_resetting_executor(monkeypatch, qtbot):
    tab = TrainingExecutionSettingsTab(_Settings())
    qtbot.addWidget(tab)
    tab.executor_combo.setCurrentIndex(tab.executor_combo.findData("ray"))
    tab.workers_spin.setValue(3)
    monkeypatch.setattr(tab, "tr", lambda text: "translated: " + text)

    QCoreApplication.sendEvent(tab, QEvent(QEvent.Type.LanguageChange))

    assert tab.title_label.text() == "translated: Настройки обучения"
    assert tab.training_info.popup.browser.toPlainText().startswith("translated: ")
    assert tab.ray_info.popup.browser.toPlainText().startswith("translated: ")
    assert "классификация" in tab.ray_group.title()
    assert "экспериментально" in tab.ray_group.title()
    assert tab.executor_combo.currentData() == "ray"
    assert tab.workers_spin.value() == 3


def test_training_information_keeps_controls_and_probe_status_visible(qtbot, monkeypatch):
    tab = TrainingExecutionSettingsTab(_Settings())
    qtbot.addWidget(tab)
    tab.executor_combo.setCurrentIndex(tab.executor_combo.findData("ray"))
    tab.workers_spin.setValue(3)
    tab.test_status.setText("Ошибка проверки: сервер недоступен")
    writes = []
    monkeypatch.setattr(tab.settings_manager, "set_setting", lambda *args: writes.append(args))
    tab.show()

    assert tab.training_info.objectName() == "trainingExecutionSettingsInfo"
    assert tab.ray_info.objectName() == "trainingRaySettingsInfo"
    assert tab.training_info.accessibleName()
    assert tab.ray_info.accessibleName()
    assert tab.dashboard_label.buddy() is tab.dashboard_edit
    assert "значения по умолчанию" in tab.training_info.popup.browser.toPlainText()
    assert "сегментация пока не поддерживаются" in tab.ray_info.popup.browser.toPlainText()
    tab.ray_info.click()
    assert tab.ray_info.popup.isVisible()
    for control in (tab.executor_combo, tab.dashboard_edit, tab.workers_spin, tab.test_button, tab.test_status):
        assert control.isVisibleTo(tab)
    assert tab.test_status.text() == "Ошибка проверки: сервер недоступен"
    assert tab.executor_combo.currentData() == "ray"
    assert tab.workers_spin.value() == 3
    assert writes == []
    tab.ray_info.popup.hide()


def test_settings_runs_full_probe_off_gui_thread_and_invalidates_edits(
    tmp_path: Path,
    qtbot,
    monkeypatch,
) -> None:
    tab = TrainingExecutionSettingsTab(_Settings())
    qtbot.addWidget(tab)
    assert (
        tab.findChild(QLabel, "trainingExecutionSettingsTitle").text()
        == "Настройки обучения"
    )
    tab.local_exchange_edit.setText(str(tmp_path))
    tab.cluster_exchange_edit.setText(tmp_path.as_posix())
    tab.storage_edit.setText("s3://test-bucket/ray-train")
    tab._runtime_dependency_service = type(
        "Runtime", (), {"python_command_for_component": lambda self, _name: (sys.executable,)}
    )()
    worker_threads = []
    captured = []

    def _probe(execution, **_kwargs):
        captured.append(execution)
        worker_threads.append(threading.get_ident())
        return _ready_result(execution, tmp_path)

    monkeypatch.setattr(
        "gui.training_execution_settings_tab.run_managed_ray_cluster_preflight",
        _probe,
    )

    main_thread = threading.get_ident()
    tab.test_button.click()
    qtbot.waitUntil(lambda: "Ray-кластер готов" in tab.test_status.text())

    assert captured[0].executor == "ray"
    assert worker_threads[0] != main_thread
    tab.workers_spin.setValue(tab.workers_spin.value() + 1)
    assert "требуется заново" in tab.test_status.text()


def test_controller_runs_exact_preflight_before_dataset_freeze(
    tmp_path: Path,
    qtbot,
    monkeypatch,
) -> None:
    execution = _execution(tmp_path / "exchange", workers=1)
    order = []

    class _Runtime:
        def python_command_for_component(self, _component: str):
            return (sys.executable,)

    def _probe(actual_execution, **_kwargs):
        order.append("preflight")
        return _ready_result(actual_execution, tmp_path)

    monkeypatch.setattr(
        "learning_workspace.training_controller.run_managed_ray_cluster_preflight",
        _probe,
    )
    controller = ImageTrainingController(
        program_mode_provider=lambda: "general",
        workspace_root=tmp_path,
        runtime_dependency_service=_Runtime(),
    )
    controller._preparation._current_context_revision = lambda: "1"
    controller._start_dataset_freeze = lambda: order.append("freeze")

    controller.start(
        TrainingLaunchRequest(
            task_ref="classification.single_label.v1",
            database_path=str(tmp_path / "draft.sqlite3"),
            artifact_root=str(tmp_path / "artifacts"),
            draft_id="dataset:test",
            expected_revision=1,
            architecture="resnet18",
            pretrained=False,
            epochs=1,
            batch_size=2,
            learning_rate=0.001,
            image_size=64,
            validation_fraction=0.2,
            test_fraction=0.1,
            seed=1,
            device="cpu",
            augmentation=False,
            execution=execution,
        )
    )
    qtbot.waitUntil(lambda: order == ["preflight", "freeze"])

    assert controller._ray_preflight_result is not None
    assert controller._frozen is None
    controller.shutdown()


def test_controller_rechecks_stale_preflight_before_submission(
    tmp_path: Path,
    qtbot,
) -> None:
    execution = _execution(tmp_path / "exchange", workers=1)
    controller = ImageTrainingController(
        program_mode_provider=lambda: "general",
        workspace_root=tmp_path,
        runtime_dependency_service=type(
            "Runtime",
            (),
            {"python_command_for_component": lambda self, _name: (sys.executable,)},
        )(),
    )
    controller._request = TrainingLaunchRequest(
        task_ref="classification.single_label.v1",
        database_path=str(tmp_path / "draft.sqlite3"),
        artifact_root=str(tmp_path / "artifacts"),
        draft_id="dataset:test",
        expected_revision=1,
        architecture="resnet18",
        pretrained=False,
        epochs=1,
        batch_size=2,
        learning_rate=0.001,
        image_size=64,
        validation_fraction=0.2,
        test_fraction=0.1,
        seed=1,
        device="cpu",
        augmentation=False,
        execution=execution,
    )
    controller._python_command = (sys.executable,)
    controller._preprocessing_preview_ready = True
    controller._ray_preflight_result = replace(
        _ready_result(execution, tmp_path),
        qualified_monotonic=time.monotonic() - RAY_PREFLIGHT_TTL_SECONDS - 1.0,
    )
    operations = []
    controller._start_ray_preflight = operations.append

    controller.continue_training()

    assert operations == ["learning.ray.preflight.before-submit"]
    assert controller._preprocessing_preview_ready is False
    controller.shutdown()


def test_local_training_does_not_run_ray_preflight(
    tmp_path: Path,
    qtbot,
    monkeypatch,
) -> None:
    class _Runtime:
        def python_command_for_component(self, _component: str):
            return (sys.executable,)

    monkeypatch.setattr(
        "learning_workspace.training_controller.run_managed_ray_cluster_preflight",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("Local training must not run Ray preflight")
        ),
    )
    controller = ImageTrainingController(
        program_mode_provider=lambda: "general",
        workspace_root=tmp_path,
        runtime_dependency_service=_Runtime(),
    )
    order = []
    controller._start_dataset_freeze = lambda: order.append("freeze")

    controller.start(
        TrainingLaunchRequest(
            task_ref="classification.single_label.v1",
            database_path=str(tmp_path / "draft.sqlite3"),
            artifact_root=str(tmp_path / "artifacts"),
            draft_id="dataset:test",
            expected_revision=1,
            architecture="resnet18",
            pretrained=False,
            epochs=1,
            batch_size=2,
            learning_rate=0.001,
            image_size=64,
            validation_fraction=0.2,
            test_fraction=0.1,
            seed=1,
            device="cpu",
            augmentation=False,
            execution=TrainingExecutionRequest(),
        )
    )

    assert order == ["freeze"]
    controller.shutdown()
