"""Session-scoped local Depth Anything V2 inference."""

from __future__ import annotations

import gc
import hashlib
import json
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from packaging.version import InvalidVersion, Version

from vision.model_artifacts import compute_file_sha256, get_operator_managed_model_path_policy

from .core import MAX_PIXELS, DepthMap, _shape

_PROFILES = {
    "relative_small": ("relative", None, "relative_inverse_depth", "relative"),
    "metric_indoor_small": ("metric", 20, "metric_depth", "m"),
    "metric_outdoor_small": ("metric", 80, "metric_depth", "m"),
}
_MODEL_FILES = ("config.json", "preprocessor_config.json", "model.safetensors")
_MAX_MODEL_BYTES = 500 * 1024 * 1024
_PROCESSOR_SIZE = 518
_PROCESSOR_MULTIPLE = 14
_MAX_PROCESSED_SIDE = 1024
_MAX_PROCESSED_PIXELS = 1024 * 1024
_INFERENCE_LOCK = threading.BoundedSemaphore(1)


def _checkpoint(callback: Callable[[], Any] | None) -> None:
    if callback is not None and callback() is False:
        raise InterruptedError("Depth inference cancelled")


def _bounded_json(path: Path) -> dict[str, Any]:
    if path.stat().st_size > 1024 * 1024:
        raise ValueError(f"Depth model metadata exceeds bounds: {path.name}")
    with path.open("r", encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError(f"Invalid depth model metadata: {path.name}")
    return value


def _contains_auto_map(value: Any) -> bool:
    if isinstance(value, dict):
        return "auto_map" in value or any(_contains_auto_map(item) for item in value.values())
    if isinstance(value, list):
        return any(_contains_auto_map(item) for item in value)
    return False


def _validate_preprocessor(config: dict[str, Any], image_shape: tuple[int, int]) -> None:
    """Bound DPT's aspect-preserving resize before it allocates an image tensor.

    The three supported official small profiles use a 518-square target and
    round both dimensions to multiples of 14. This mirrors DPT's size rule.
    """
    allowed_keys = {
        "_valid_processor_keys", "do_normalize", "do_pad", "do_rescale",
        "do_resize", "ensure_multiple_of", "image_mean", "image_processor_type",
        "image_std", "keep_aspect_ratio", "resample", "rescale_factor",
        "size", "size_divisor",
    }
    if set(config) - allowed_keys:
        raise ValueError("Unsupported depth preprocessor options")
    expected = {
        "image_processor_type": "DPTImageProcessor",
        "do_resize": True,
        "keep_aspect_ratio": True,
        "ensure_multiple_of": _PROCESSOR_MULTIPLE,
        "size": {"height": _PROCESSOR_SIZE, "width": _PROCESSOR_SIZE},
        "do_pad": False,
    }
    for key, value in expected.items():
        if config.get(key) != value or (isinstance(value, bool) and type(config.get(key)) is not bool):
            raise ValueError(f"Unsupported depth preprocessor {key}; expected the official small profile")
    if config.get("size_divisor") not in (None, 1):
        raise ValueError("Unsupported depth preprocessor padding")
    height, width = image_shape
    scale_height = _PROCESSOR_SIZE / height
    scale_width = _PROCESSOR_SIZE / width
    if abs(1 - scale_width) < abs(1 - scale_height):
        scale = scale_width
    else:
        scale = scale_height
    resized_height = round(scale * height / _PROCESSOR_MULTIPLE) * _PROCESSOR_MULTIPLE
    resized_width = round(scale * width / _PROCESSOR_MULTIPLE) * _PROCESSOR_MULTIPLE
    if (
        resized_height < _PROCESSOR_MULTIPLE
        or resized_width < _PROCESSOR_MULTIPLE
        or resized_height > _MAX_PROCESSED_SIDE
        or resized_width > _MAX_PROCESSED_SIDE
        or resized_height * resized_width > _MAX_PROCESSED_PIXELS
    ):
        raise ValueError("Depth input aspect ratio exceeds bounded model preprocessing")


def _inspect_model(root: Path, profile: str, image_shape: tuple[int, int]) -> dict[str, str]:
    if not root.is_dir():
        raise ValueError("Depth model_path must name an existing local directory")
    if get_operator_managed_model_path_policy() != "warning-only":
        raise RuntimeError("Unsupported operator-managed model trust policy")
    files: dict[str, Path] = {}
    for name in _MODEL_FILES:
        path = root / name
        if not path.is_file() or path.resolve().parent != root:
            raise ValueError(f"Depth model requires local {name} inside model_path")
        if path.stat().st_size <= 0:
            raise ValueError(f"Empty depth model file: {name}")
        files[name] = path
    if files["model.safetensors"].stat().st_size > _MAX_MODEL_BYTES:
        raise ValueError("Depth model weights exceed bounds")
    if any(root.glob("*.bin")) or any(root.glob("*.pkl")) or any(root.glob("*.pt")) or any(root.glob("*.safetensors.index.json")):
        raise ValueError("Depth model directory contains unsupported serialized weights")
    config = _bounded_json(files["config.json"])
    processor = _bounded_json(files["preprocessor_config.json"])
    if _contains_auto_map(config) or _contains_auto_map(processor):
        raise ValueError("Depth model custom or remote code is forbidden")
    if config.get("model_type") != "depth_anything":
        raise ValueError("Depth model must be a Depth Anything configuration")
    # A top-level local_files_only flag does not constrain a separately selected
    # backbone inside load_backbone. These profiles use only the embedded config.
    for key in ("use_pretrained_backbone", "use_timm_backbone"):
        if config.get(key, False) is not False:
            raise ValueError(f"Depth model external backbone option {key} is forbidden")
    for key in ("backbone", "backbone_kwargs"):
        if config.get(key) not in (None, {}):
            raise ValueError(f"Depth model external backbone option {key} is forbidden")
    if config.get("patch_size", 14) != 14 or config.get("reassemble_factors", [4, 2, 1, 0.5]) != [4, 2, 1, 0.5]:
        raise ValueError("Depth model patch and reassembly geometry differs from the small profile")
    backbone = config.get("backbone_config")
    if not isinstance(backbone, dict) or backbone.get("model_type") != "dinov2" or backbone.get("hidden_size") != 384:
        raise ValueError("Depth model must use the expected small DINOv2 backbone")
    if any(backbone.get(key) not in (None, "") for key in ("pretrained_model_name_or_path", "_name_or_path", "backbone", "backbone_kwargs", "repo_id")):
        raise ValueError("Depth model nested external backbone reference is forbidden")
    if any(backbone.get(key, False) is not False for key in ("use_pretrained_backbone", "use_timm_backbone")):
        raise ValueError("Depth model nested external backbone option is forbidden")
    for key, expected in (("num_hidden_layers", 12), ("num_attention_heads", 6), ("patch_size", 14), ("image_size", 518), ("num_channels", 3), ("mlp_ratio", 4)):
        if backbone.get(key, expected) != expected:
            raise ValueError(f"Depth small backbone {key} differs from the profile")
    if backbone.get("out_indices", [3, 6, 9, 12]) != [3, 6, 9, 12]:
        raise ValueError("Depth small backbone feature stages differ from the profile")
    if backbone.get("out_features") != ["stage3", "stage6", "stage9", "stage12"]:
        raise ValueError("Depth small backbone output features differ from the profile")
    if backbone.get("reshape_hidden_states") is not False:
        raise ValueError("Depth small backbone reshape setting differs from the profile")
    if config.get("torch_dtype", "float32") != "float32" or backbone.get("torch_dtype", "float32") != "float32":
        raise ValueError("Depth small model dtype differs from the profile")
    for key, expected in (("neck_hidden_sizes", [48, 96, 192, 384]), ("reassemble_hidden_size", 384), ("fusion_hidden_size", 64), ("head_hidden_size", 32)):
        if config.get(key, expected) != expected:
            raise ValueError(f"Depth small {key} differs from the profile")
    expected_type, expected_max, _, _ = _PROFILES[profile]
    if config.get("depth_estimation_type", "relative") != expected_type:
        raise ValueError("Depth model profile and output semantics disagree")
    if expected_max is not None and config.get("max_depth") != expected_max:
        raise ValueError("Depth metric model max_depth differs from the profile")
    _validate_preprocessor(processor, image_shape)
    return {name: compute_file_sha256(path) for name, path in files.items()}


def estimate_depth(
    image_bgr: np.ndarray,
    *,
    model_path: str | Path,
    profile: str = "relative_small",
    device: str = "cpu",
    checkpoint: Callable[[], Any] | None = None,
) -> DepthMap:
    """Run one local model and dispose it after inference; no download or cache."""
    if profile not in _PROFILES:
        raise ValueError("Unsupported depth model profile")
    if device not in ("cpu", "cuda"):
        raise ValueError("Depth device must be explicitly 'cpu' or 'cuda'")
    if model_path is None or not str(model_path).strip():
        raise ValueError("Depth model_path must name an explicit local directory")
    image = np.asarray(image_bgr)
    if image.ndim != 3 or image.shape[2] != 3 or image.dtype != np.uint8:
        raise ValueError("Depth input must be an HxWx3 uint8 BGR image")
    _shape(*image.shape[:2])
    root = Path(model_path).expanduser().resolve(strict=True)
    _checkpoint(checkpoint)
    if not _INFERENCE_LOCK.acquire(blocking=False):
        raise RuntimeError("Depth inference is already running")
    model = None
    batch = None
    output = None
    prediction = None
    processor = None
    rgb = None
    pixel_values = None
    try:
        _checkpoint(checkpoint)
        image = np.ascontiguousarray(image)
        source_sha256 = hashlib.sha256(image.tobytes()).hexdigest()
        model_digests = _inspect_model(root, profile, image.shape[:2])
        _checkpoint(checkpoint)
        try:
            import torch
            import transformers
            from transformers import AutoImageProcessor, AutoModelForDepthEstimation
        except ImportError as exc:
            raise ValueError("Selected ML runtime requires PyTorch and Transformers>=4.45,<6. Select a compatible environment or repair ML in Components and environments.") from exc

        try:
            runtime_version = Version(transformers.__version__)
        except (AttributeError, InvalidVersion) as exc:
            raise RuntimeError("Cannot verify Transformers version for depth inference") from exc
        if not Version("4.45.0") <= runtime_version < Version("6"):
            raise ValueError(f"Selected ML runtime has Transformers {runtime_version}; Depth Anything V2 requires >=4.45,<6. Select a compatible environment or repair ML in Components and environments.")

        if device == "cuda" and not torch.cuda.is_available():
            raise RuntimeError("CUDA depth device is unavailable")
        processor = AutoImageProcessor.from_pretrained(str(root), local_files_only=True, trust_remote_code=False, use_fast=False)
        _checkpoint(checkpoint)
        model = AutoModelForDepthEstimation.from_pretrained(
            str(root), local_files_only=True, trust_remote_code=False, use_safetensors=True
        )
        _checkpoint(checkpoint)
        model = model.to(device)
        model.eval()
        _checkpoint(checkpoint)
        rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
        batch = processor(images=rgb, return_tensors="pt")
        pixel_values = batch.get("pixel_values")
        if pixel_values is None or pixel_values.ndim != 4 or pixel_values.shape[0] != 1 or pixel_values.numel() > 3 * MAX_PIXELS:
            raise ValueError("Depth processor produced an oversized or invalid tensor")
        _checkpoint(checkpoint)
        batch = {key: value.to(device) for key, value in batch.items()}
        with torch.inference_mode():
            output = model(**batch)
            _checkpoint(checkpoint)
            prediction = output.predicted_depth
            if prediction.ndim != 3 or prediction.shape[0] != 1 or prediction.numel() > MAX_PIXELS:
                raise ValueError("Depth model produced an oversized or invalid result")
            prediction = torch.nn.functional.interpolate(
                prediction.unsqueeze(1), size=image.shape[:2], mode="bicubic", align_corners=False
            ).squeeze(1).squeeze(0)
            _checkpoint(checkpoint)
            values = prediction.float().cpu().numpy().astype(np.float32, copy=True)
        _checkpoint(checkpoint)
        if any(compute_file_sha256(root / name) != digest for name, digest in model_digests.items()):
            raise ValueError("Depth model files changed during inference")
        semantics = _PROFILES[profile][2]
        valid = np.isfinite(values) & (values >= 0 if semantics == "relative_inverse_depth" else values > 0)
        provenance = {
            "source": "depth_anything_v2",
            "source_image_sha256": source_sha256,
            "profile": profile,
            "device": device,
            "model_files_sha256": model_digests,
            "model_path": str(root),
            "trust_policy": "explicit_operator_managed_warning_only",
            "asset_verified_against_manifest": False,
            "torch_version": str(torch.__version__),
            "transformers_version": str(transformers.__version__),
        }
        return DepthMap(values, valid, semantics, _PROFILES[profile][3], provenance)
    finally:
        try:
            del prediction, output, batch, model, processor, rgb, pixel_values
            gc.collect()
            if device == "cuda" and "torch" in locals() and torch.cuda.is_available():
                torch.cuda.empty_cache()
        finally:
            _INFERENCE_LOCK.release()
