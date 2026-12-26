"""Immutable CV apply requests executed through the shared Qt job contract."""

from __future__ import annotations

import copy
import hashlib
import json
import time
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import cv2
import numpy as np
from PySide6.QtCore import QRectF
from PySide6.QtGui import QImage

from runtime.qt_jobs import CancellationToken, JobRequest
from screen_selector.cv.methods.core.types import CVFrame
from screen_selector.cv.methods.core.spatial import ensure_spatial_state, remap_mask
from screen_selector.cv.processing import run_explicit_mode_frame
from screen_selector.cv.result_store.execution_recipe import CVExecutionRecipeGraph


@dataclass(frozen=True, slots=True)
class CVApplyRequest:
    image: np.ndarray
    mode: str
    ui_mode: str
    pipeline_runtime: str
    params_json: str
    settings_json: str
    owner_id: str
    execution_recipe_json: str
    execution_recipe_hash: str
    pipeline_json: str = ""
    method_flow_json: str = ""
    roi_rect: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    force_save: bool = True
    is_full_image: bool = False
    live_preview: bool = False
    show_warning_dialogs: bool = False
    auto_save_on_apply: bool = True
    context_revision: str = ""
    input_token_json: str = ""
    roi_shape_mask: np.ndarray | None = None
    series_target_element_id: str = ""
    series_annotation: str = ""
    series_replace_image_path: str = ""
    save_mask_as_new: bool = False
    execution_mode: str = "ui"
    cv_app_mode: str = "general"
    point_prompt: tuple[float, float] | None = None
    point_prompt_request_json: str = ""
    automatic_revision: int = -1
    automatic: bool = False
    sam_settings_owner_key: str = ""
    calibration_source_json: str = ""
    persistence_admission: Any = None
    reference_images: tuple[tuple[str, bytes], ...] = ()
    initiator: str = "user"
    # The number of the job, of its publication and of its journal record.
    run_id: str = field(default_factory=lambda: uuid4().hex)

    def __post_init__(self) -> None:
        if not isinstance(self.image, np.ndarray) or self.image.size <= 0:
            raise ValueError("CV apply request requires a non-empty numpy image.")
        if bool(self.image.flags.writeable):
            raise ValueError("CV apply request image must be read-only.")
        if not str(self.mode or "").strip():
            raise ValueError("CV apply request mode is required.")
        if not str(self.owner_id or "").strip():
            raise ValueError("CV apply request owner_id is required.")
        if not self.execution_recipe_json or not self.execution_recipe_hash:
            raise ValueError("CV apply request requires an immutable execution recipe.")
        recipe = CVExecutionRecipeGraph.from_dict(
            json.loads(self.execution_recipe_json)
        )
        if recipe.recipe_hash != self.execution_recipe_hash:
            raise ValueError("CV apply request recipe hash mismatch.")
        if self.calibration_source_json:
            from camera_calibration.domain.binding import SourceBinding
            calibration_source = SourceBinding.from_dict(json.loads(self.calibration_source_json)).to_dict()
            if calibration_source != recipe.execution_settings.get("calibration_source"):
                raise ValueError("CV calibration source differs from frozen execution recipe")
        elif recipe.execution_settings.get("calibration_source"):
            raise ValueError("CV calibration source snapshot is missing")
        self._validate_dispatch_payload_hashes(recipe)
        from screen_selector.cv.reference_assets import reference_uris, validate_reference_bytes
        if len(self.reference_images) > 2 or set(reference_uris(json.loads(self.params_json))) != {
                uri for uri, _data in self.reference_images}:
            raise ValueError("CV reference image snapshot differs from method parameters")
        for uri, data in self.reference_images:
            validate_reference_bytes(uri, data)
        if self.input_token_json:
            token = json.loads(self.input_token_json)
            if not isinstance(token, dict):
                raise ValueError("CV apply request input token must be an object.")
        else:
            token = {}
        if self.roi_shape_mask is not None:
            mask = np.asarray(self.roi_shape_mask)
            if mask.ndim != 2 or mask.shape != self.image.shape[:2]:
                raise ValueError("CV apply ROI shape mask must match its image.")
            if bool(mask.flags.writeable):
                raise ValueError("CV apply ROI shape mask must be read-only.")
            normalized = np.where(mask > 0, 255, 0).astype(np.uint8, copy=False)
            expected_mask_digest = str(token.get("roi_shape_mask_sha256") or "")
            actual_mask_digest = "sha256:" + hashlib.sha256(
                normalized.tobytes()
            ).hexdigest()
            if expected_mask_digest != actual_mask_digest:
                raise ValueError("CV apply ROI shape mask identity changed.")
        execution_mode = str(self.execution_mode or "").strip().lower()
        if execution_mode not in {"ui", "point_prompt"}:
            raise ValueError("CV apply request execution_mode is invalid.")
        if execution_mode == "point_prompt":
            if self.point_prompt is None or len(tuple(self.point_prompt)) != 2:
                raise ValueError("Point-prompt CV request requires one local point.")
            point = tuple(float(value) for value in self.point_prompt)
            if min(point) < 0.0:
                raise ValueError("Point-prompt local coordinates must be non-negative.")
            object.__setattr__(self, "point_prompt", point)
            metadata = json.loads(self.point_prompt_request_json or "{}")
            if not isinstance(metadata, dict) or not metadata:
                raise ValueError(
                    "Point-prompt CV request requires immutable request metadata."
                )
        elif self.point_prompt is not None or self.point_prompt_request_json:
            raise ValueError("UI CV request cannot carry point-prompt state.")
        object.__setattr__(self, "execution_mode", execution_mode)

    def rect(self) -> QRectF:
        x, y, width, height = self.roi_rect
        return QRectF(float(x), float(y), float(width), float(height))

    def execution_recipe(self) -> CVExecutionRecipeGraph:
        recipe = CVExecutionRecipeGraph.from_dict(json.loads(self.execution_recipe_json))
        if recipe.recipe_hash != self.execution_recipe_hash:
            raise ValueError("CV apply request recipe identity changed.")
        self._validate_dispatch_payload_hashes(recipe)
        return recipe

    def _validate_dispatch_payload_hashes(
        self,
        recipe: CVExecutionRecipeGraph,
    ) -> None:
        expected = dict(
            recipe.execution_settings.get("dispatch_payload_hashes") or {}
        )
        if not expected:
            return
        actual = {}
        for key, payload in (
            ("pipeline_json_sha256", self.pipeline_json),
            ("method_flow_json_sha256", self.method_flow_json),
        ):
            if payload:
                actual[key] = hashlib.sha256(
                    payload.encode("utf-8")
                ).hexdigest()
        if expected != actual:
            raise ValueError(
                "CV apply request dispatch payload identity changed."
            )

    def roi_input_token(self) -> dict[str, Any]:
        if not self.input_token_json:
            return {}
        value = json.loads(self.input_token_json)
        if not isinstance(value, dict):
            raise ValueError("CV apply request input token must be an object.")
        return value

    def record(self) -> "CVApplyRequestRecord":
        """Identity of this request without its pixels, mask or reference bytes."""

        return CVApplyRequestRecord(
            mode=self.mode, ui_mode=self.ui_mode, owner_id=self.owner_id,
            execution_recipe_json=self.execution_recipe_json,
            execution_recipe_hash=self.execution_recipe_hash,
            pipeline_json=self.pipeline_json, method_flow_json=self.method_flow_json,
            roi_rect=tuple(self.roi_rect), input_token_json=self.input_token_json,
            run_id=self.run_id,
        )


@dataclass(frozen=True, slots=True)
class CVApplyRequestRecord:
    """What a finished request was, for owners that outlive its execution.

    A receipt kept after the run must not retain the frame: an Agent run
    registry held one full input image per receipt before this type existed.
    """

    mode: str
    ui_mode: str
    owner_id: str
    execution_recipe_json: str
    execution_recipe_hash: str
    pipeline_json: str = ""
    method_flow_json: str = ""
    roi_rect: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    input_token_json: str = ""
    run_id: str = ""

    execution_recipe = CVApplyRequest.execution_recipe
    _validate_dispatch_payload_hashes = CVApplyRequest._validate_dispatch_payload_hashes
    roi_input_token = CVApplyRequest.roi_input_token

    def record(self) -> "CVApplyRequestRecord":
        return self


@dataclass(frozen=True, slots=True)
class CVApplyPublication:
    """UI owner's acknowledgement, distinct from successful worker execution."""

    accepted: bool
    reason: str
    execution_recipe_hash: str = ""
    message: str = ""


@dataclass(frozen=True, slots=True)
class CVApplyWorkerResult:
    request: CVApplyRequest
    frame: CVFrame
    pipeline_trace: tuple[dict[str, Any], ...] = ()
    duration_ms: float = 0.0
    prepared_bundle: Any = None

    @property
    def execution_recipe_hash(self) -> str:
        return self.request.execution_recipe_hash


class FrozenSettingsSnapshot:
    """Read-only settings port detached from the live SettingsManager."""

    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = copy.deepcopy(dict(payload or {}))

    def get_setting(
        self,
        key: str,
        default: Any = None,
        expected_type: type | None = None,
    ) -> Any:
        current: Any = self._payload
        for part in str(key or "").split("."):
            if not isinstance(current, dict) or part not in current:
                return copy.deepcopy(default)
            current = current[part]
        value = copy.deepcopy(current)
        if expected_type is not None and not isinstance(value, expected_type):
            raise TypeError(
                f"Frozen setting {key!r} expected {expected_type.__name__}, "
                f"got {type(value).__name__}."
            )
        return value

    def get(self, key: str, default: Any = None) -> Any:
        return self.get_setting(key, default)

    def get_all_settings(self) -> dict[str, Any]:
        return copy.deepcopy(self._payload)

    def get_all(self) -> dict[str, Any]:
        return self.get_all_settings()

    def reload_if_changed(self) -> bool:
        return False

    def set_setting(self, _key: str, _value: Any) -> bool:
        raise RuntimeError("A CV worker cannot mutate the frozen settings snapshot.")


def json_snapshot(value: Any, *, label: str) -> str:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} is not serializable for a CV worker: {exc}") from exc


def readonly_image_snapshot(image: np.ndarray) -> np.ndarray:
    snapshot = np.array(image, copy=True)
    snapshot.setflags(write=False)
    return snapshot


def readonly_mask_snapshot(mask: Any) -> np.ndarray | None:
    if mask is None:
        return None
    snapshot = np.where(np.asarray(mask) > 0, 255, 0).astype(np.uint8)
    if snapshot.ndim != 2 or snapshot.size <= 0:
        raise ValueError("CV ROI shape mask must be a non-empty 2D array.")
    snapshot.setflags(write=False)
    return snapshot


def _clip_frame_to_roi_shape(
    frame: CVFrame,
    roi_shape_mask: np.ndarray | None,
) -> CVFrame:
    """Keep non-rectangular ROI pixels out of every raster result."""

    if roi_shape_mask is None:
        return frame
    base_mask = np.where(roi_shape_mask > 0, 255, 0).astype(np.uint8)
    working = frame.working_image
    base_image = frame.base_image
    if base_image is None:
        base_image = working
    state = ensure_spatial_state(
        frame.data,
        base_image=base_image,
        current_image=working,
    )
    current_shape = (
        tuple(int(value) for value in working.shape[:2])
        if isinstance(working, np.ndarray) and working.size
        else tuple(int(value) for value in state.current_shape[:2])
    )
    if current_shape and (current_shape != base_mask.shape or state.spatial_generation):
        current_mask = remap_mask(
            base_mask,
            state.base_to_current_transform(),
            current_shape,
            border_value=0,
        )
    else:
        current_mask = base_mask
    if current_mask is None:
        raise RuntimeError("Cannot map the ROI shape mask to the CV result")
    current_mask = np.where(current_mask > 0, 255, 0).astype(np.uint8)

    def clip_image(value: Any, mask: np.ndarray) -> Any:
        if not isinstance(value, np.ndarray) or value.size <= 0:
            return value
        if value.shape[:2] != mask.shape:
            return value
        clipped = np.array(value, copy=True)
        if clipped.ndim == 2:
            clipped[mask == 0] = 0
        else:
            clipped[mask == 0, ...] = 0
        return clipped

    frame.image = clip_image(frame.image, current_mask)
    frame.base_image = clip_image(frame.base_image, base_mask)
    if isinstance(frame.preview_qimg, QImage) and not frame.preview_qimg.isNull():
        qimg = frame.preview_qimg.convertToFormat(QImage.Format.Format_RGBA8888)
        size = (qimg.height(), qimg.width())
        preview_mask = current_mask if size == current_mask.shape else base_mask if size == base_mask.shape else None
        if preview_mask is not None:
            rgba = np.frombuffer(qimg.constBits(), dtype=np.uint8).reshape(qimg.height(), qimg.bytesPerLine())[:, :qimg.width()*4].reshape(qimg.height(), qimg.width(), 4).copy()
            rgba[preview_mask == 0] = 0
            frame.preview_qimg = QImage(rgba.data, rgba.shape[1], rgba.shape[0], rgba.strides[0], QImage.Format.Format_RGBA8888).copy()
    if isinstance(frame.mask, np.ndarray) and frame.mask.size:
        mask_for_result = (
            current_mask if frame.mask.shape[:2] == current_mask.shape else base_mask
        )
        if frame.mask.shape[:2] != mask_for_result.shape:
            raise RuntimeError(
                "CV mask geometry cannot be reconciled with the selected ROI shape"
            )
        clipped_mask = np.where(frame.mask > 0, frame.mask, 0).astype(
            frame.mask.dtype,
            copy=False,
        )
        clipped_mask = np.where(mask_for_result > 0, clipped_mask, 0).astype(
            frame.mask.dtype,
            copy=False,
        )
        frame.mask = clipped_mask
        # A graph can route contours and a mask from different branches. Clipping
        # the raster must neither replace filtered geometry nor add an output
        # the graph (or a Python method) did not declare.
        if frame.contours is None and frame.data.get("declared_result_kinds") is None:
            contours, _hierarchy = cv2.findContours(
                np.where(clipped_mask > 0, 255, 0).astype(np.uint8),
                cv2.RETR_EXTERNAL,
                cv2.CHAIN_APPROX_SIMPLE,
            )
            frame.contours = list(contours or ())
    frame.metrics = {
        **dict(frame.metrics or {}),
        "roi_shape_mask_applied": True,
        "roi_shape_pixel_count": int(np.count_nonzero(base_mask)),
    }
    frame.data = {
        **dict(frame.data or {}),
        "roi_shape_mask": {
            "space": "base_roi_px",
            "sha256": "sha256:" + hashlib.sha256(base_mask.tobytes()).hexdigest(),
            "pixel_count": int(np.count_nonzero(base_mask)),
        },
    }
    return frame


def settings_manager_snapshot(settings_manager: Any) -> str:
    getter = getattr(settings_manager, "get_all_settings", None)
    if not callable(getter):
        getter = getattr(settings_manager, "get_all", None)
    if not callable(getter):
        raise RuntimeError(
            "CV apply requires a settings manager with get_all_settings/get_all."
        )
    payload = getter()
    if not isinstance(payload, dict):
        raise TypeError("Settings manager snapshot must be a dictionary.")
    return json_snapshot(payload, label="CV settings snapshot")


def execute_cv_apply_request(
    job_request: JobRequest,
    token: CancellationToken,
    request: CVApplyRequest,
) -> CVApplyWorkerResult:
    from .work_request import CVPanelWorkRequest
    if isinstance(request, CVPanelWorkRequest):
        token.checkpoint()
        return request.work(token)
    if job_request.context_revision != request.context_revision:
        raise RuntimeError("CV job/request context revisions do not match.")
    recipe = request.execution_recipe()
    token.checkpoint()
    started = time.perf_counter()
    settings_payload = json.loads(request.settings_json or "{}")
    if not isinstance(settings_payload, dict):
        raise TypeError("CV settings snapshot root must be an object.")
    settings_snapshot = FrozenSettingsSnapshot(settings_payload)
    runtime_panel = SimpleNamespace(
        _allow_custom_execution=not request.live_preview and not request.automatic,
        _allow_python_code_preview=request.live_preview,
        mw=SimpleNamespace(settings_manager=settings_snapshot),
        _ocr_settings_changed=False,
        sam_settings_owner_key=request.sam_settings_owner_key,
        sam_cancelled=lambda: token.is_cancelled,
    )

    params = json.loads(request.params_json or "{}")
    if not isinstance(params, dict):
        raise TypeError("CV method parameter snapshot must be an object.")
    from screen_selector.cv.reference_assets import with_reference_pixels
    params = with_reference_pixels(params, request.reference_images)

    pipeline_spec = None
    compiled_pipeline_plan = None
    if request.pipeline_json:
        from screen_selector.cv.pipeline.models import deserialize_pipeline_spec_strict
        from screen_selector.cv.pipeline.compiler import compile_pipeline_spec

        pipeline_spec = deserialize_pipeline_spec_strict(
            json.loads(request.pipeline_json)
        )
        compiled_pipeline_plan = compile_pipeline_spec(pipeline_spec)
        expected_plan_digest = str(
            recipe.execution_settings.get("compiled_plan_digest") or ""
        ).strip()
        if not expected_plan_digest:
            raise RuntimeError(
                "CV worker linear execution recipe is missing the "
                "compiled plan digest."
            )
        if compiled_pipeline_plan.plan_digest != expected_plan_digest:
            raise RuntimeError(
                "CV worker compiled linear plan does not match the "
                "captured execution recipe."
            )
        captured_result_binding = dict(
            recipe.declared_output_contract.get(
                "compiled_result_binding"
            )
            or {}
        )
        if (
            captured_result_binding
            != compiled_pipeline_plan.result_binding.to_dict()
        ):
            raise RuntimeError(
                "CV worker compiled linear result binding does not match "
                "the captured execution recipe."
            )

    method_flow_spec = None
    compiled_graph_plan = None
    if request.method_flow_json:
        from screen_selector.cv.pipeline.method_graph_ui.compiler import (
            compile_graph_spec,
        )
        from screen_selector.cv.pipeline.method_graph_ui.models import (
            deserialize_graph_spec_strict,
        )

        method_flow_spec = deserialize_graph_spec_strict(
            json.loads(request.method_flow_json)
        )
        compiled_graph_plan = compile_graph_spec(method_flow_spec)
        expected_plan_digest = str(
            recipe.execution_settings.get("compiled_plan_digest") or ""
        ).strip()
        if not expected_plan_digest:
            raise RuntimeError(
                "CV worker graph execution recipe is missing the "
                "compiled plan digest."
            )
        if compiled_graph_plan.plan_digest != expected_plan_digest:
            raise RuntimeError(
                "CV worker compiled graph plan does not match the "
                "captured execution recipe."
            )
        captured_result_binding = dict(
            recipe.declared_output_contract.get(
                "compiled_result_binding"
            )
            or {}
        )
        if (
            captured_result_binding
            != compiled_graph_plan.result_binding.to_dict()
        ):
            raise RuntimeError(
                "CV worker compiled graph result binding does not match "
                "the captured execution recipe."
            )

    token.checkpoint()
    lineage = recipe.lineage
    input_identity = {
        "canonical_source_ref": str(lineage.canonical_source_ref or ""),
        "source_revision": int(lineage.source_revision),
        "context_revision": int(lineage.context_revision),
        "presentation_id": str(lineage.input_presentation_id or ""),
        "material_revision": int(lineage.input_material_revision),
        "applied_pipeline_revision": int(
            lineage.applied_pipeline_revision
        ),
    }
    frame = run_explicit_mode_frame(
        mode=request.mode,
        ui_mode=request.ui_mode,
        roi_img=request.image,
        params=params,
        runtime_panel=runtime_panel,
        force_save=request.force_save,
        pipeline_spec=pipeline_spec,
        method_flow_spec=method_flow_spec,
        pipeline_runtime=request.pipeline_runtime,
        input_identity=input_identity,
        compiled_pipeline_plan=compiled_pipeline_plan,
        compiled_graph_plan=compiled_graph_plan,
        execution_mode=request.execution_mode,
        point_prompt=request.point_prompt,
        cv_app_mode=request.cv_app_mode,
        checkpoint=token.checkpoint,
        calibration_source=(json.loads(request.calibration_source_json) if request.calibration_source_json else None),
    )
    frame = _clip_frame_to_roi_shape(frame, request.roi_shape_mask)
    frame.metrics = {**dict(frame.metrics or {}),
                     "cv_result_kind": ("live_preview" if request.live_preview else
                                        "apply" if request.force_save else "explicit_transient"),
                     "cv_save_requested": request.force_save}
    token.checkpoint()
    trace = getattr(runtime_panel, "_pipeline_step_previews", None)
    result = CVApplyWorkerResult(
        request=request,
        frame=frame,
        pipeline_trace=tuple(trace or ()),
        duration_ms=(time.perf_counter() - started) * 1000.0,
    )
    if request.persistence_admission is not None:
        from screen_selector.cv.results.cv_saver import persist_background_cv_bundle
        from screen_selector.cv.methods.core.types import is_problem_status
        if not is_problem_status(frame.normalized_status()):
            prepared = persist_background_cv_bundle(
                frozen=request.persistence_admission, request=request, result=result,
                validate_target=token.checkpoint,
                execution_owner_id=request.owner_id,
                series_kind=request.persistence_admission.series_kind,
            )
            from screen_selector.cv.image_artifacts.reader import ImageArtifactReader
            region_rgba = None
            if prepared.primary_path:
                region_rgba = ImageArtifactReader().rgba(prepared.primary_path)
                region_rgba.setflags(write=False)
            from dataclasses import replace
            prepared = replace(prepared, region_rgba=region_rgba)
            result = replace(result, prepared_bundle=prepared)
    token.checkpoint()
    return result
