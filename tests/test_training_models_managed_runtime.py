from __future__ import annotations

from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import subprocess

from PIL import Image, ImageDraw
import pytest

from learning_data import (
    BinaryInstanceMask,
    ImageClassDefinition,
    ImageSampleImport,
    MediaSourceKind,
    NewSegmentationInstance,
    SegmentationDraftStore,
    SegmentationVersionRequest,
    freeze_segmentation_version,
)
from project_core import ArtifactStore, canonical_json_bytes
from training_experiments import VisionExperimentRequest, publish_vision_experiment
from training_experiments.model_catalog import ULTRALYTICS_BACKEND_REF
from training_experiments.training_model_assets import (
    ULTRALYTICS_VERSION,
    training_model_asset,
)
from training_experiments.classification_worker import (
    BASE_CHECKPOINT_FORMAT as CLASSIFICATION_BASE_CHECKPOINT_FORMAT,
    BASE_PREPARATION_SPEC_FORMAT as CLASSIFICATION_BASE_PREPARATION_SPEC_FORMAT,
)
from training_experiments.detection_worker import (
    BASE_CHECKPOINT_FORMAT as DETECTION_BASE_CHECKPOINT_FORMAT,
    BASE_PREPARATION_SPEC_FORMAT as DETECTION_BASE_PREPARATION_SPEC_FORMAT,
)
from training_experiments.ultralytics_detection_worker import (
    BASE_CHECKPOINT_FORMAT as ULTRALYTICS_BASE_CHECKPOINT_FORMAT,
    BASE_PREPARATION_SPEC_FORMAT as ULTRALYTICS_BASE_PREPARATION_SPEC_FORMAT,
)
from training_experiments.ultralytics_segmentation_worker import (
    BASE_CHECKPOINT_FORMAT as ULTRALYTICS_SEGMENTATION_BASE_CHECKPOINT_FORMAT,
    BASE_PREPARATION_SPEC_FORMAT,
    CANDIDATE_CHECKPOINT_FORMAT,
    WORKER_SPEC_FORMAT,
)

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _required_managed_python() -> Path:
    if os.environ.get("SCREPH_RUN_REAL_ML_TESTS") != "1":
        pytest.skip("real managed-runtime ML smoke is opt-in")
    python_exe = Path(
        os.environ.get("SCREPH_ML_PYTHON")
        or _REPO_ROOT / "ScrephData/deps/venvs/ml-py312/Scripts/python.exe"
    ).resolve(strict=False)
    if not python_exe.is_file():
        pytest.fail(f"managed ML Python is missing: {python_exe}")
    return python_exe


def _required_asset(environment_name: str) -> Path:
    weight_path = Path(os.environ.get(environment_name) or "").resolve(strict=False)
    if not weight_path.is_file():
        pytest.fail(f"{environment_name} must point to its verified release asset")
    return weight_path


def _run_worker(
    python_exe: Path,
    *,
    module: str,
    spec: dict[str, object],
    spec_path: Path,
    torch_home: Path,
    timeout_seconds: int,
) -> subprocess.CompletedProcess[str]:
    spec_path.write_bytes(canonical_json_bytes(spec))
    environment = dict(os.environ)
    environment["TORCH_HOME"] = str(torch_home)
    environment["YOLO_CONFIG_DIR"] = str(torch_home.parent / "ultralytics-config")
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(_REPO_ROOT), environment.get("PYTHONPATH", "")) if part
    )
    result = subprocess.run(
        [str(python_exe), "-m", module, "--spec", str(spec_path)],
        cwd=_REPO_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=timeout_seconds,
        check=False,
    )
    if result.returncode:
        pytest.fail(
            "managed worker failed\n"
            f"stdout tail:\n{result.stdout[-4000:]}\n"
            f"stderr tail:\n{result.stderr[-8000:]}"
        )
    return result


def _image_bytes(index: int) -> bytes:
    image = Image.new("RGB", (64, 64), color=(24, 28, 34))
    draw = ImageDraw.Draw(image)
    x = 14 + index
    draw.rectangle((x, 17, x + 27, 44), fill=(235, 239, 244))
    stream = BytesIO()
    image.save(stream, format="PNG")
    return stream.getvalue()


def _frozen_dataset(tmp_path: Path):
    artifacts = ArtifactStore(tmp_path / "artifacts")
    database = tmp_path / "segmentation-smoke.sqlite3"
    with SegmentationDraftStore.create(
        database,
        draft_id="dataset:ultralytics-segmentation-smoke",
        name="Ultralytics segmentation smoke",
    ) as store:
        store.add_classes(
            (ImageClassDefinition("class:object", "Object", "#ef4444"),),
            expected_revision=store.revision,
        )
        samples = []
        for index in range(4):
            artifact = artifacts.write_bytes(
                f"datasets/ultralytics-segmentation-smoke/media/{index}.png",
                _image_bytes(index),
                media_type="image/png",
                file_ext="png",
                producer="test.ultralytics_segmentation_smoke",
            )
            samples.append(
                ImageSampleImport(
                    sample_id=f"sample:{index}",
                    artifact=artifact,
                    width=64,
                    height=64,
                    original_name=f"sample-{index}.png",
                    source_kind=MediaSourceKind.FILE,
                    source_ref=f"file:ultralytics-smoke-{index}",
                )
            )
        store.add_samples(samples, expected_revision=store.revision)
        for index in range(4):
            x = 14 + index
            mask = BinaryInstanceMask.from_foreground_indices(
                width=64,
                height=64,
                indices=(
                    y * 64 + column
                    for y in range(17, 45)
                    for column in range(x, x + 28)
                ),
            )
            store.add_instance(
                NewSegmentationInstance(
                    instance_id=f"instance:{index}",
                    sample_id=f"sample:{index}",
                    class_id="class:object",
                    mask=mask,
                ),
                expected_revision=store.revision,
            )
        revision = store.revision

    frozen = freeze_segmentation_version(
        SegmentationVersionRequest(
            database_path=str(database),
            artifact_root=str(artifacts.root_dir),
            dataset_token="ultralytics-segmentation-smoke",
            expected_revision=revision,
            validation_fraction=0.4,
            test_fraction=0.1,
            seed=17,
        )
    )
    return artifacts, frozen


@pytest.mark.parametrize(
    (
        "task_ref",
        "architecture",
        "asset_environment",
        "module",
        "spec_format",
        "checkpoint_format",
        "image_size",
    ),
    (
        (
            "classification.single_label.v1",
            "swin_v2_t",
            "SCREPH_REAL_SWIN_V2_T_WEIGHT",
            "training_experiments.classification_worker",
            CLASSIFICATION_BASE_PREPARATION_SPEC_FORMAT,
            CLASSIFICATION_BASE_CHECKPOINT_FORMAT,
            64,
        ),
        (
            "detection.axis_aligned_boxes.v1",
            "ssdlite320_mobilenet_v3_large",
            "SCREPH_REAL_SSDLITE320_WEIGHT",
            "training_experiments.detection_worker",
            DETECTION_BASE_PREPARATION_SPEC_FORMAT,
            DETECTION_BASE_CHECKPOINT_FORMAT,
            320,
        ),
        (
            "detection.axis_aligned_boxes.v1",
            "retinanet_resnet50_fpn_v2",
            "SCREPH_REAL_RETINANET_V2_WEIGHT",
            "training_experiments.detection_worker",
            DETECTION_BASE_PREPARATION_SPEC_FORMAT,
            DETECTION_BASE_CHECKPOINT_FORMAT,
            64,
        ),
        (
            "detection.axis_aligned_boxes.v1",
            "fcos_resnet50_fpn",
            "SCREPH_REAL_FCOS_WEIGHT",
            "training_experiments.detection_worker",
            DETECTION_BASE_PREPARATION_SPEC_FORMAT,
            DETECTION_BASE_CHECKPOINT_FORMAT,
            64,
        ),
        (
            "detection.axis_aligned_boxes.v1",
            "rtdetr-l",
            "SCREPH_REAL_RTDETR_L_WEIGHT",
            "training_experiments.ultralytics_detection_worker",
            ULTRALYTICS_BASE_PREPARATION_SPEC_FORMAT,
            ULTRALYTICS_BASE_CHECKPOINT_FORMAT,
            128,
        ),
        (
            "segmentation.instance_masks.v1",
            "yolo11s-seg",
            "SCREPH_REAL_YOLO11S_SEG_WEIGHT",
            "training_experiments.ultralytics_segmentation_worker",
            BASE_PREPARATION_SPEC_FORMAT,
            ULTRALYTICS_SEGMENTATION_BASE_CHECKPOINT_FORMAT,
            64,
        ),
    ),
)
def test_new_models_prepare_verified_bases_in_the_managed_runtime(
    tmp_path: Path,
    task_ref: str,
    architecture: str,
    asset_environment: str,
    module: str,
    spec_format: str,
    checkpoint_format: str,
    image_size: int,
) -> None:
    python_exe = _required_managed_python()
    source_weight = _required_asset(asset_environment)
    torch = pytest.importorskip("torch")
    asset = training_model_asset(task_ref, architecture)
    assert source_weight.stat().st_size == asset.size_bytes

    torch_home = tmp_path / "torch"
    checkpoint_dir = torch_home / "hub" / "checkpoints"
    checkpoint_dir.mkdir(parents=True)
    cached_weight = checkpoint_dir / asset.filename
    shutil.copyfile(source_weight, cached_weight)
    output_dir = tmp_path / "base"
    output_dir.mkdir()
    result = _run_worker(
        python_exe,
        module=module,
        spec={
            "format": spec_format,
            "output_dir": str(output_dir),
            "architecture": architecture,
            "pretrained": True,
            "class_count": 2,
            "image_size": image_size,
            "seed": 23,
            "requested_device": "cpu",
        },
        spec_path=tmp_path / "base-spec.json",
        torch_home=torch_home,
        timeout_seconds=180,
    )
    events = tuple(
        json.loads(line)
        for line in result.stdout.splitlines()
        if line.strip().startswith("{")
    )
    assert events[-1]["kind"] == "base_preparation"
    base_checkpoint = output_dir / "base-model.pt"
    assert base_checkpoint.is_file()
    if not module.startswith("training_experiments.ultralytics_"):
        payload = torch.load(base_checkpoint, map_location="cpu", weights_only=True)
        assert payload["format"] == checkpoint_format
        assert payload["architecture"] == architecture
        assert payload["class_count"] == 2
    else:
        assert events[-1]["base_checkpoint_format"] == checkpoint_format
        assert base_checkpoint.stat().st_size == asset.size_bytes

    base_checkpoint.unlink()
    cached_weight.unlink()


def test_yolo11n_segmentation_trains_in_the_managed_runtime(tmp_path: Path) -> None:
    python_exe = _required_managed_python()
    source_weight = _required_asset("SCREPH_REAL_YOLO11N_SEG_WEIGHT")
    torch = pytest.importorskip("torch")
    asset = training_model_asset("segmentation.instance_masks.v1", "yolo11n-seg")
    assert source_weight.stat().st_size == asset.size_bytes

    torch_home = tmp_path / "torch"
    checkpoint_dir = torch_home / "hub" / "checkpoints"
    checkpoint_dir.mkdir(parents=True)
    shutil.copyfile(source_weight, checkpoint_dir / asset.filename)
    artifacts, frozen = _frozen_dataset(tmp_path)

    base_dir = tmp_path / "base"
    base_dir.mkdir()
    _run_worker(
        python_exe,
        module="training_experiments.ultralytics_segmentation_worker",
        spec={
            "format": BASE_PREPARATION_SPEC_FORMAT,
            "output_dir": str(base_dir),
            "architecture": "yolo11n-seg",
            "pretrained": True,
            "class_count": 1,
            "image_size": 64,
            "seed": 17,
            "requested_device": "cpu",
        },
        spec_path=tmp_path / "base-spec.json",
        torch_home=torch_home,
        timeout_seconds=120,
    )
    base_checkpoint = base_dir / "base-model.pt"
    assert base_checkpoint.is_file()

    experiment = publish_vision_experiment(
        VisionExperimentRequest(
            task_ref="segmentation.instance_masks.v1",
            artifact_root=str(artifacts.root_dir),
            run_token="ultralytics-segmentation-smoke",
            run_id="run:ultralytics-segmentation-smoke",
            dataset_version_ref=frozen.version_ref,
            dataset_version_digest=frozen.version_digest,
            training_view_ref=frozen.training_view_ref,
            training_view_digest=frozen.training_view_digest,
            split_ref=frozen.split_ref,
            split_digest=frozen.split_digest,
            architecture="yolo11n-seg",
            pretrained=True,
            base_checkpoint_path=str(base_checkpoint),
            torch_version="2.6.0+cpu",
            backend_ref=ULTRALYTICS_BACKEND_REF,
            backend_version=ULTRALYTICS_VERSION,
            python_version="3.12",
            resolved_device="cpu",
            upstream_weights_digest=asset.digest,
            upstream_weights_filename=asset.filename,
            epochs=1,
            batch_size=2,
            learning_rate=0.001,
            image_size=64,
            seed=17,
            augmentation=False,
        )
    )
    output_dir = tmp_path / "training-output"
    output_dir.mkdir()
    _run_worker(
        python_exe,
        module="training_experiments.ultralytics_segmentation_worker",
        spec={
            "format": WORKER_SPEC_FORMAT,
            "run_id": "run:ultralytics-segmentation-smoke",
            "attempt_id": "attempt:ultralytics-segmentation-smoke",
            "artifact_root": str(artifacts.root_dir),
            "experiment_spec_ref": experiment.experiment_ref,
            "experiment_spec_digest": experiment.experiment_digest,
            "dataset_version_ref": frozen.version_ref,
            "dataset_version_digest": frozen.version_digest,
            "training_view_ref": frozen.training_view_ref,
            "training_view_digest": frozen.training_view_digest,
            "base_model_ref": experiment.base_model_ref,
            "base_model_digest": experiment.base_model_digest,
            "output_dir": str(output_dir),
            "architecture": "yolo11n-seg",
            "epochs": 1,
            "batch_size": 2,
            "learning_rate": 0.001,
            "image_size": 64,
            "seed": 17,
            "device": "cpu",
            "augmentation": False,
            "max_output_bytes": experiment.max_output_bytes,
            "class_ids": list(frozen.class_ids),
            "class_names": list(frozen.class_names),
            "resume_checkpoint_ref": None,
            "resume_checkpoint_digest": None,
        },
        spec_path=tmp_path / "training-spec.json",
        torch_home=torch_home,
        timeout_seconds=600,
    )

    checkpoint = torch.load(
        output_dir / "best-model.pt",
        map_location="cpu",
        weights_only=True,
    )
    metrics = json.loads((output_dir / "metrics.json").read_text(encoding="utf-8"))
    assert checkpoint["format"] == CANDIDATE_CHECKPOINT_FORMAT
    assert checkpoint["architecture"] == "yolo11n-seg"
    assert checkpoint["backend_ref"] == ULTRALYTICS_BACKEND_REF
    assert metrics["task_ref"] == "segmentation.instance_masks.v1"
    assert metrics["backend_version"] == ULTRALYTICS_VERSION
    assert 0.0 <= float(metrics["mask_map50"]) <= 1.0
    training_sample_count = frozen.train_sample_count + frozen.validation_sample_count
    assert metrics["training_mask_materialization"] == {
        "format": "screph.ultralytics-segmentation-materialization.v1",
        "source_instance_count": training_sample_count,
        "polygon_instance_count": training_sample_count,
    }
