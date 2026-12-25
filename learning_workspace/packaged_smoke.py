"""Bounded Learning GUI contract exercised inside the packaged executable."""

from __future__ import annotations

from pathlib import Path
import sys

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from learning_data import (
    CLASSIFICATION_TASK_REF,
    DETECTION_TASK_REF,
    INSTANCE_SEGMENTATION_TASK_REF,
    ClassificationDraftStore,
    ClassificationVersionRequest,
    ImageClassDefinition,
    ImageSampleImport,
    MediaSourceKind,
    freeze_classification_version,
)
from project_core import ArtifactStore
from runtime.dependencies import default_runtime_dependency_manifest
from training_experiments.torchvision_weights import (
    supported_weight_architectures,
    torchvision_weight_asset,
)

from .coordinator import LearningWorkspaceCoordinator
from .detection_canvas import DetectionCanvasController
from .training_controller import TrainingEnvironmentProbeResult
from .training_panel import ImageTrainingPanel, TrainingLaunchRequest

_ML_SDK_ROOTS = ("timm", "torch", "torchvision", "ultralytics")
_REQUIRED_WORKER_IMPORTS = (
    "training_experiments.classification_worker",
    "training_experiments.detection_worker",
    "training_experiments.inference_worker",
    "training_experiments.resume_checkpoint",
    "training_experiments.run_control.recovery",
    "training_experiments.run_control.supervisor",
    "training_experiments.sam2_mask_propagation_worker",
    "training_experiments.segmentation_worker",
    "training_experiments.ultralytics_detection_worker",
    "training_experiments.ultralytics_segmentation_worker",
)


def _environment_result(
    panel: ImageTrainingPanel,
    *,
    weights_status: str,
) -> TrainingEnvironmentProbeResult:
    request_id = "packaged-probe-contract"
    panel.set_environment_probe_busy(request_id, panel.training_task_ref, panel.training_architecture)
    asset = torchvision_weight_asset(
        panel.training_task_ref,
        panel.training_architecture,
    )
    return TrainingEnvironmentProbeResult(
        request_id=request_id,
        task_ref=panel.training_task_ref,
        architecture=panel.training_architecture,
        python_version="3.12.10",
        torch_version="2.6.0",
        torchvision_version=asset.torchvision_version,
        backend_ref="backend:torchvision",
        backend_version=asset.torchvision_version,
        cuda_available=False,
        cuda_device_name=None,
        pretrained_weights_status=weights_status,
        pretrained_weights_filename=asset.filename,
        pretrained_weights_digest=(asset.digest if weights_status == "valid" else None),
    )


def run_learning_gui_cpu_contract(
    workspace_root: str | Path,
    *,
    ignore_preexisting_ml_sdks: bool = False,
) -> dict[str, object]:
    """Exercise the packaged GUI-to-training boundary without starting training."""

    root = Path(workspace_root).expanduser().resolve(strict=True)
    preexisting_ml_sdk_roots = {
        root_name
        for root_name in _ML_SDK_ROOTS
        if root_name in sys.modules
        or any(name.startswith(f"{root_name}.") for name in sys.modules)
    }
    application = QApplication.instance()
    if application is None:
        application = QApplication(["screph-packaged-learning-contract"])

    if not isinstance(LearningWorkspaceCoordinator, type) or not isinstance(
        DetectionCanvasController,
        type,
    ):
        raise RuntimeError("Packaged Learning workspace composition is unavailable")

    classification_architectures = supported_weight_architectures(
        CLASSIFICATION_TASK_REF
    )
    detection_architectures = supported_weight_architectures(DETECTION_TASK_REF)
    segmentation_architectures = supported_weight_architectures(
        INSTANCE_SEGMENTATION_TASK_REF
    )
    if classification_architectures != (
        "mobilenet_v3_small",
        "resnet18",
        "efficientnet_b0",
        "convnext_tiny",
        "efficientnet_v2_s",
        "resnet50",
        "swin_v2_t",
    ) or detection_architectures != (
        "fasterrcnn_mobilenet_v3_large_320_fpn",
        "fasterrcnn_resnet50_fpn_v2",
        "ssdlite320_mobilenet_v3_large",
        "retinanet_resnet50_fpn_v2",
        "fcos_resnet50_fpn",
    ) or segmentation_architectures != (
        "maskrcnn_resnet50_fpn",
        "maskrcnn_resnet50_fpn_v2",
    ):
        raise RuntimeError("Packaged TorchVision weight catalog is incomplete")

    component = default_runtime_dependency_manifest().component("ml.runtime")
    missing_worker_imports = tuple(
        name
        for name in _REQUIRED_WORKER_IMPORTS
        if name not in component.required_imports
    )
    if (
        missing_worker_imports
        or "screph-ml-workers" not in component.required_root_requirements
    ):
        raise RuntimeError(
            "Packaged ml.runtime does not require the Learning worker wheel: "
            f"missing imports={missing_worker_imports!r}"
        )

    artifact_root = root / "artifacts"
    artifact_root.mkdir()
    artifacts = ArtifactStore(artifact_root.resolve(strict=True))
    store = ClassificationDraftStore.create(
        root / "classification-draft.sqlite3",
        draft_id="dataset:packaged-learning-contract",
        name="Packaged Learning contract",
    )
    panel: ImageTrainingPanel | None = None
    try:
        classes = (
            ImageClassDefinition("class:blue", "Blue", "#336699"),
            ImageClassDefinition("class:red", "Red", "#993366"),
        )
        store.add_classes(classes, expected_revision=store.revision)
        samples: list[ImageSampleImport] = []
        for index in range(4):
            source = root / f"sample-{index}.png"
            image = QImage(12, 8, QImage.Format.Format_RGB32)
            image.fill(QColor("#336699" if index < 2 else "#993366"))
            image.setPixelColor(0, 0, QColor.fromRgb(index, index * 2, index * 3))
            if not image.save(str(source), "PNG"):
                raise RuntimeError(
                    "Packaged Qt image writer could not create PNG input"
                )
            record = artifacts.write_file(
                f"datasets/packaged-learning/media/{index}.png",
                source,
                media_type="image/png",
                file_ext="png",
                producer="screph.packaged_learning_contract",
            )
            samples.append(
                ImageSampleImport(
                    sample_id=f"sample:{index}",
                    artifact=record,
                    width=12,
                    height=8,
                    original_name=source.name,
                    source_kind=MediaSourceKind.FILE,
                    source_ref=f"file:packaged-smoke:{index}",
                    initial_class_id=("class:blue" if index < 2 else "class:red"),
                )
            )
        store.add_samples(samples, expected_revision=store.revision)

        panel = ImageTrainingPanel()
        panel.bind(store, artifacts)
        cpu_index = panel.device_combo.findData("cpu")
        if cpu_index < 0:
            raise RuntimeError("Packaged Learning GUI does not offer the CPU device")
        panel.device_combo.setCurrentIndex(cpu_index)
        panel.set_runtime_dependency_status(
            "valid",
            "Packaged ml.runtime contract is available",
            repair_available=True,
        )
        if not panel.set_environment_probe_result(
            _environment_result(panel, weights_status="missing")
        ):
            raise RuntimeError("Packaged Learning GUI rejected its environment probe")
        if panel.readiness().can_start:
            raise RuntimeError("Training became available without selected weights")

        install_requests: list[tuple[str, str]] = []
        panel.pretrained_weights_install_requested.connect(
            lambda task_ref, architecture: install_requests.append(
                (task_ref, architecture)
            )
        )
        panel.environment_repair_button.click()
        expected_install_request = (
            panel.training_task_ref,
            panel.training_architecture,
        )
        if install_requests != [expected_install_request]:
            raise RuntimeError(
                "Packaged Learning GUI did not route weight installation"
            )

        if not panel.set_environment_probe_result(
            _environment_result(panel, weights_status="valid")
        ):
            raise RuntimeError("Packaged Learning GUI rejected verified weights")
        training_requests: list[TrainingLaunchRequest] = []
        panel.training_requested.connect(training_requests.append)
        panel.start_button.click()
        if len(training_requests) != 1:
            raise RuntimeError(
                "Packaged Learning GUI did not emit one training request"
            )
        request = training_requests[0]
        if (
            request.task_ref != CLASSIFICATION_TASK_REF
            or request.architecture != "mobilenet_v3_small"
            or request.device != "cpu"
            or request.pretrained is not True
            or request.expected_revision != store.revision
        ):
            raise RuntimeError("Packaged Learning GUI emitted an invalid CPU request")

        frozen = freeze_classification_version(
            ClassificationVersionRequest(
                database_path=request.database_path,
                artifact_root=request.artifact_root,
                dataset_token="packaged-learning-contract",
                expected_revision=request.expected_revision,
                validation_fraction=request.validation_fraction,
                test_fraction=request.test_fraction,
                seed=request.seed,
            )
        )
        if frozen.sample_count != 4 or frozen.class_names != ("Blue", "Red"):
            raise RuntimeError("Packaged Learning dataset freeze is incomplete")

        imported_ml_sdk_roots = tuple(
            root_name
            for root_name in _ML_SDK_ROOTS
            if (
                root_name in sys.modules
                or any(name.startswith(f"{root_name}.") for name in sys.modules)
            )
            and (
                not ignore_preexisting_ml_sdks
                or root_name not in preexisting_ml_sdk_roots
            )
        )
        if imported_ml_sdk_roots:
            raise RuntimeError(
                "Learning GUI imported worker-only ML SDK modules: "
                f"{imported_ml_sdk_roots!r}"
            )

        return {
            "task_ref": request.task_ref,
            "architecture": request.architecture,
            "device": request.device,
            "pretrained": request.pretrained,
            "sample_count": frozen.sample_count,
            "class_count": len(frozen.class_ids),
            "weight_install_action": True,
            "dataset_version_ref": frozen.version_ref,
            "worker_imports": list(_REQUIRED_WORKER_IMPORTS),
            "gui_ml_sdk_imports": [],
        }
    finally:
        if panel is not None:
            panel.close()
            panel.deleteLater()
        store.close()
        application.processEvents()


__all__ = ["run_learning_gui_cpu_contract"]
