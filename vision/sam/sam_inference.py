"""
Unified SAM inference layer.

Provides a common interface for MobileSAM, FastSAM and EfficientSAM backends.
Each backend lazily loads the model on first use and caches it for subsequent calls.
"""
from __future__ import annotations

import logging
import os
import sys
import threading
from collections import OrderedDict
from contextlib import contextmanager
import shutil
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np
from PySide6.QtCore import QCoreApplication, QThread

from vision.model_settings_access import (
    SAM_DEFAULT_FILENAMES,
    load_sam_runtime_settings,
    save_sam_checkpoint_override,
)
from vision.model_artifacts import (
    assert_operator_managed_model_path,
    download_huggingface_artifact,
    get_manual_artifact,
)

from .lifecycle import (SAMLoadRequest, SAMArtifactChanged, check_cancelled,
                        file_identity, inspect_sam_artifact, snapshot_sam_request,
                        verified_checkpoint_stream)

logger = logging.getLogger(__name__)

def _load_sam_settings(settings_manager=None):
    return load_sam_runtime_settings(
        settings_manager,
        context="SamInference",
        report_missing_backend=True,
    )


def _get_models_dir(settings_manager=None) -> Path:
    return _load_sam_settings(settings_manager).models_dir


def _ensure_models_dir(settings_manager=None) -> Path:
    model_dir = _get_models_dir(settings_manager)
    model_dir.mkdir(parents=True, exist_ok=True)
    return model_dir


def get_checkpoint_path(backend_name: str, *, settings_manager=None) -> Optional[Path]:
    model_dir = _ensure_models_dir(settings_manager)
    backend_key = str(backend_name or "").strip()
    settings = _load_sam_settings(settings_manager)
    override = settings.checkpoint_override_for_backend(backend_key)
    if override is not None:
        return override
    filename = SAM_DEFAULT_FILENAMES.get(backend_key)
    if filename is None:
        return None
    return model_dir / filename


_MANAGED_SAM_ARTIFACTS: dict[str, tuple[str, str]] = {
    "mobile_sam": ("dhkim2810/MobileSAM", "mobile_sam.pt"),
    "efficient_sam": ("yunyangx/EfficientSAM", "efficient_sam_vits.pt"),
}

_MANUAL_SAM_ARTIFACTS: dict[str, str] = {
    "fast_sam": "sam.fast_sam_s",
}

def _resolve_checkpoint_target(backend_name: str, *, settings_manager=None) -> Path:
    checkpoint = get_checkpoint_path(backend_name, settings_manager=settings_manager)
    if checkpoint is None:
        raise ValueError(f"Unknown SAM backend: {backend_name}")
    return checkpoint.expanduser().resolve()


def _persist_checkpoint_setting(
    backend_name: str,
    checkpoint: Path,
    *,
    settings_manager=None,
) -> None:
    save_sam_checkpoint_override(
        settings_manager,
        backend_name,
        checkpoint,
        context="SamInference.checkpoint_save",
    )


def supports_managed_sam_provisioning(backend_name: str) -> bool:
    return str(backend_name or "").strip() in _MANAGED_SAM_ARTIFACTS


def get_sam_manual_provisioning_details(
    backend_name: str,
    *,
    settings_manager=None,
) -> tuple[str, str]:
    backend_key = str(backend_name or "").strip()
    artifact_id = _MANUAL_SAM_ARTIFACTS.get(backend_key)
    if not artifact_id:
        raise ValueError(f"{backend_name} does not use manual SAM provisioning")

    artifact = get_manual_artifact(artifact_id)
    checkpoint = _resolve_checkpoint_target(
        backend_key,
        settings_manager=settings_manager,
    )
    details = [
        QCoreApplication.translate(
            "SamInference",
            "Automatic provisioning is disabled for {}.",
        ).format(backend_key),
        QCoreApplication.translate(
            "SamInference",
            "Download {} manually from the official FastSAM source.",
        ).format(artifact.filename),
        QCoreApplication.translate(
            "SamInference",
            "Expected checkpoint path: {}",
        ).format(checkpoint),
    ]
    if artifact.notes:
        details.append(artifact.notes)
    if artifact.source_url:
        details.append(
            QCoreApplication.translate(
                "SamInference",
                "Official source: {}",
            ).format(artifact.source_url)
        )
    return "\n\n".join(details), artifact.source_url


def provision_sam_checkpoint(backend_name: str, *, settings_manager=None) -> Path:
    backend_key = str(backend_name or "").strip()
    model_dir = _ensure_models_dir(settings_manager).resolve()
    checkpoint = _resolve_checkpoint_target(
        backend_key,
        settings_manager=settings_manager,
    )

    if checkpoint.exists():
        trusted_checkpoint = assert_operator_managed_model_path(
            checkpoint,
            allowed_roots=[model_dir],
        )
        _persist_checkpoint_setting(
            backend_key,
            trusted_checkpoint,
            settings_manager=settings_manager,
        )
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
        _persist_checkpoint_setting(
            backend_key,
            trusted_checkpoint,
            settings_manager=settings_manager,
        )
        return trusted_checkpoint

    if backend_key in _MANUAL_SAM_ARTIFACTS:
        details, _source_url = get_sam_manual_provisioning_details(
            backend_key,
            settings_manager=settings_manager,
        )
        raise RuntimeError(details)

    raise ValueError(f"Unknown SAM backend: {backend_name}")


def require_local_sam_checkpoint(backend_name: str, *, settings_manager=None) -> Path:
    backend_key = str(backend_name or "").strip()
    model_dir = _ensure_models_dir(settings_manager).resolve()
    checkpoint = _resolve_checkpoint_target(
        backend_key,
        settings_manager=settings_manager,
    )

    if checkpoint.exists():
        trusted_checkpoint = assert_operator_managed_model_path(
            checkpoint,
            allowed_roots=[model_dir],
        )
        _persist_checkpoint_setting(
            backend_key,
            trusted_checkpoint,
            settings_manager=settings_manager,
        )
        return trusted_checkpoint

    if backend_key in _MANUAL_SAM_ARTIFACTS:
        details, _source_url = get_sam_manual_provisioning_details(
            backend_key,
            settings_manager=settings_manager,
        )
        raise FileNotFoundError(details)

    if backend_key in _MANAGED_SAM_ARTIFACTS:
        raise FileNotFoundError(
            QCoreApplication.translate(
                "SamInference",
                "SAM checkpoint is not provisioned yet. "
                "Expected path: {}. "
                "Provision it explicitly from the CV Models tab or call "
                "provision_sam_checkpoint('{}').",
            ).format(checkpoint, backend_key)
        )

    raise ValueError(f"Unknown SAM backend: {backend_name}")


# ---------------------------------------------------------------------------
# Abstract base
# ---------------------------------------------------------------------------

class SAMBackend(ABC):
    """Native state owned by the bounded cache, usable only under an execution lease."""

    def __init__(self, request, artifact, device, runtime) -> None:
        self.request, self.artifact = request, artifact
        self._device, self._runtime = device, runtime
        self._model = None
        self._loaded = False
        self._lease_thread_id = None

    @abstractmethod
    def _load_model(self, checkpoint) -> None:
        """Load from a verified private stream, never from a live settings path."""

    @abstractmethod
    def segment_with_point(self, img, point_xy, *, multimask=True):
        pass

    @abstractmethod
    def segment_auto(self, img):
        pass

    def _require_lease(self) -> None:
        if not self._loaded or self._lease_thread_id != threading.get_ident():
            raise RuntimeError("SAM backend requires an active acquire_backend lease")

    def close(self) -> None:
        self._model = None
        self._predictor = None
        self._auto_generator = None
        self._loaded = False
        self._lease_thread_id = None

    @property
    def provenance(self) -> dict:
        return {"backend": self.request.backend_name, "checkpoint": str(self.artifact.path),
                "sha256": self.artifact.sha256, "expected_sha256": self.artifact.expected_sha256,
                "trust": self.artifact.trust, "source": self.artifact.source,
                "file_identity": list(self.artifact.identity), "device": self._device,
                "runtime": list(self._runtime), "settings_owner_key": self.request.owner_key}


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

    def _load_model(self, checkpoint) -> None:
        try:
            from mobile_sam import sam_model_registry, SamPredictor, SamAutomaticMaskGenerator
        except ImportError as exc:
            raise ImportError("MobileSAM is unavailable in the selected ML runtime; repair ml.runtime.") from exc
        import torch
        # Build the architecture locally; do not delegate checkpoint loading to the SDK.
        model = sam_model_registry["vit_t"](checkpoint=None)
        state = torch.load(checkpoint, map_location="cpu", weights_only=True)
        model.load_state_dict(state)
        model.to(self._device)
        model.eval()
        self._model = model
        self._predictor = SamPredictor(model)
        self._auto_generator = SamAutomaticMaskGenerator(model)

    def segment_with_point(
        self,
        img: np.ndarray,
        point_xy: Tuple[int, int],
        *,
        multimask: bool = True,
    ) -> Tuple[Optional[np.ndarray], Dict[str, Any]]:
        self._require_lease()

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
        self._require_lease()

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

    def _load_model(self, checkpoint) -> None:
        raise RuntimeError(
            "FastSAM loading is blocked: the current manual checkpoint has no authenticity pin, "
            "and the installed Ultralytics checkpoint constructor cannot accept an explicit "
            "restricted loader. Loading a full pickled model requires unsafe deserialization. "
            "No global torch.load override, allowlist expansion, download or installation is performed."
        )

    def segment_with_point(
        self,
        img: np.ndarray,
        point_xy: Tuple[int, int],
        *,
        multimask: bool = True,
    ) -> Tuple[Optional[np.ndarray], Dict[str, Any]]:
        self._require_lease()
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
        self._require_lease()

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

    def _load_model(self, checkpoint) -> None:
        import torch
        # Pinned TorchScript bytes, verified before this loader is reached.
        model = torch.jit.load(checkpoint, map_location=self._device)  # nosec B614
        model.eval()
        self._model = model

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
        self._require_lease()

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
        self._require_lease()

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

_BACKEND_CACHE = OrderedDict()
_SAM_EXECUTION_GATE = threading.Lock()
_SAM_LEASE = threading.local()
_MAX_CACHED_BACKENDS = 2


def _require_worker() -> None:
    app = QCoreApplication.instance()
    if app is not None and QThread.currentThread() == app.thread():
        raise RuntimeError("SAM verification/load/inference must run outside the GUI thread")


def _runtime_identity(device_policy: str, backend_name: str) -> tuple[str, tuple]:
    import torch
    device = device_policy
    if device == "auto":
        device = f"cuda:{torch.cuda.current_device()}" if torch.cuda.is_available() else "cpu"
    if device.startswith("cuda:"):
        index = int(device[5:])
        if not torch.cuda.is_available() or index >= torch.cuda.device_count():
            raise RuntimeError(f"Requested SAM device is unavailable: {device}")
    import importlib.util
    import importlib.metadata
    module, distribution = {"mobile_sam": ("mobile_sam", "mobile-sam"),
                            "fast_sam": ("ultralytics", "ultralytics"),
                            "efficient_sam": ("torch", "torch")}[backend_name]
    spec = importlib.util.find_spec(module)
    try:
        version = importlib.metadata.version(distribution)
    except importlib.metadata.PackageNotFoundError:
        version = "unavailable"
    return device, (os.getpid(), sys.executable, sys.prefix, str(torch.__version__),
                    str(torch.__file__), str(torch.version.cuda), str(torch.get_default_dtype()),
                    module, version, str(spec.origin if spec else "missing"), device)


@contextmanager
def acquire_backend(name: str | None = None, *, settings_manager=None,
                    request: SAMLoadRequest | None = None, device: str = "auto", cancelled=None, owner_key=None):
    """Worker-only lease: full digest, bounded LRU, serialized load and inference.

    The model cannot be evicted or rebound until the lease exits. Consumers must
    not retain native model objects beyond this context. A native call already
    entered may delay cancellation; no new load overlaps it in this process.
    """
    _require_worker()
    if getattr(_SAM_LEASE, "active", False):
        raise RuntimeError("SAM leases are not reentrant")
    if request is not None and (name is not None or settings_manager is not None):
        raise ValueError("Pass a frozen SAM request or name/settings, not both")
    request = request or snapshot_sam_request(name, settings_manager=settings_manager, device=device, owner_key=owner_key)
    while not _SAM_EXECUTION_GATE.acquire(timeout=0.05):
        check_cancelled(cancelled)
    _SAM_LEASE.active = True
    backend = None
    key = None
    try:
        check_cancelled(cancelled)
        artifact = inspect_sam_artifact(request, cancelled)
        resolved_device, runtime = _runtime_identity(request.device_policy, request.backend_name)
        # Exact content identity is checked off-thread on every acquisition, even
        # if a writer restored the original file size and modification timestamp.
        key = (request.configuration_key, artifact, runtime)
        backend = _BACKEND_CACHE.get(key)
        if backend is None:
            while len(_BACKEND_CACHE) >= _MAX_CACHED_BACKENDS:
                _, old = _BACKEND_CACHE.popitem(last=False)
                old.close()
            classes = {"mobile_sam": MobileSAMBackend, "fast_sam": FastSAMBackend,
                       "efficient_sam": EfficientSAMBackend}
            backend = classes[request.backend_name](request, artifact, resolved_device, runtime)
            with verified_checkpoint_stream(artifact, cancelled) as stream:
                backend._load_model(stream)
            check_cancelled(cancelled)
            if file_identity(artifact.path) != artifact.identity:
                raise SAMArtifactChanged("SAM checkpoint changed during native loading")
            backend._loaded = True
            _BACKEND_CACHE[key] = backend
        else:
            _BACKEND_CACHE.move_to_end(key)
        check_cancelled(cancelled)
        backend._lease_thread_id = threading.get_ident()
        yield backend
        check_cancelled(cancelled)
    except Exception:
        if backend is not None:
            _BACKEND_CACHE.pop(key, None)
            backend.close()
        raise
    finally:
        if backend is not None:
            backend._lease_thread_id = None
        _SAM_LEASE.active = False
        _SAM_EXECUTION_GATE.release()


def preload_sam_request(request: SAMLoadRequest, cancelled=None) -> dict:
    with acquire_backend(request=request, cancelled=cancelled) as backend:
        return backend.provenance


def clear_backend_cache() -> bool:
    """Nonblocking cleanup; never destroy state borrowed by an active operation."""
    if not _SAM_EXECUTION_GATE.acquire(blocking=False):
        return False
    try:
        for backend in _BACKEND_CACHE.values():
            backend.close()
        _BACKEND_CACHE.clear()
        return True
    finally:
        _SAM_EXECUTION_GATE.release()
