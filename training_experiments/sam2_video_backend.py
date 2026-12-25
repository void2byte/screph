"""Thin adapter over Meta's pinned SAM 2.1 video predictor."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from hashlib import sha256
from importlib import metadata, util
from pathlib import Path
import platform
from typing import Any

import numpy as np


@dataclass(frozen=True, slots=True)
class Sam2BackendIssue:
    code: str
    message: str
    repair_action: str = ""


@dataclass(frozen=True, slots=True)
class Sam2MaskObservation:
    frame_index: int
    mask: np.ndarray | None
    confidence: float


def sam2_preflight(params: Mapping[str, Any]) -> tuple[Sam2BackendIssue, ...]:
    issues: list[Sam2BackendIssue] = []
    package_available = util.find_spec("sam2") is not None
    if not package_available:
        issues.append(
            Sam2BackendIssue(
                "backend_missing_dependency",
                "SAM 2 Python package is not installed in ml.runtime.",
                "open_runtime_dependencies:ml.runtime",
            )
        )
    model_path = Path(str(params.get("model_path") or ""))
    if not model_path.is_file():
        issues.append(
            Sam2BackendIssue(
                "backend_missing_model",
                f"SAM 2 checkpoint is unavailable: {model_path}",
                "install_model_asset:sam2.1_hiera_tiny",
            )
        )
    if not str(params.get("config_file") or "").strip():
        issues.append(
            Sam2BackendIssue(
                "backend_invalid_input",
                "SAM 2 config_file is required.",
            )
        )
    device = str(params.get("device") or "")
    if device not in {"cpu", "cuda"}:
        issues.append(
            Sam2BackendIssue(
                "backend_invalid_input",
                "SAM 2 device must be selected explicitly as cpu or cuda.",
            )
        )
    elif device == "cuda" and package_available:
        import torch

        if not torch.cuda.is_available():
            issues.append(
                Sam2BackendIssue(
                    "backend_incompatible_dependency",
                    "CUDA was selected but torch.cuda is unavailable.",
                    "select_runtime_target:cpu",
                )
            )
    return tuple(issues)


class Sam2VideoBackendSession:
    backend_id = "meta.sam2.1.video-predictor"

    def __init__(self) -> None:
        self._predictor: Any | None = None
        self._inference_state: Any | None = None
        self._device = ""
        self.execution_provenance: dict[str, object] = {}

    def open(
        self,
        params: Mapping[str, Any],
        *,
        predictor_builder: Callable[..., Any] | None = None,
    ) -> None:
        issues = sam2_preflight(params) if predictor_builder is None else ()
        if issues:
            detail = "; ".join(f"{item.code}: {item.message}" for item in issues)
            error = RuntimeError(f"SAM 2 backend preflight failed: {detail}")
            error.issues = issues
            raise error
        if predictor_builder is None:
            from sam2.build_sam import build_sam2_video_predictor

            predictor_builder = build_sam2_video_predictor
        config_file = str(params["config_file"])
        model_path = Path(str(params["model_path"])).resolve(strict=True)
        self._device = str(params.get("device") or "cpu")
        self._predictor = predictor_builder(
            config_file,
            str(model_path),
            device=self._device,
            apply_postprocessing=True,
        )
        package_version = (
            metadata.version("SAM-2") if util.find_spec("sam2") is not None else "test"
        )
        self.execution_provenance = {
            "method_id": "propagate_prompt_mask",
            "algorithm_id": "sam2.1",
            "implementation_id": self.backend_id,
            "implementation_version": package_version,
            "runtime_id": "isolated_ml_worker",
            "target": self._device,
            "host_os": platform.system(),
            "config_file": config_file,
            "model_assets": [
                {
                    "path": str(model_path),
                    "sha256": _sha256_file(model_path),
                }
            ],
        }

    def propagate_mask(
        self,
        video_directory: str | Path,
        *,
        keyframe_index: int,
        keyframe_mask: np.ndarray,
        forward_count: int,
        reverse_count: int,
    ) -> tuple[Sam2MaskObservation, ...]:
        predictor = self._predictor
        if predictor is None:
            raise RuntimeError("SAM 2 backend session is not open")
        mask = np.asarray(keyframe_mask, dtype=bool)
        if mask.ndim != 2 or not mask.any():
            raise ValueError("SAM 2 keyframe mask must be a non-empty 2D array")
        if min(keyframe_index, forward_count, reverse_count) < 0:
            raise ValueError("SAM 2 frame indexes and counts must be non-negative")

        import torch

        autocast = (
            torch.autocast("cuda", dtype=torch.bfloat16)
            if self._device == "cuda"
            else _NullContext()
        )
        observations: list[Sam2MaskObservation] = []
        with torch.inference_mode(), autocast:
            state = predictor.init_state(
                video_path=str(Path(video_directory).resolve(strict=True)),
                offload_video_to_cpu=True,
                offload_state_to_cpu=False,
                async_loading_frames=False,
            )
            self._inference_state = state
            predictor.add_new_mask(
                inference_state=state,
                frame_idx=keyframe_index,
                obj_id="screph-selected-instance",
                mask=mask,
            )
            for reverse, count in ((False, forward_count), (True, reverse_count)):
                if count == 0:
                    continue
                for (
                    frame_index,
                    object_ids,
                    mask_logits,
                ) in predictor.propagate_in_video(
                    state,
                    start_frame_idx=keyframe_index,
                    max_frame_num_to_track=count,
                    reverse=reverse,
                ):
                    if int(frame_index) == keyframe_index:
                        continue
                    object_index = tuple(object_ids).index("screph-selected-instance")
                    observations.append(
                        _observation_from_logits(
                            int(frame_index),
                            mask_logits[object_index],
                        )
                    )
        return tuple(sorted(observations, key=lambda item: item.frame_index))

    def close(self, reason: str = "completed") -> None:
        del reason
        if self._predictor is not None and self._inference_state is not None:
            self._predictor.reset_state(self._inference_state)
        self._inference_state = None
        self._predictor = None


class _NullContext:
    def __enter__(self) -> None:
        return None

    def __exit__(self, *_args: object) -> None:
        return None


def _observation_from_logits(
    frame_index: int,
    mask_logits: Any,
) -> Sam2MaskObservation:
    values = mask_logits
    if hasattr(values, "detach"):
        values = values.detach()
    if hasattr(values, "float"):
        values = values.float()
    if hasattr(values, "cpu"):
        values = values.cpu()
    if hasattr(values, "numpy"):
        values = values.numpy()
    logits = np.asarray(values, dtype=np.float32)
    while logits.ndim > 2 and logits.shape[0] == 1:
        logits = logits[0]
    if logits.ndim != 2:
        raise RuntimeError("SAM 2 returned mask logits with an unexpected shape")
    mask = logits > 0.0
    if not mask.any():
        return Sam2MaskObservation(frame_index, None, 0.0)
    foreground_logits = np.clip(logits[mask], -30.0, 30.0)
    confidence = float(np.mean(1.0 / (1.0 + np.exp(-foreground_logits))))
    return Sam2MaskObservation(frame_index, mask, confidence)


def _sha256_file(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


__all__ = [
    "Sam2BackendIssue",
    "Sam2MaskObservation",
    "Sam2VideoBackendSession",
    "sam2_preflight",
]
