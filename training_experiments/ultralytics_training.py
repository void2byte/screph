"""Shared offline and safe-construction helpers for qualified Ultralytics workers."""

from __future__ import annotations

from contextlib import redirect_stdout
import os
from pathlib import Path
import random
import shutil
import sys

from training_experiments.training_model_assets import require_ultralytics_version


class UltralyticsTrainingError(RuntimeError):
    pass


def import_ultralytics(output_dir: Path):
    config_root = output_dir / ".ultralytics"
    config_root.mkdir(parents=True, exist_ok=True)
    from matplotlib import get_data_path

    bundled_font = Path(get_data_path()) / "fonts" / "ttf" / "DejaVuSans.ttf"
    if not bundled_font.is_file():
        raise UltralyticsTrainingError("Bundled offline training font is missing")
    for target_name in ("Arial.ttf", "Arial.Unicode.ttf"):
        target = config_root / target_name
        if not target.is_file():
            shutil.copyfile(bundled_font, target)
    os.environ["YOLO_CONFIG_DIR"] = str(config_root)
    os.environ["ULTRALYTICS_CONFIG_DIR"] = str(config_root)
    os.environ["YOLO_AUTOINSTALL"] = "false"
    os.environ["YOLO_OFFLINE"] = "true"
    os.environ["WANDB_DISABLED"] = "true"

    with redirect_stdout(sys.stderr):
        import ultralytics
        from ultralytics import RTDETR, YOLO, settings
        from ultralytics.utils import LOGGER

    require_ultralytics_version(ultralytics)
    for handler in LOGGER.handlers:
        if hasattr(handler, "setStream"):
            handler.setStream(sys.stderr)
    disabled = {
        key: False
        for key in (
            "sync",
            "clearml",
            "comet",
            "dvc",
            "hub",
            "mlflow",
            "neptune",
            "raytune",
            "tensorboard",
            "vscode_msg",
            "openvino_msg",
        )
        if key in settings
    }
    settings.update(
        {
            **disabled,
            "datasets_dir": str(output_dir / "datasets"),
            "weights_dir": str(output_dir / "weights"),
            "runs_dir": str(output_dir / "runs"),
        }
    )
    return ultralytics, YOLO, RTDETR


def load_provider_model(
    YOLO,
    RTDETR,
    checkpoint: Path,
    *,
    architecture: str,
    task: str,
):
    with redirect_stdout(sys.stderr):
        if architecture == "rtdetr-l":
            if task != "detect":
                raise UltralyticsTrainingError("RT-DETR supports detection only")
            loaded = RTDETR(str(checkpoint))
        else:
            loaded = YOLO(str(checkpoint), task=task)
    if str(getattr(loaded, "task", "")) != task:
        raise UltralyticsTrainingError(
            f"Verified Ultralytics asset is not a {task} model"
        )
    return loaded


def resolve_device(torch, requested: str) -> str:
    if requested == "auto":
        return "0" if torch.cuda.is_available() else "cpu"
    if requested == "cuda":
        if not torch.cuda.is_available():
            raise UltralyticsTrainingError("CUDA was selected but is unavailable")
        return "0"
    if requested != "cpu":
        raise UltralyticsTrainingError(f"Unsupported device: {requested}")
    return "cpu"


def seed_runtime(torch, seed: int) -> None:
    random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)
    torch.backends.cudnn.benchmark = False
    torch.backends.cudnn.deterministic = True


def plain_model_yaml(value):
    if value is None or type(value) in {bool, int, float, str}:
        return value
    if isinstance(value, (list, tuple)):
        return [plain_model_yaml(item) for item in value]
    if isinstance(value, dict) and all(type(key) is str for key in value):
        return {key: plain_model_yaml(item) for key, item in value.items()}
    raise UltralyticsTrainingError("Ultralytics model contains unsafe metadata")


__all__ = [
    "UltralyticsTrainingError",
    "import_ultralytics",
    "load_provider_model",
    "plain_model_yaml",
    "resolve_device",
    "seed_runtime",
]
