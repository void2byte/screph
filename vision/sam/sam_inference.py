"""
Unified SAM inference layer.

Provides a common interface for MobileSAM, FastSAM and EfficientSAM backends.
Each backend lazily loads the model on first use and caches it for subsequent calls.
"""
from __future__ import annotations

import logging
import shutil
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np

from utils.app_paths import get_runtime_file
from vision.model_artifacts import (
    assert_operator_managed_model_path,
    download_huggingface_artifact,
    get_manual_artifact,
)

logger = logging.getLogger(__name__)


def _get_settings_manager():
    try:
        from settings_modules.settings_manager import SettingsManager

        return SettingsManager.instance()
    except Exception:
        return None


def _get_default_models_dir() -> Path:
    return get_runtime_file("ml_models", "sam")


def _get_models_dir() -> Path:
    sm = _get_settings_manager()
    if sm:
        try:
            raw = sm.get_setting("sam.models_dir", None, expected_type=str)
            if raw:
                return Path(raw)
        except Exception:
            pass
    return _get_default_models_dir()


def _ensure_models_dir() -> Path:
    model_dir = _get_models_dir()
    model_dir.mkdir(parents=True, exist_ok=True)
    return model_dir


def _get_checkpoint_override(setting_key: str) -> Optional[Path]:
    sm = _get_settings_manager()
    if not sm:
        return None
    try:
        raw = sm.get_setting(setting_key, None, expected_type=str)
        if raw:
            return Path(raw)
    except Exception:
        return None
    return None


def get_checkpoint_path(backend_name: str) -> Optional[Path]:
    model_dir = _ensure_models_dir()
    backend_key = str(backend_name or "").strip()
    if backend_key == "mobile_sam":
        override = _get_checkpoint_override("sam.mobile.checkpoint")
        return override or (model_dir / "mobile_sam.pt")
    if backend_key == "fast_sam":
        override = _get_checkpoint_override("sam.fast.checkpoint")
        return override or (model_dir / "FastSAM-s.pt")
    if backend_key == "efficient_sam":
        override = _get_checkpoint_override("sam.efficient.checkpoint")
        return override or (model_dir / "efficient_sam_vits.pt")
    return None


_MANAGED_SAM_ARTIFACTS: dict[str, tuple[str, str]] = {
    "mobile_sam": ("dhkim2810/MobileSAM", "mobile_sam.pt"),
    "efficient_sam": ("yunyangx/EfficientSAM", "efficient_sam_vits.pt"),
}

_MANUAL_SAM_ARTIFACTS: dict[str, str] = {
    "fast_sam": "sam.fast_sam_s",
}

_SAM_CHECKPOINT_SETTINGS: dict[str, str] = {
    "mobile_sam": "sam.mobile.checkpoint",
    "fast_sam": "sam.fast.checkpoint",
    "efficient_sam": "sam.efficient.checkpoint",
}


def _resolve_checkpoint_target(backend_name: str) -> Path:
    checkpoint = get_checkpoint_path(backend_name)
    if checkpoint is None:
        raise ValueError(f"Unknown SAM backend: {backend_name}")
    return checkpoint.expanduser().resolve()


def _persist_checkpoint_setting(backend_name: str, checkpoint: Path) -> None:
    setting_key = _SAM_CHECKPOINT_SETTINGS.get(str(backend_name or "").strip())
    if not setting_key:
        return
    sm = _get_settings_manager()
    if not sm:
        return
    try:
        sm.set_setting(setting_key, str(Path(checkpoint).expanduser().resolve()))
    except Exception:
        logger.debug(
            "Failed to persist SAM checkpoint for %s",
            backend_name,
            exc_info=True,
        )


def supports_managed_sam_provisioning(backend_name: str) -> bool:
    return str(backend_name or "").strip() in _MANAGED_SAM_ARTIFACTS


def get_sam_manual_provisioning_details(backend_name: str) -> tuple[str, str]:
    backend_key = str(backend_name or "").strip()
    artifact_id = _MANUAL_SAM_ARTIFACTS.get(backend_key)
    if not artifact_id:
        raise ValueError(f"{backend_name} does not use manual SAM provisioning")

    artifact = get_manual_artifact(artifact_id)
    checkpoint = _resolve_checkpoint_target(backend_key)
    details = [
        f"Automatic provisioning is disabled for {backend_key}.",
        f"Download {artifact.filename} manually from the official FastSAM source.",
        f"Expected checkpoint path: {checkpoint}",
    ]
    if artifact.notes:
        details.append(artifact.notes)
    if artifact.source_url:
        details.append(f"Official source: {artifact.source_url}")
    return "\n\n".join(details), artifact.source_url


def provision_sam_checkpoint(backend_name: str) -> Path:
    backend_key = str(backend_name or "").strip()
    model_dir = _ensure_models_dir().resolve()
    checkpoint = _resolve_checkpoint_target(backend_key)

    if checkpoint.exists():
        trusted_checkpoint = assert_operator_managed_model_path(
            checkpoint,
            allowed_roots=[model_dir],
        )
        _persist_checkpoint_setting(backend_key, trusted_checkpoint)
        return trusted_checkpoint

    managed_artifact = _MANAGED_SAM_ARTIFACTS.get(backend_key)
    if managed_artifact:
        repo_id, filename = managed_artifact
        logger.info(
            "Provisioning SAM checkpoint for %s from %s:%s",
            backend_key,
            repo_id,
            filename,
        )
        downloaded = Path(
            download_huggingface_artifact(
                repo_id=repo_id,
                filename=filename,
                local_dir=str(model_dir),
            )
        ).resolve()
        checkpoint.parent.mkdir(parents=True, exist_ok=True)
        if downloaded != checkpoint:
            shutil.copy2(downloaded, checkpoint)
        trusted_checkpoint = assert_operator_managed_model_path(
            checkpoint,
            allowed_roots=[model_dir],
        )
        _persist_checkpoint_setting(backend_key, trusted_checkpoint)
        return trusted_checkpoint

    if backend_key in _MANUAL_SAM_ARTIFACTS:
        details, _source_url = get_sam_manual_provisioning_details(backend_key)
        raise RuntimeError(details)

    raise ValueError(f"Unknown SAM backend: {backend_name}")


def require_local_sam_checkpoint(backend_name: str) -> Path:
    backend_key = str(backend_name or "").strip()
    model_dir = _ensure_models_dir().resolve()
    checkpoint = _resolve_checkpoint_target(backend_key)

    if checkpoint.exists():
        trusted_checkpoint = assert_operator_managed_model_path(
            checkpoint,
            allowed_roots=[model_dir],
        )
        _persist_checkpoint_setting(backend_key, trusted_checkpoint)
        return trusted_checkpoint

    if backend_key in _MANUAL_SAM_ARTIFACTS:
        details, _source_url = get_sam_manual_provisioning_details(backend_key)
        raise FileNotFoundError(details)

    if backend_key in _MANAGED_SAM_ARTIFACTS:
        raise FileNotFoundError(
            "SAM checkpoint is not provisioned yet. "
            f"Expected path: {checkpoint}. "
            f"Provision it explicitly from the CV Models tab or call "
            f"provision_sam_checkpoint('{backend_key}')."
        )

    raise ValueError(f"Unknown SAM backend: {backend_name}")


# ---------------------------------------------------------------------------
# Abstract base
# ---------------------------------------------------------------------------

class SAMBackend(ABC):
    """Abstract SAM backend."""

    _instance_cache: Dict[str, "SAMBackend"] = {}

    def __init__(self) -> None:
        self._model: Any = None
        self._loaded = False

    @abstractmethod
    def load_model(self) -> None:
        """Load model weights (lazy, idempotent)."""

    @abstractmethod
    def segment_with_point(
        self,
        img: np.ndarray,
        point_xy: Tuple[int, int],
        *,
        multimask: bool = True,
    ) -> Tuple[Optional[np.ndarray], Dict[str, Any]]:
        """Segment object at point.

        Returns:
            (mask_uint8, metrics_dict)
        """

    @abstractmethod
    def segment_auto(
        self,
        img: np.ndarray,
    ) -> Tuple[Optional[np.ndarray], Optional[list], Dict[str, Any]]:
        """Auto-segment entire image.

        Returns:
            (combined_mask_uint8, contours, metrics_dict)
        """

    def _ensure_loaded(self) -> None:
        if not self._loaded:
            self.load_model()
            self._loaded = True


def _mask_to_uint8(mask: np.ndarray) -> np.ndarray:
    """Normalise any mask to uint8 0/255."""
    if mask.dtype == np.bool_:
        return (mask.astype(np.uint8)) * 255
    if mask.dtype == np.float32 or mask.dtype == np.float64:
        return (mask > 0.5).astype(np.uint8) * 255
    if mask.max() <= 1:
        return (mask * 255).astype(np.uint8)
    return mask.astype(np.uint8)


def _extract_contours(mask: np.ndarray) -> list:
    """Extract contours from binary mask."""
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    return list(contours)


def _pick_best_mask(masks: np.ndarray, scores: Optional[np.ndarray] = None) -> np.ndarray:
    """Pick the best mask from SAM multi-mask output."""
    if masks is None or len(masks) == 0:
        return np.zeros((1, 1), dtype=np.uint8)
    if scores is not None and len(scores) == len(masks):
        best_idx = int(np.argmax(scores))
        return masks[best_idx]
    # fallback: pick largest mask
    areas = [int(m.sum()) for m in masks]
    return masks[int(np.argmax(areas))]


# ---------------------------------------------------------------------------
# MobileSAM backend
# ---------------------------------------------------------------------------

class MobileSAMBackend(SAMBackend):
    """MobileSAM — lightweight SAM (~10 MB, CPU friendly)."""

    def load_model(self) -> None:
        try:
            from mobile_sam import sam_model_registry, SamPredictor, SamAutomaticMaskGenerator
        except ImportError:
            raise ImportError(
                "MobileSAM not installed. Install with: pip install mobile-sam"
            )

        import torch

        checkpoint = require_local_sam_checkpoint("mobile_sam")

        device = "cuda" if torch.cuda.is_available() else "cpu"
        model = sam_model_registry["vit_t"](checkpoint=str(checkpoint))
        model.to(device)
        model.eval()

        self._model = model
        self._device = device
        self._predictor = SamPredictor(model)
        self._auto_generator = SamAutomaticMaskGenerator(model)
        self._loaded = True
        logger.info("MobileSAM: loaded on %s", device)

    def segment_with_point(
        self,
        img: np.ndarray,
        point_xy: Tuple[int, int],
        *,
        multimask: bool = True,
    ) -> Tuple[Optional[np.ndarray], Dict[str, Any]]:
        self._ensure_loaded()

        # MobileSAM expects RGB
        if img.ndim == 3 and img.shape[2] == 3:
            img_rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        else:
            img_rgb = img

        self._predictor.set_image(img_rgb)
        import torch
        point = np.array([[point_xy[0], point_xy[1]]])
        label = np.array([1])  # foreground

        masks, scores, _ = self._predictor.predict(
            point_coords=point,
            point_labels=label,
            multimask_output=multimask,
        )

        best = _pick_best_mask(masks, scores)
        mask = _mask_to_uint8(best)

        metrics = {
            "mask_pixels": int(np.count_nonzero(mask)),
            "point": point_xy,
            "num_masks": len(masks),
            "best_score": float(scores.max()) if scores is not None else 0.0,
        }
        return mask, metrics

    def segment_auto(
        self,
        img: np.ndarray,
    ) -> Tuple[Optional[np.ndarray], Optional[list], Dict[str, Any]]:
        self._ensure_loaded()

        if img.ndim == 3 and img.shape[2] == 3:
            img_rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        else:
            img_rgb = img

        results = self._auto_generator.generate(img_rgb)

        if not results:
            h, w = img.shape[:2]
            return np.zeros((h, w), dtype=np.uint8), [], {"segments": 0}

        # Combine all masks
        h, w = img.shape[:2]
        combined = np.zeros((h, w), dtype=np.uint8)
        for r in results:
            seg_mask = r["segmentation"]
            combined[seg_mask > 0] = 255

        contours = _extract_contours(combined)
        metrics = {
            "segments": len(results),
            "mask_pixels": int(np.count_nonzero(combined)),
        }
        return combined, contours, metrics


# ---------------------------------------------------------------------------
# FastSAM backend
# ---------------------------------------------------------------------------

class FastSAMBackend(SAMBackend):
    """FastSAM — YOLO-based fast SAM."""

    def load_model(self) -> None:
        try:
            from ultralytics import FastSAM as _FastSAM
        except ImportError:
            raise ImportError(
                "FastSAM requires ultralytics. Install with: pip install ultralytics"
            )

        import torch
        import functools

        checkpoint = require_local_sam_checkpoint("fast_sam")

        # PyTorch 2.6 defaults to weights_only=True which breaks ultralytics loading.
        # Temporarily patch torch.load to allow unpickling model weights.
        _original_load = torch.load

        @functools.wraps(_original_load)
        def _patched_load(*args, **kwargs):
            kwargs.setdefault("weights_only", False)
            return _original_load(*args, **kwargs)

        try:
            torch.load = _patched_load
            self._model = _FastSAM(str(checkpoint))
        finally:
            torch.load = _original_load

        _persist_checkpoint_setting("fast_sam", checkpoint)

        self._loaded = True
        logger.info("FastSAM: loaded")

    def segment_with_point(
        self,
        img: np.ndarray,
        point_xy: Tuple[int, int],
        *,
        multimask: bool = True,
    ) -> Tuple[Optional[np.ndarray], Dict[str, Any]]:
        self._ensure_loaded()
        from ultralytics.models.fastsam import FastSAMPrompt

        results = self._model(img, retina_masks=True, verbose=False)
        prompt = FastSAMPrompt(img, results, device="cpu")

        masks = prompt.point_prompt(
            points=[[point_xy[0], point_xy[1]]],
            pointlabel=[1],
        )

        h, w = img.shape[:2]
        if masks is not None and len(masks) > 0:
            # masks might be tensor or ndarray
            mask_np = masks
            if hasattr(masks, "cpu"):
                mask_np = masks.cpu().numpy()
            if isinstance(mask_np, np.ndarray):
                if mask_np.ndim == 3:
                    mask_np = mask_np[0]
                elif mask_np.ndim == 4:
                    mask_np = mask_np[0, 0]
                mask = _mask_to_uint8(mask_np)
            else:
                mask = np.zeros((h, w), dtype=np.uint8)
        else:
            mask = np.zeros((h, w), dtype=np.uint8)

        # Resize if needed
        if mask.shape[:2] != (h, w):
            mask = cv2.resize(mask, (w, h), interpolation=cv2.INTER_NEAREST)

        metrics = {
            "mask_pixels": int(np.count_nonzero(mask)),
            "point": point_xy,
        }
        return mask, metrics

    def segment_auto(
        self,
        img: np.ndarray,
    ) -> Tuple[Optional[np.ndarray], Optional[list], Dict[str, Any]]:
        self._ensure_loaded()

        results = self._model(img, retina_masks=True, verbose=False)
        h, w = img.shape[:2]
        combined = np.zeros((h, w), dtype=np.uint8)
        num_segments = 0

        if results and len(results) > 0 and results[0].masks is not None:
            masks_data = results[0].masks.data
            if hasattr(masks_data, "cpu"):
                masks_data = masks_data.cpu().numpy()
            num_segments = len(masks_data)
            for m in masks_data:
                m_resized = m
                if m.shape[:2] != (h, w):
                    m_resized = cv2.resize(
                        m.astype(np.float32), (w, h), interpolation=cv2.INTER_NEAREST
                    )
                combined[m_resized > 0.5] = 255

        contours = _extract_contours(combined)
        metrics = {
            "segments": num_segments,
            "mask_pixels": int(np.count_nonzero(combined)),
        }
        return combined, contours, metrics


# ---------------------------------------------------------------------------
# EfficientSAM backend
# ---------------------------------------------------------------------------

class EfficientSAMBackend(SAMBackend):
    """EfficientSAM — Meta's efficient SAM variant."""

    def load_model(self) -> None:
        try:
            import torch
        except ImportError:
            raise ImportError(
                "EfficientSAM requires torch. Install with: pip install torch"
            )

        checkpoint = require_local_sam_checkpoint("efficient_sam")

        device = "cuda" if torch.cuda.is_available() else "cpu"
        # EfficientSAM still ships as a trusted local TorchScript checkpoint.
        model = torch.jit.load(  # nosec B614
            str(checkpoint),
            map_location=device,
        )
        model.eval()

        self._model = model
        self._device = device
        self._loaded = True
        logger.info("EfficientSAM: loaded on %s", device)

    def _run_point(
        self, img_rgb: np.ndarray, point_xy: Tuple[int, int]
    ) -> np.ndarray:
        """Run EfficientSAM with a single point prompt."""
        import torch

        h, w = img_rgb.shape[:2]
        # Prepare image tensor [1, 3, H, W], normalized 0-1
        img_t = (
            torch.from_numpy(img_rgb)
            .permute(2, 0, 1)
            .unsqueeze(0)
            .float()
            / 255.0
        )
        img_t = img_t.to(self._device)

        # Point prompt
        pts = torch.tensor(
            [[[point_xy[0], point_xy[1]]]], dtype=torch.float, device=self._device
        )
        labels = torch.tensor([[1]], dtype=torch.int, device=self._device)

        with torch.no_grad():
            predicted_logits, predicted_iou = self._model(img_t, pts, labels)

        # predicted_logits shape: [1, N, H, W]
        masks = torch.ge(predicted_logits, 0).cpu().numpy()

        if masks.ndim == 4:
            # pick by iou
            ious = predicted_iou.cpu().numpy().flatten()
            best_idx = int(np.argmax(ious))
            mask = masks[0, best_idx]
        elif masks.ndim == 3:
            mask = masks[0]
        else:
            mask = masks

        mask_uint8 = _mask_to_uint8(mask)
        if mask_uint8.shape[:2] != (h, w):
            mask_uint8 = cv2.resize(mask_uint8, (w, h), interpolation=cv2.INTER_NEAREST)
        return mask_uint8

    def segment_with_point(
        self,
        img: np.ndarray,
        point_xy: Tuple[int, int],
        *,
        multimask: bool = True,
    ) -> Tuple[Optional[np.ndarray], Dict[str, Any]]:
        self._ensure_loaded()

        if img.ndim == 3 and img.shape[2] == 3:
            img_rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        else:
            img_rgb = img

        mask = self._run_point(img_rgb, point_xy)
        metrics = {
            "mask_pixels": int(np.count_nonzero(mask)),
            "point": point_xy,
        }
        return mask, metrics

    def segment_auto(
        self,
        img: np.ndarray,
    ) -> Tuple[Optional[np.ndarray], Optional[list], Dict[str, Any]]:
        """Auto segmentation via grid of point prompts."""
        self._ensure_loaded()

        if img.ndim == 3 and img.shape[2] == 3:
            img_rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        else:
            img_rgb = img

        h, w = img.shape[:2]
        combined = np.zeros((h, w), dtype=np.uint8)

        # Grid of points for auto-segmentation
        step_x = max(w // 6, 16)
        step_y = max(h // 6, 16)
        points = []
        for y in range(step_y, h - step_y + 1, step_y):
            for x in range(step_x, w - step_x + 1, step_x):
                points.append((x, y))

        num_segments = 0
        for pt in points:
            try:
                mask = self._run_point(img_rgb, pt)
                if np.count_nonzero(mask) > 0:
                    combined[mask > 0] = 255
                    num_segments += 1
            except Exception:
                continue

        contours = _extract_contours(combined)
        metrics = {
            "segments": num_segments,
            "mask_pixels": int(np.count_nonzero(combined)),
            "grid_points": len(points),
        }
        return combined, contours, metrics


# ---------------------------------------------------------------------------
# Factory / cache
# ---------------------------------------------------------------------------

_BACKEND_CACHE: Dict[str, SAMBackend] = {}


def get_backend(name: str) -> SAMBackend:
    """Get cached SAM backend by name.

    Args:
        name: One of 'mobile_sam', 'fast_sam', 'efficient_sam'
    """
    if name in _BACKEND_CACHE:
        return _BACKEND_CACHE[name]

    classes = {
        "mobile_sam": MobileSAMBackend,
        "fast_sam": FastSAMBackend,
        "efficient_sam": EfficientSAMBackend,
    }
    if name not in classes:
        raise ValueError(f"Unknown SAM backend: {name}")

    backend = classes[name]()
    _BACKEND_CACHE[name] = backend
    return backend
