"""Learning commands on the existing dataset, training and Workbench surfaces."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
import os

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from ..journeys.base import PrerequisiteUnavailable
from ..journeys.learning_catalog import _install_fixture_scope
from .content import SCENES
from .runtime import CandidateRuntime

RECIPE = dict(epochs_spin=1, batch_spin=4, image_size_spin=64,
              learning_rate_spin=0.001, validation_spin=0.2,
              test_fraction_spin=0.2, seed_spin=1701)
CHOICES = dict(architecture_combo="mobilenet_v3_small", device_combo="cpu",
               executor_combo="local", local_lifecycle_combo="attached")
CLASSIFICATION_PACKAGES = frozenset({"torch", "torchvision"})


def select_classification_packages(service):
    """Select only this TorchVision experiment's packages in owned Lab policy."""
    packages = service.manifest.component("ml.runtime").packages
    if not CLASSIFICATION_PACKAGES.issubset({package.id for package in packages}):
        raise RuntimeError(QCoreApplication.translate("ApplicationTestLab",
            "ML manifest does not declare the classification framework"))
    for package in packages:
        service.set_component_package_enabled(
            "ml.runtime", package.id, package.id in CLASSIFICATION_PACKAGES)


def sample_canvas_matches(co, sample, expected_pixels):
    from ..guided_tour.recording import image_digest
    source = co.canvas_adapter._canvas_controller.image_source
    return (co.canvas_adapter.current_sample_id == sample.sample_id
            and source is not None and source.source_ref == sample.artifact_ref
            and image_digest(source.image) == expected_pixels)


class AppliedLearningNavigation:
    def __init__(self, ex):
        self.ex = ex
        self.co = ex.selector.learning_workspace
        self.panel = self.co.training_panel
        self.prepared = False
        self.original = None
        self.controller = None
        self.candidate = None
        self.preview = False
        self.failure = ""
        self.scene_failure = None
        self.runtime = None
        self.future = None
        self.stop_requested = False
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="learning-demo-probe")
        ex.defer(self.close)

    def busy(self):
        return bool((self.future is not None and not self.future.done())
                    or (self.controller is not None and
                        (self.controller.is_running or self.controller.is_probing_environment))
                    or (self.prepared and (self.co._job_controller.is_running
                                           or self.co._model_catalog_refresh.busy)))

    def request_stop(self):
        self.stop_requested = True
        if self.controller is not None:
            self.controller.cancel()
        if self.prepared and self.co._job_controller.is_running:
            self.co._job_controller.cancel("Applied Learning demonstration cancelled")
        if self.prepared:
            self.co._model_catalog_refresh.invalidate()

    def close(self):
        if self.busy():
            raise RuntimeError("Learning workers remain active; scope restoration refused")
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.disconnect()
        if self.original is None:
            return
        original = self.original
        _install_fixture_scope(self.co, original["override"])
        self.co._refresh_dataset_choices(preferred_path=original["dataset"], open_canvas_sample=False)
        self.co.display_mode_combo.setCurrentIndex(original["display"])
        for name, value in original["recipe"].items():
            getattr(self.panel, name).setValue(value)
        for name, index in original["choices"].items():
            getattr(self.panel, name).setCurrentIndex(index)
        for name, value in original["checks"].items():
            getattr(self.panel, name).setChecked(value)
        self.co._on_runtime_dependency_snapshot(original["runtime_snapshot"])
        self.panel.workspace_tabs.setCurrentIndex(original["page"])
        if original["active"]:
            self.co.activate(open_canvas_sample=False)
        else:
            self.co.deactivate()
        self.ex.selector.capture_tabs.setCurrentIndex(original["tab"])
        self.ex.final_evidence["learning_scope_restored"] = (
            self.co._workspace_root_override == original["override"])

    def probe_checkpoint(self):
        if self.stop_requested or self.ex.cancel_requested:
            raise RuntimeError("Learning runtime inspection cancelled")

    def release_canvas(self):
        """Release the sample before the shared Canvas restoration owner runs."""
        if self.prepared:
            if self.busy():
                raise RuntimeError("Learning cannot release Canvas while workers are active")
            self.co.deactivate()

    def disconnect(self):
        if self.controller is None:
            return
        for signal, callback in ((self.controller.completed, self.trained),
                                 (self.controller.failed, self.failed),
                                 (self.controller.preprocessing_preview_ready, self.preview_ready),
                                 (self.controller.environment_probe_failed, self.probe_failed)):
            try:
                signal.disconnect(callback)
            except (RuntimeError, TypeError):
                pass

    def failed(self, message):
        self.failure = str(message)

    def probe_failed(self, _request_id, _task, _architecture, message):
        self.failure = str(message)

    def preview_ready(self, _payload):
        self.preview = True

    def trained(self, candidate):
        self.candidate = candidate

    def check_failure(self):
        if self.failure:
            raise RuntimeError(self.failure)

    def recover_scene(self, error):
        # A failed prerequisite cannot produce a candidate or a Runtime target.
        # Retain its cause rather than clicking unavailable downstream controls.
        if self.scene_failure is None:
            self.scene_failure = error

    def prepare(self, surface):
        if surface not in {scene.surface for scene in SCENES}:
            raise ValueError("Unknown Learning demonstration scene")
        if not self.prepared:
            co, ex = self.co, self.ex
            co._ensure_project_scope(open_canvas_sample=False)
            yield ex.wait(lambda: not co._model_catalog_refresh.busy,
                          "Learning catalog settled before demo scope", 30)
            if co._training_data_locked() or co._job_controller.is_running:
                raise PrerequisiteUnavailable("Learning занят; демонстрация не заменяет текущий запуск")
            self.original = dict(override=co._workspace_root_override, active=co.active,
                dataset=str(co.current_store.database_path) if co.current_store is not None else "",
                display=co.display_mode_combo.currentIndex(), page=self.panel.workspace_tabs.currentIndex(),
                runtime_snapshot=co._runtime_dependency_service.load_snapshot(),
                tab=ex.selector.capture_tabs.currentIndex(),
                recipe={name: getattr(self.panel, name).value() for name in RECIPE},
                choices={name: getattr(self.panel, name).currentIndex() for name in CHOICES},
                checks={name: getattr(self.panel, name).isChecked()
                        for name in ("pretrained_checkbox", "augmentation_checkbox")})
            _install_fixture_scope(co, ex.output / "learning")
            co.activate(open_canvas_sample=False)
            self.prepared = True
        self.ex.set_host(self.ex.selector)
        yield self.ex.settle(self.ex.presentation.timing.feedback)

    def present(self, surface):
        if self.scene_failure is not None:
            raise self.scene_failure
        handler = {"flowers": self.flowers, "label": self.label, "agent": self.agent,
                   "recipe": self.recipe, "preview": self.preprocessing,
                   "candidate": self.result, "runtime": self.inference}[surface.rsplit(".", 1)[1]]
        return (yield from handler())

    def flowers(self):
        co, ex = self.co, self.ex
        co.demo_dataset_action.trigger()
        self.store = co.current_store
        if self.store is None or self.store.summary().sample_count != 300:
            raise RuntimeError("Flowers demo action did not open 300 photographs")
        self.sample = next(sample for sample in self.store.list_samples(limit=300)
                           if sample.state.label_id == "class:flowers-daisy")
        panel = co.classification_panel
        index = panel.model.ensure_sample_loaded(self.sample.sample_id)
        if not index.isValid():
            raise RuntimeError("Selected flower photograph is absent from GUI")
        panel.sample_view.scrollTo(index)
        yield ex.settle()
        position = panel.sample_view.visualRect(index).center()
        yield from ex.presentation.click(panel.sample_view.viewport(), position=lambda: position)
        if panel.sample_view.currentIndex() != index:
            raise RuntimeError("Photo gesture did not select the intended sample")
        self.source_path = co._artifacts.resolve_ref(self.sample.artifact_ref)
        from PySide6.QtGui import QImageReader
        from ..guided_tour.recording import image_digest
        reader = QImageReader(str(self.source_path))
        reader.setAutoTransform(True)
        image = reader.read()
        if image.isNull():
            raise RuntimeError("Selected flower photograph cannot be decoded")
        self.sample_pixels = image_digest(image)
        yield from ex.presentation.click(panel.open_on_canvas_button)
        yield ex.wait(lambda: sample_canvas_matches(co, self.sample, self.sample_pixels),
                      "Selected flower sample and exact pixels opened on Canvas", 15)
        provenance = dict(sample_count=300, class_count=5, license="CC-BY-2.0",
            notice="learning_workspace/demo_assets/flowers_mini/LICENSE",
            upstream="https://storage.googleapis.com/download.tensorflow.org/example_images/flower_photos.tgz",
            sample_id=self.sample.sample_id, source_digest=self.sample.content_sha256,
            canvas_sample_id=co.canvas_adapter.current_sample_id,
            canvas_pixels_digest=self.sample_pixels)
        ex.final_evidence["learning_photos"] = provenance
        return [provenance]

    def label(self):
        ex, panel = self.ex, self.co.classification_panel
        if not sample_canvas_matches(self.co, self.sample, self.sample_pixels):
            raise RuntimeError("Class annotation Canvas no longer shows the selected photograph")
        revision = self.store.revision
        yield from ex.presentation.click(panel.clear_class_button)
        if self.store.get_sample(self.sample.sample_id).state.label_id is not None:
            raise RuntimeError("GUI did not remove the photograph class")
        yield from ex.presentation.click(panel.class_button("class:flowers-daisy"))
        if (self.store.get_sample(self.sample.sample_id).state.label_id != "class:flowers-daisy"
                or self.store.revision != revision + 2):
            raise RuntimeError("GUI did not persist the photograph class correction")
        evidence = dict(sample_id=self.sample.sample_id, revision_before=revision,
                        revision_after=self.store.revision, assigned_class="class:flowers-daisy")
        ex.final_evidence["learning_label"] = evidence
        yield from ex.presentation.point(panel.summary_label)
        return [evidence]

    def agent(self):
        from ..recorded_agent_demo.presentation import show_recorded_agent
        yield from show_recorded_agent(self.ex, "learning")
        self.ex.set_host(self.ex.selector)
        self.co.activate(open_canvas_sample=False)
        return [{"recording_id": "learning", "execution": "recorded"}]

    def recipe(self):
        ex, co, panel = self.ex, self.co, self.panel
        yield from ex.presentation.choose(co.display_mode_combo, "advanced")
        panel.workspace_tabs.setCurrentIndex(0)
        for name, value in CHOICES.items():
            yield from ex.presentation.choose(getattr(panel, name), value)
        for name in ("pretrained_checkbox", "augmentation_checkbox"):
            widget = getattr(panel, name)
            if widget.isChecked():
                yield from ex.presentation.click(widget)
        for name, value in RECIPE.items():
            widget = getattr(panel, name)
            yield from ex.presentation.point(widget)
            widget.setFocus()
            widget.selectAll()
            QTest.keyClicks(widget, widget.textFromValue(value))
            QTest.keyClick(widget, Qt.Key.Key_Tab)
            if abs(widget.value() - value) > 0.000001:
                raise RuntimeError("Training parameter input differs: " + name)
        service = co._runtime_dependency_service
        settings = ex.selector.settings_manager
        config = os.environ.get("SCREPH_CONFIG_DIR", "")
        settings_path = getattr(settings, "settings_path", None)
        if (QApplication.instance().property("screph.test_mode") is True and config and settings_path
                and Path(settings_path).resolve().is_relative_to(Path(config).resolve())):
            ex.preserve_setting("runtime_dependencies.components", deepcopy(service.load_policy()))
            service.set_component_custom_path("ml.runtime", str(ex.context.python_executable))
            service.set_component_enabled("ml.runtime", True)
            # LAP belongs to the tracking workflow. This disposable CPU
            # classification experiment uses TorchVision, without downloads.
            select_classification_packages(service)
            ex.final_evidence["learning_test_package_selection"] = {
                "packages":sorted(CLASSIFICATION_PACKAGES),"scope":"disposable_lab_policy",
                "full_ml_runtime_pack_qualified":False}
        # Outside disposable Lab settings, retain the selected ML runtime.
        self.future = self.pool.submit(service.refresh_status, save=False,
                                       component_ids=("ml.runtime",), notify=False,
                                       cancel_check=self.probe_checkpoint,
                                       python_probe_timeout_sec=60)
        yield ex.wait(self.future.done, "Production ML runtime probe finished", 240)
        try:
            snapshot = self.future.result()
        except Exception as error:
            raise PrerequisiteUnavailable("Проверка ML-среды не завершена: " + str(error)) from error
        component = next(item for item in snapshot.components if item.id == "ml.runtime")
        ex.final_evidence["learning_runtime_readiness"] = dict(
            status=component.status, path=component.path,
            selected_source=component.selected_source, error=component.last_error)
        if component.status != "valid":
            raise PrerequisiteUnavailable("ML-среда не готова: " + str(component.last_error or component.status))
        co._on_runtime_dependency_snapshot(snapshot)
        self.controller = co._training_controller
        if self.controller is None:
            raise RuntimeError("Learning training controller is unavailable")
        self.controller.completed.connect(self.trained)
        self.controller.failed.connect(self.failed)
        self.controller.preprocessing_preview_ready.connect(self.preview_ready)
        self.controller.environment_probe_failed.connect(self.probe_failed)
        co._request_training_environment_probe()

        def ready():
            if self.failure:
                raise PrerequisiteUnavailable("ML worker probe failed: " + self.failure)
            return panel._environment_probe_status == "ready"
        yield ex.wait(ready, "Exact model environment probe passed", 90)
        command = service.python_command_for_component("ml.runtime")
        evidence = dict(runtime_status=component.status, python_command=command,
                        torch_version=panel._environment_torch_version,
                        torchvision_version=panel._environment_torchvision_version,
                        architecture=CHOICES["architecture_combo"], recipe=RECIPE,
                        pretrained=False, augmentation=False)
        ex.final_evidence["learning_experiment"] = evidence
        return [evidence]

    def preprocessing(self):
        ex, panel = self.ex, self.panel
        yield ex.wait(lambda: panel.refresh_readiness().can_start,
                      "Dataset and selected experiment are ready", 30)
        yield from ex.presentation.click(panel.start_button)

        def preview_ready():
            self.check_failure()
            return self.preview and panel.training_continue_button.isEnabled()
        yield ex.wait(preview_ready, "Frozen dataset preprocessing preview is available", 120)
        yield from ex.presentation.point(panel.training_continue_button)
        yield ex.settle(1)
        yield from ex.presentation.click(panel.training_continue_button)

        def completed():
            self.check_failure()
            return self.candidate is not None and not self.controller.is_running
        yield ex.wait(completed, "One real CPU epoch completed", 240)
        return [{"preview_confirmed": True, "run_id": self.candidate.run_id, "epochs": 1}]

    def result(self):
        from runtime.portable_values import portable_to_document
        candidate, panel, artifacts = self.candidate, self.panel, self.co._artifacts
        if panel.current_candidate != candidate or panel.run_history_table.rowCount() < 1:
            raise RuntimeError("The exact completed candidate is absent from Learning history")
        for ref, expected in ((candidate.checkpoint_ref, candidate.checkpoint_digest),
                              (candidate.metrics_ref, candidate.metrics_digest),
                              (candidate.candidate_manifest_ref, candidate.candidate_manifest_digest)):
            if artifacts.current_digest(ref) != expected:
                raise RuntimeError("Training artifact digest differs")
        panel.workspace_tabs.setCurrentIndex(1)
        yield self.ex.settle()
        yield from self.ex.presentation.point(panel.run_history_table)
        evidence = dict(run_id=candidate.run_id, epochs=1, metrics=portable_to_document(dict(candidate.metrics)),
                        checkpoint_ref=candidate.checkpoint_ref,
                        checkpoint_digest=candidate.checkpoint_digest,
                        candidate_manifest_ref=candidate.candidate_manifest_ref,
                        history_rows=panel.run_history_table.rowCount())
        self.ex.final_evidence["learning_candidate"] = evidence
        return [evidence]

    def inference(self):
        ex, panel = self.ex, self.panel
        panel.workspace_tabs.setCurrentIndex(2)
        yield ex.settle(ex.presentation.timing.feedback)
        yield from ex.presentation.click(panel.candidate_runtime_button)
        window = getattr(ex.selector, "_image_model_run_inspection_window", None)
        if window is None:
            raise RuntimeError("Candidate action did not open Run and inspect")
        self.runtime = CandidateRuntime(ex, window, expected_path=self.source_path,
                                        expected_digest=self.sample.content_sha256)
        ex.set_host(window)
        window.source_selector.resolve_path(str(self.source_path))
        yield ex.wait(self.runtime.ready, "Exact photograph source resolved", 30)
        yield from ex.presentation.point(window.source_selector.source_label)
        yield from ex.presentation.click(window.attach_button)
        if window.controller.state.lifecycle.value != "attached":
            raise RuntimeError("Candidate Runtime target did not attach")
        yield from ex.presentation.click(window.start_button)
        yield ex.wait(self.runtime.terminal, "Real image inference completed", 90)
        evidence = self.runtime.evidence(self.candidate)
        yield ex.settle(2)
        evidence["screenshot"] = ex.screenshot("learning-runtime-prediction")
        ex.final_evidence["learning_runtime"] = evidence
        ex.set_host(ex.selector)
        self.runtime.cleanup.request()
        yield ex.wait(self.runtime.cleanup_ready, "Model Runtime workers settled", 40)
        return [evidence]
