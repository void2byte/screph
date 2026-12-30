"""Real GUI training and explicit locked-test evaluation for all three tasks."""

from __future__ import annotations

import traceback
from pathlib import Path
from time import monotonic

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (
    QApplication,
    QDialogButtonBox,
    QFileDialog,
    QLineEdit,
    QMessageBox,
)

from learning_workspace.training_panel import ModelPromotionDialog

from .execution import ScenarioExecution
from .journeys.base import PrerequisiteUnavailable

TASKS = {
    "classification": ("flowers-mini", "mobilenet_v3_small", 128),
    "detection": ("penn-fudan-detection", "fasterrcnn_mobilenet_v3_large_320_fpn", 128),
    "segmentation": ("penn-fudan-segmentation", "maskrcnn_resnet50_fpn", 128),
}


class LearningTrainingEvaluationExecution(ScenarioExecution):
    def __init__(self, context, *, task: str, parent=None):
        super().__init__(parent)
        self.context = context
        self.task = task
        self.controller = None
        self.result = None
        self.stage = "ready"
        self.finished = False
        self.preview_confirmed = False
        self.evaluation_confirmed = False
        self.ready_deadline = 0.0
        self.last_blockers = None
        self.evidence = None
        self.model = None
        self.native_dialogs_disabled = None
        self.file_dialog = None
        self.file_deadline = 0.0
        self.promotion_deadline = 0.0
        self.timer = QTimer(self)
        self.timer.setInterval(200)
        self.timer.timeout.connect(self._tick)

    def start(self):
        try:
            coordinator = self.context.ensure_learning()
            self.native_dialogs_disabled = QApplication.testAttribute(
                Qt.ApplicationAttribute.AA_DontUseNativeDialogs
            )
            QApplication.setAttribute(
                Qt.ApplicationAttribute.AA_DontUseNativeDialogs, True
            )
            coordinator.activate()
            self.context.configure_test_ml_runtime()
            token, architecture, size = TASKS[self.task]
            dataset_path = self.context.workspace_root / "datasets" / token / "draft.sqlite3"
            if not dataset_path.is_file():
                if self.task == "classification":
                    raise PrerequisiteUnavailable(
                        "Prepared bundled Flowers classification fixture is absent. "
                        "Install it into the workspace with "
                        "learning_workspace.demo_dataset.install_flowers_demo before this scenario."
                    )
                raise PrerequisiteUnavailable(
                    f"Prepared Penn-Fudan {self.task} fixture is absent. "
                    "Prepare the workspace with application_test_lab.learning_fixtures "
                    "and the verified Penn-Fudan archive before this scenario."
                )
            path = str(dataset_path.resolve(strict=True))
            combo = coordinator.dataset_panel.dataset_combo
            index = combo.findData(path)
            if index < 0:
                raise RuntimeError(
                    f"Prepared dataset is absent from GUI catalog: {token}"
                )
            combo.setCurrentIndex(index)
            if Path(coordinator.current_store.database_path) != Path(path):
                raise RuntimeError(
                    "GUI dataset selection did not open the requested draft"
                )
            if coordinator.dataset_panel.dataset_combo.currentData() != path:
                raise RuntimeError("Active task panel displays a different dataset")
            self._select(coordinator.display_mode_combo, "advanced")
            panel = coordinator.training_panel
            for combo, value in (
                (panel.architecture_combo, architecture),
                (panel.device_combo, "cpu"),
                (panel.executor_combo, "local"),
                (panel.local_lifecycle_combo, "attached"),
            ):
                self._select(combo, value)
            panel.pretrained_checkbox.setChecked(False)
            panel.epochs_spin.setValue(2)
            panel.batch_spin.setValue(4 if self.task == "classification" else 2)
            panel.image_size_spin.setValue(size)
            panel.learning_rate_spin.setValue(0.001)
            panel.validation_spin.setValue(0.2)
            panel.test_fraction_spin.setValue(0.2)
            panel.seed_spin.setValue(1701)
            panel.augmentation_checkbox.setChecked(False)
            self.controller = coordinator._training_controller
            self.controller.preprocessing_preview_ready.connect(self._preview)
            self.controller.completed.connect(self._trained)
            self.controller.failed.connect(self._fail)
            self.controller.environment_probe_failed.connect(self._probe_failed)
            coordinator._request_training_environment_probe()
            self.progress.emit(5, f"{self.task}: checking environment and data readiness")
            self.ready_deadline = monotonic() + 90
            self.timer.start()
        except PrerequisiteUnavailable as error:
            self._block(str(error))
        except Exception as error:
            self._fail(str(error))

    @staticmethod
    def _select(combo, value):
        index = combo.findData(value)
        if index < 0:
            raise RuntimeError(f"Required GUI option is absent: {value}")
        combo.setCurrentIndex(index)

    def _probe_failed(self, _request_id, _task, _architecture, message):
        self._fail(message)

    def _preview(self, _payload):
        QTimer.singleShot(0, self._confirm_preview)

    def _confirm_preview(self):
        if self.finished:
            return
        panel = self.context.ensure_learning().training_panel
        if not panel.training_continue_button.isEnabled():
            self._fail("Preprocessing preview did not enable its confirmation button")
            return
        self.preview_confirmed = True
        panel.training_continue_button.click()
        self.progress.emit(25, f"{self.task}: training for two epochs on the CPU")

    def _trained(self, result):
        self.result = result
        self.stage = "trained"

    def _tick(self):
        if self.finished:
            return
        try:
            coordinator = self.context.ensure_learning()
            panel = coordinator.training_panel
            if self.stage == "ready":
                readiness = panel.refresh_readiness()
                blockers = tuple(readiness.blockers)
                if blockers != self.last_blockers:
                    self.last_blockers = blockers
                    self.progress.emit(10, "Readiness: " + repr(blockers))
                if monotonic() > self.ready_deadline:
                    raise RuntimeError("Training readiness timeout: " + repr(blockers))
                if readiness.can_start and panel.start_button.isEnabled():
                    self.stage = "training"
                    panel.start_button.click()
            elif self.stage == "trained" and not self.controller.is_running:
                if not self.preview_confirmed or panel.current_candidate != self.result:
                    raise RuntimeError(
                        "GUI did not expose the exact completed candidate"
                    )
                if panel.run_history_table.rowCount() < 1:
                    raise RuntimeError("Completed run is absent from GUI history")
                if not panel.final_evaluation_button.isEnabled():
                    raise RuntimeError(panel.final_evaluation_status_label.text())
                panel.workspace_tabs.setCurrentIndex(1)
                self.stage = "confirm-evaluation"
                QTimer.singleShot(100, self._confirm_evaluation)
                panel.final_evaluation_button.click()
            elif (
                self.stage == "evaluating"
                and not coordinator._job_controller.is_running
            ):
                evaluation = coordinator._current_final_evaluation
                if evaluation is None:
                    raise RuntimeError(
                        "Final evaluation ended without a published result"
                    )
                if (
                    evaluation.source_run_id != self.result.run_id
                    or evaluation.test_sample_count < 1
                ):
                    raise RuntimeError(
                        "Evaluation identity or test sample accounting differs"
                    )
                artifacts = coordinator._artifacts
                for ref, digest in (
                    (self.result.checkpoint_ref, self.result.checkpoint_digest),
                    (
                        self.result.candidate_manifest_ref,
                        self.result.candidate_manifest_digest,
                    ),
                    (self.result.metrics_ref, self.result.metrics_digest),
                    (evaluation.result_ref, evaluation.result_digest),
                    (evaluation.metrics_ref, evaluation.metrics_digest),
                ):
                    if artifacts.current_digest(ref) != digest:
                        raise RuntimeError(
                            f"Published artifact integrity differs: {ref}"
                        )
                if panel.final_evaluation_table.rowCount() < 1:
                    raise RuntimeError(
                        "Final evaluation metrics are absent from the GUI"
                    )
                screenshot = self.context.workspace_root / f"{self.task}-results.png"
                if not self.context.ensure_selector().grab().save(str(screenshot)):
                    raise RuntimeError("Could not save the GUI evidence screenshot")
                self.evidence = {
                    "task": self.task,
                    "architecture": TASKS[self.task][1],
                    "epochs": 2,
                    "run_id": self.result.run_id,
                    "sample_count": coordinator.current_store.summary().sample_count,
                    "preview_confirmed": self.preview_confirmed,
                    "evaluation_confirmed": self.evaluation_confirmed,
                    "test_sample_count": evaluation.test_sample_count,
                    "metrics": dict(self.result.metrics),
                    "test_metrics": dict(evaluation.metrics),
                    "checkpoint_ref": self.result.checkpoint_ref,
                    "evaluation_ref": evaluation.result_ref,
                    "history_rows": panel.run_history_table.rowCount(),
                    "screenshot": str(screenshot),
                }
                panel.workspace_tabs.setCurrentIndex(2)
                if not panel.promote_button.isEnabled():
                    raise RuntimeError(
                        "Completed candidate cannot be promoted through GUI"
                    )
                self.stage = "confirm-promotion"
                self.progress.emit(
                    82, f"{self.task}: publishing the model through the dialog"
                )
                QTimer.singleShot(100, self._confirm_promotion)
                panel.promote_button.click()
            elif (
                self.stage == "promoting" and not coordinator._job_controller.is_running
            ):
                if coordinator._pending_promotion_candidate is not None:
                    return
                catalog_status = panel.model_catalog_status
                if catalog_status.state in {"checking", "idle"} and monotonic() < self.promotion_deadline:
                    return
                if catalog_status.state != "ready":
                    raise RuntimeError(
                        "Promoted-model catalog did not finish verification: "
                        + str(catalog_status.label.text())
                    )
                model = self._select_promoted_candidate(panel, self.result)
                if model is None and monotonic() < self.promotion_deadline:
                    return
                if model is None:
                    raise RuntimeError(
                        "The verified GUI catalog did not expose the promoted candidate "
                        f"{self.result.run_id} with its trained checkpoint; "
                        f"state={catalog_status.state}, count={panel.promoted_combo.count()}"
                    )
                if (model.checkpoint_ref != self.result.checkpoint_ref
                        or model.checkpoint_digest != self.result.checkpoint_digest):
                    raise RuntimeError("Promotion did not preserve the trained checkpoint")
                if model.evaluation_status != "final_test_completed":
                    raise RuntimeError(
                        f"Promotion lost locked-test evidence: {model.evaluation_status}"
                    )
                self.model = model
                if panel.make_active_button.isEnabled():
                    self.stage = "activating"
                    panel.make_active_button.click()
                    return
                self._show_inference_preview(panel, model)
            elif self.stage == "activating":
                catalog_status = panel.model_catalog_status
                if catalog_status.state == "checking":
                    return
                if catalog_status.state != "ready":
                    raise RuntimeError(
                        "Activated-model catalog did not finish verification: "
                        + str(catalog_status.label.text())
                    )
                model = panel.promoted_combo.currentData()
                if (
                    model is None
                    or model.model_id != self.model.model_id
                    or model.checkpoint_digest != self.result.checkpoint_digest
                    or not model.is_active
                ):
                    raise RuntimeError("GUI did not activate the promoted model")
                self._show_inference_preview(panel, model)
            elif (
                self.stage == "inference" and not coordinator._job_controller.is_running
            ):
                payload = coordinator._inference_result
                if payload is None or len(payload["results"]) != 1:
                    raise RuntimeError(
                        "Model preview did not display one real inference result"
                    )
                if payload["task_ref"] != self.model.task_ref:
                    raise RuntimeError("Preview task differs from promoted model")
                self.evidence["inference_images"] = 1
                screenshot = (
                    self.context.workspace_root / f"{self.task}-model-preview.png"
                )
                if not self.context.ensure_selector().grab().save(str(screenshot)):
                    raise RuntimeError("Could not save inference screenshot")
                self.evidence["inference_screenshot"] = str(screenshot)
                panel.inference_close_button.click()
                if (
                    coordinator._inference_result is not None
                    or not coordinator.dataset_panel.isEnabled()
                ):
                    raise RuntimeError(
                        "Closing inference did not restore dataset editing"
                    )
                self._disconnect()
                self.completed.emit(self.evidence)
        except Exception as error:
            self._fail(str(error))

    def _show_inference_preview(self, panel, model):
        if not model.is_active:
            raise RuntimeError("GUI did not activate the promoted model")
        self.model = model
        self.evidence["model_id"] = model.model_id
        self.evidence["model_active"] = True
        self.evidence["evaluation_status"] = model.evaluation_status
        self.stage = "choose-image"
        self.progress.emit(
            90, f"{self.task}: opening an image for model validation"
        )
        if not panel.inference_button.isEnabled():
            raise RuntimeError("Promoted model preview action is disabled")
        QTimer.singleShot(100, self._choose_inference_image)
        panel.inference_button.click()

    @staticmethod
    def _select_promoted_candidate(panel, result):
        """Choose the exact run's verified GUI model, even if an older model is selected."""
        combo = panel.promoted_combo
        for index in range(combo.count()):
            model = combo.itemData(index)
            if (model is not None and model.checkpoint_ref == result.checkpoint_ref
                    and model.checkpoint_digest == result.checkpoint_digest):
                if combo.currentIndex() != index:
                    combo.setCurrentIndex(index)
                return combo.currentData()
        return None

    def _confirm_evaluation(self):
        if self.finished or self.stage != "confirm-evaluation":
            return
        dialog = QApplication.activeModalWidget()
        if not isinstance(dialog, QMessageBox):
            self._fail("Locked-test confirmation dialog did not open")
            return
        button = dialog.button(QMessageBox.StandardButton.Yes)
        if button is None:
            self._fail("Locked-test confirmation has no Yes action")
            return
        self.stage = "evaluating"
        self.evaluation_confirmed = True
        button.click()
        self.progress.emit(75, f"{self.task}: running final validation on the locked test set")

    def _confirm_promotion(self):
        if self.finished:
            return
        dialog = QApplication.activeModalWidget()
        if not isinstance(dialog, ModelPromotionDialog):
            self._fail("Model promotion dialog did not open")
            return
        dialog.name_edit.setText(f"Test Lab {self.task}")
        self.stage = "promoting"
        self.promotion_deadline = monotonic() + 90
        dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).click()

    def _choose_inference_image(self):
        if self.finished:
            return
        dialog = QApplication.activeModalWidget()
        if not isinstance(dialog, QFileDialog):
            self._fail("Model inference file chooser did not open")
            return
        coordinator = self.context.ensure_learning()
        sample = coordinator.current_store.list_samples(limit=1)[0]
        path = coordinator._artifacts.resolve_ref(sample.artifact_ref)
        editor = dialog.findChild(QLineEdit, "fileNameEdit")
        if editor is None:
            self._fail("Model inference file chooser has no filename field")
            return
        editor.setText(str(path))
        self.file_dialog = dialog
        self.file_deadline = monotonic() + 10
        QTimer.singleShot(100, self._accept_inference_file)

    def _accept_inference_file(self):
        if self.finished:
            return
        dialog = self.file_dialog
        buttons = dialog.findChild(QDialogButtonBox)
        button = (
            buttons.button(QDialogButtonBox.StandardButton.Open) if buttons else None
        )
        if button is not None and button.isEnabled():
            self.stage = "inference"
            button.click()
            self.progress.emit(92, f"{self.task}: inference preview started")
        elif monotonic() < self.file_deadline:
            QTimer.singleShot(100, self._accept_inference_file)
        else:
            dialog.reject()
            self._fail("Model inference file chooser did not enable Open")

    def _disconnect(self):
        self.finished = True
        self.timer.stop()
        if self.native_dialogs_disabled is not None:
            QApplication.setAttribute(
                Qt.ApplicationAttribute.AA_DontUseNativeDialogs,
                self.native_dialogs_disabled,
            )
        if self.controller is not None:
            for signal, callback in (
                (self.controller.preprocessing_preview_ready, self._preview),
                (self.controller.completed, self._trained),
                (self.controller.failed, self._fail),
                (self.controller.environment_probe_failed, self._probe_failed),
            ):
                signal.disconnect(callback)

    def _fail(self, message):
        if not self.finished:
            self._disconnect()
            self.failed.emit(str(message), traceback.format_exc())

    def _block(self, message):
        if not self.finished:
            self._disconnect()
            self.blocked.emit(str(message), "")

    def cancel(self):
        if self.finished:
            return
        coordinator = self.context.ensure_learning()
        if self.controller is not None:
            if self.controller.is_running:
                self.controller.cancel()
            if self.controller.is_probing_environment:
                self.controller.cancel_environment_probe()
        if coordinator._job_controller.is_running:
            coordinator._job_controller.cancel()
        self._fail("Training/evaluation scenario cancelled")
