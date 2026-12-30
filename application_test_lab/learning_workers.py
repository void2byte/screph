"""Cancellable live training and runtime execution scenarios."""

from __future__ import annotations

import traceback
from typing import Any
from PySide6.QtCore import QTimer
from learning_workspace.demo_training_suite import DEFAULT_DEMO_SCENARIOS, DemoTrainingSuiteRunner

from .context import ScenarioContext
from .execution import ScenarioExecution


class RuntimeProbeExecution(ScenarioExecution):
    def __init__(self, context: ScenarioContext, parent=None) -> None:
        super().__init__(parent)
        self._context = context
        self._controller = None
        self._finished = False

    def start(self) -> None:
        try:
            store = self._context.ensure_demo_dataset()
            self._context.configure_test_ml_runtime()
            coordinator = self._context.ensure_learning()
            controller = coordinator._training_controller
            if controller is None:
                raise RuntimeError("Learning training controller is unavailable")
            self._controller = controller
            controller.environment_probe_ready.connect(self._ready)
            controller.environment_probe_failed.connect(self._failed)
            self.progress.emit(15, "Checking the PyTorch environment")
            coordinator._request_training_environment_probe()
            if coordinator.training_panel._environment_probe_status == "ready":
                QTimer.singleShot(
                    0,
                    lambda: self._complete_from_panel(store.summary().draft_id),
                )
        except Exception as error:
            self._finish_failed(str(error), traceback.format_exc())

    def _complete_from_panel(self, draft_id: str) -> None:
        panel = self._context.ensure_learning().training_panel
        self._finish_completed(
            {
                "draft_id": draft_id,
                "python_version": panel._environment_python_version,
                "torch_version": panel._environment_torch_version,
                "torchvision_version": panel._environment_torchvision_version,
                "cuda_available": panel._environment_cuda_available,
            }
        )

    def _ready(self, result: object) -> None:
        self._finish_completed(
            {
                "task_ref": str(getattr(result, "task_ref", "")),
                "architecture": str(getattr(result, "architecture", "")),
                "python_version": str(getattr(result, "python_version", "")),
                "torch_version": str(getattr(result, "torch_version", "")),
                "torchvision_version": str(
                    getattr(result, "torchvision_version", "")
                ),
                "cuda_available": bool(getattr(result, "cuda_available", False)),
            }
        )

    def _failed(self, _request_id: str, _task: str, _architecture: str, message: str) -> None:
        self._finish_failed(str(message), "")

    def _disconnect(self) -> None:
        if self._controller is None:
            return
        for signal, callback in (
            (self._controller.environment_probe_ready, self._ready),
            (self._controller.environment_probe_failed, self._failed),
        ):
            try:
                signal.disconnect(callback)
            except (RuntimeError, TypeError):
                pass

    def _finish_completed(self, evidence: dict[str, Any]) -> None:
        if self._finished:
            return
        self._finished = True
        self._disconnect()
        self.progress.emit(100, "The ML environment is ready")
        self.completed.emit(evidence)

    def _finish_failed(self, message: str, details: str) -> None:
        if self._finished:
            return
        self._finished = True
        self._disconnect()
        self.failed.emit(message, details)

    def cancel(self) -> None:
        if self._controller is not None and self._controller.is_probing_environment:
            self._controller.cancel_environment_probe()
        self._finish_failed("ML environment check cancelled", "")



class TrainingExecution(ScenarioExecution):
    def __init__(self, context: ScenarioContext, *, full_suite: bool, parent=None):
        super().__init__(parent)
        self._context = context
        self._full_suite = bool(full_suite)
        self._probe: RuntimeProbeExecution | None = None
        self._runner = None
        self._finished = False

    def start(self) -> None:
        self._probe = RuntimeProbeExecution(self._context, self)
        self._probe.progress.connect(
            lambda value, text: self.progress.emit(min(20, value // 5), text)
        )
        self._probe.completed.connect(self._start_training)
        self._probe.failed.connect(self._finish_failed)
        self._probe.start()

    def _start_training(self, probe_evidence: object) -> None:
        del probe_evidence
        try:
            coordinator = self._context.ensure_learning()
            if self._full_suite:
                runner = coordinator.demo_training_suite
            else:
                runner = DemoTrainingSuiteRunner(
                    panel=coordinator.training_panel,
                    controller_provider=lambda: coordinator._training_controller,
                    prepare_dataset=lambda: bool(
                        coordinator._prepare_bundled_demo_dataset()
                    ),
                    scenarios=(DEFAULT_DEMO_SCENARIOS[0],),
                    parent=self,
                )
            self._runner = runner
            runner.status_changed.connect(
                lambda text: self.progress.emit(35, str(text))
            )
            runner.scenario_started.connect(self._scenario_started)
            runner.scenario_completed.connect(self._scenario_completed)
            runner.completed.connect(self._completed)
            runner.failed.connect(lambda message: self._finish_failed(message, ""))
            runner.cancelled.connect(
                lambda: self._finish_failed("Training cancelled", "")
            )
            if self._full_suite:
                action = coordinator.demo_training_suite_action
                if action.shortcut().toString() != "F8":
                    raise RuntimeError("Full demo training action lost the F8 shortcut")
                action.trigger()
                if not runner.is_running:
                    raise RuntimeError("F8 QAction did not start the training suite")
            elif not runner.start():
                raise RuntimeError("Quick training scenario did not start")
        except Exception as error:
            self._finish_failed(str(error), traceback.format_exc())

    def _scenario_started(self, index: int, total: int, name: str) -> None:
        self.progress.emit(
            20 + int(60 * max(0, index - 1) / max(1, total)),
            f"Training {index}/{total}: {name}",
        )

    def _scenario_completed(self, index: int, total: int, run_id: str) -> None:
        self.progress.emit(
            20 + int(60 * index / max(1, total)),
            f"Run {run_id} finished",
        )

    def _completed(self, raw_results: object) -> None:
        if self._finished:
            return
        results = tuple(raw_results)
        expected = 2 if self._full_suite else 1
        if len(results) != expected:
            self._finish_failed(
                f"Expected {expected} training results, received {len(results)}",
                "",
            )
            return
        self._finished = True
        self._context.latest_training_results = results
        coordinator = self._context.ensure_learning()
        self.progress.emit(100, "Training finished")
        self.completed.emit(
            {
                "run_ids": [str(result.run_id) for result in results],
                "history_rows": coordinator.training_panel.run_history_table.rowCount(),
                "f8_action": self._full_suite,
            }
        )

    def _finish_failed(self, message: str, details: str = "") -> None:
        if self._finished:
            return
        self._finished = True
        self.failed.emit(str(message), str(details))

    def cancel(self) -> None:
        if self._probe is not None:
            self._probe.cancel()
        coordinator = self._context.ensure_learning()
        controller = coordinator._training_controller
        if controller is not None and controller.is_running:
            controller.cancel()
        self._finish_failed("Training cancelled", "")



class TrainingCandidateRuntimeExecution(ScenarioExecution):
    """Drive the real training panel into an exact Run and inspect preview."""

    def __init__(self, context: ScenarioContext, parent=None) -> None:
        super().__init__(parent)
        self._context = context
        self._training: TrainingExecution | None = None
        self._window = None
        self._finished = False
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(250)
        self._poll_timer.timeout.connect(self._poll_runtime)

    def start(self) -> None:
        self._training = TrainingExecution(
            self._context,
            full_suite=False,
            parent=self,
        )
        self._training.progress.connect(
            lambda value, message: self.progress.emit(
                min(55, int(value * 0.55)),
                message,
            )
        )
        self._training.completed.connect(self._open_runtime)
        self._training.failed.connect(self._finish_failed)
        self._training.start()

    def _open_runtime(self, _training_evidence: object) -> None:
        try:
            coordinator = self._context.ensure_learning()
            panel = coordinator.training_panel
            candidate = panel.current_candidate
            if candidate is None or not panel.candidate_runtime_button.isEnabled():
                raise RuntimeError(
                    "Training result is not available through the candidate Runtime action"
                )
            self.progress.emit(60, "Opening the candidate with the model validation button")
            runtime_failures: list[str] = []
            original_failure_reporter = coordinator._show_operation_failure
            coordinator._show_operation_failure = runtime_failures.append
            try:
                panel.candidate_runtime_button.click()
            finally:
                coordinator._show_operation_failure = original_failure_reporter
            if runtime_failures:
                raise RuntimeError(runtime_failures[-1])
            window = getattr(
                self._context.ensure_selector(),
                "_image_model_run_inspection_window",
                None,
            )
            if window is None:
                raise RuntimeError("Candidate Runtime button did not open Workbench")
            self._window = window
            store = self._context.ensure_demo_dataset()
            sample = store.list_samples(limit=1)[0]
            artifacts = coordinator._artifacts
            if artifacts is None:
                raise RuntimeError("Learning ArtifactStore is unavailable")
            source_path = artifacts.resolve_ref(sample.artifact_ref)
            window.source_selector.source_resolved.connect(self._source_ready)
            window.source_selector.resolution_failed.connect(
                lambda message: self._finish_failed(str(message), "")
            )
            self.progress.emit(65, "Recording the exact image source")
            window.source_selector.resolve_path(str(source_path))
        except Exception as error:
            self._finish_failed(str(error), traceback.format_exc())

    def _source_ready(self, _source: object) -> None:
        QTimer.singleShot(0, self._attach_and_start)

    def _attach_and_start(self) -> None:
        try:
            window = self._window
            if window is None:
                raise RuntimeError("Run and inspect was closed before attach")
            self.progress.emit(72, "Opening the selected image and model")
            window.attach_button.click()
            if window.controller.state.lifecycle.value != "attached":
                raise RuntimeError("Image-model Runtime target did not attach")
            self.progress.emit(78, "Starting the inference worker")
            window.start_button.click()
            self._poll_timer.start()
        except Exception as error:
            self._finish_failed(str(error), traceback.format_exc())

    def _poll_runtime(self) -> None:
        try:
            window = self._window
            if window is None:
                raise RuntimeError("Run and inspect disappeared during inference")
            state = window.controller.refresh_state()
            snapshot = state.control_snapshot
            runtime_state = (
                str(snapshot.state.get("state") or "")
                if snapshot is not None
                else ""
            )
            if runtime_state == "error":
                raise RuntimeError(str(snapshot.state.get("error") or "Runtime failed"))
            if runtime_state != "finished":
                return
            inspection = state.inspection_snapshot
            if inspection is None:
                raise RuntimeError("Run and inspect published no inspection result")
            from runtime.ml.model_target import MODEL_CLASSIFICATION_CHANNEL

            prediction = next(
                (
                    sample
                    for sample in inspection.latest_samples
                    if sample.channel_id == MODEL_CLASSIFICATION_CHANNEL
                ),
                None,
            )
            if prediction is None:
                raise RuntimeError("Candidate produced no classification channel")
            predictions = prediction.inline_payload.get("predictions")
            if not isinstance(predictions, (tuple, list)) or not predictions:
                raise RuntimeError("Candidate classification result is empty")
            metadata = dict(state.active_descriptor.metadata)
            evidence = {
                "run_id": str(self._context.latest_training_results[-1].run_id),
                "model_kind": str(metadata.get("model_kind") or ""),
                "target_id": str(state.active_descriptor.target_id),
                "source_id": str(prediction.frame_ref.source_id),
                "frames_processed": int(snapshot.state.get("frames_processed", 0)),
                "prediction_count": len(predictions),
                "terminal_receipt": bool(snapshot.state.get("terminal_receipt")),
                "runtime_state": runtime_state,
                "workbench_class": type(window).__name__,
            }
            if evidence["model_kind"] != "candidate":
                raise RuntimeError("Runtime did not preserve candidate identity")
            if evidence["frames_processed"] != 1 or not evidence["terminal_receipt"]:
                raise RuntimeError("Runtime image lifecycle did not finish exactly")
            self._finish_completed(evidence)
        except Exception as error:
            self._finish_failed(str(error), traceback.format_exc())

    def _finish_completed(self, evidence: dict[str, Any]) -> None:
        if self._finished:
            return
        self._finished = True
        self._poll_timer.stop()
        self.progress.emit(100, "Candidate verified in the Run and Validate window")
        window = self._window
        self._window = None
        if window is not None and not window.close():
            self.failed.emit("Run and inspect rejected close after test", "")
            return
        self.completed.emit(evidence)

    def _finish_failed(self, message: str, details: str = "") -> None:
        if self._finished:
            return
        self._finished = True
        self._poll_timer.stop()
        window = self._window
        self._window = None
        if window is not None:
            try:
                window.close()
            except RuntimeError:
                pass
        self.failed.emit(str(message), str(details))

    def cancel(self) -> None:
        if self._training is not None:
            self._training.cancel()
        self._finish_failed("Candidate validation cancelled in the Run and Validate window", "")

