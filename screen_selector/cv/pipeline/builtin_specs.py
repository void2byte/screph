"""Canonical built-in linear pipeline specifications.

This module is the single source of truth for built-in pipeline step chains.
User-facing presets and the task catalog may add their own labels and
contracts, but must not copy the executable specification.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Mapping

from screen_selector.cv.app_mode import AppMode

from .models import (
    PipelineSpec,
    StepSpec,
    canonicalize_pipeline_spec,
    pipeline_spec_semantic_digest,
)


BUILTIN_PIPELINE_REGISTRY_ID = "screph.cv.pipeline.builtin"
BUILTIN_PIPELINE_SPEC_VERSION = "1.1.0"

TEXT_OCR_PIPELINE_ID = "cv.pipeline.builtin.text_ocr"
HSV_MASK_CONTOURS_PIPELINE_ID = (
    "cv.pipeline.builtin.hsv_mask_contours"
)
CANNY_CONTOURS_PIPELINE_ID = "cv.pipeline.builtin.canny_contours"
THRESHOLD_COMPONENTS_PIPELINE_ID = (
    "cv.pipeline.builtin.threshold_components"
)
GRABCUT_CONTOURS_PIPELINE_ID = (
    "cv.pipeline.builtin.grabcut_contours"
)
SHAPE_LAYOUT_PIPELINE_ID = "cv.pipeline.builtin.shape_layout"
OMNIPARSER_ELEMENTS_PIPELINE_ID = (
    "cv.pipeline.builtin.omniparser_elements"
)
YOLO_UI_CONTOURS_PIPELINE_ID = (
    "cv.pipeline.builtin.yolo_ui_contours"
)


@dataclass(frozen=True, slots=True)
class BuiltinPipelineStep:
    step_id: str
    step_type: str
    params: Mapping[str, Any]
    enabled: bool = True

    def build(self) -> StepSpec:
        return StepSpec(
            id=self.step_id,
            type=self.step_type,
            enabled=bool(self.enabled),
            params=dict(self.params),
        )


@dataclass(frozen=True, slots=True)
class BuiltinPipelineDefinition:
    native_id: str
    steps: tuple[BuiltinPipelineStep, ...]
    preset_title: str = ""
    spec_version: str = BUILTIN_PIPELINE_SPEC_VERSION

    def build_spec(self) -> PipelineSpec:
        spec = canonicalize_pipeline_spec(
            PipelineSpec(
                cv_mode=AppMode.GENERAL,
                spec_id=_spec_id(self.native_id),
                steps=[item.build() for item in self.steps],
            )
        )
        spec.metadata = {
            "native_pipeline": {
                "registry_id": BUILTIN_PIPELINE_REGISTRY_ID,
                "preset_id": self.native_id,
                "spec_id": spec.spec_id,
                "spec_version": self.spec_version,
                "spec_digest": pipeline_spec_semantic_digest(spec),
            }
        }
        return spec

    def native_ref(self) -> dict[str, str]:
        spec = self.build_spec()
        return dict(spec.metadata["native_pipeline"])


def _step(
    step_id: str,
    step_type: str,
    params: Mapping[str, Any] | None = None,
) -> BuiltinPipelineStep:
    return BuiltinPipelineStep(
        step_id=step_id,
        step_type=step_type,
        params=MappingProxyType(dict(params or {})),
    )


_DEFINITIONS = (
    BuiltinPipelineDefinition(
        native_id=TEXT_OCR_PIPELINE_ID,
        steps=(_step("ocr", "text_ocr"),),
    ),
    BuiltinPipelineDefinition(
        native_id=HSV_MASK_CONTOURS_PIPELINE_ID,
        preset_title="HSV Mask → Morph → Contours",
        steps=(
            _step(
                "hsv_mask",
                "hsv_mask",
                {
                    "h_min": 0,
                    "h_max": 180,
                    "s_min": 0,
                    "s_max": 255,
                    "v_min": 200,
                    "v_max": 255,
                },
            ),
            _step(
                "morph",
                "morph",
                {
                    "open_k": 0,
                    "close_k": 3,
                    "erode_k": 0,
                    "dilate_k": 0,
                },
            ),
            _step(
                "contours",
                "extract_contours",
                {
                    "area_min": 10,
                    "area_max": 999999,
                    "circularity_min": 0.0,
                },
            ),
        ),
    ),
    BuiltinPipelineDefinition(
        native_id=CANNY_CONTOURS_PIPELINE_ID,
        preset_title="Edges → Contours",
        steps=(
            _step(
                "canny",
                "canny",
                {
                    "threshold1": 50,
                    "threshold2": 150,
                    "blur": 3,
                },
            ),
            _step(
                "contours",
                "extract_contours",
                {
                    "area_min": 10,
                    "area_max": 999999,
                    "circularity_min": 0.0,
                },
            ),
        ),
    ),
    BuiltinPipelineDefinition(
        native_id=THRESHOLD_COMPONENTS_PIPELINE_ID,
        steps=(
            _step("threshold", "adaptive_threshold"),
            _step("morph", "morph", {"open_k": 0, "close_k": 0, "erode_k": 0, "dilate_k": 0}),
            _step("components", "connected_components"),
        ),
    ),
    BuiltinPipelineDefinition(
        native_id=GRABCUT_CONTOURS_PIPELINE_ID,
        preset_title="GrabCut → Morph → Contours",
        steps=(
            _step("grabcut", "grabcut", {"iterations": 5}),
            _step(
                "morph",
                "morph",
                {
                    "open_k": 0,
                    "close_k": 3,
                    "erode_k": 0,
                    "dilate_k": 0,
                },
            ),
            _step(
                "contours",
                "extract_contours",
                {
                    "area_min": 10,
                    "area_max": 999999,
                    "circularity_min": 0.0,
                },
            ),
        ),
    ),
    BuiltinPipelineDefinition(
        native_id=SHAPE_LAYOUT_PIPELINE_ID,
        steps=(
            _step("canny", "canny"),
            _step("contours", "extract_contours"),
            _step("shape", "shape_analyze"),
            _step("layout", "line_rect_layout"),
        ),
    ),
    BuiltinPipelineDefinition(
        native_id=OMNIPARSER_ELEMENTS_PIPELINE_ID,
        steps=(_step("omniparser", "omniparser"),),
    ),
    BuiltinPipelineDefinition(
        native_id=YOLO_UI_CONTOURS_PIPELINE_ID,
        preset_title="YOLO UI (classes) → Contours",
        steps=(
            _step(
                "yolo",
                "yolo_seg",
                {
                    "model_path": "yolov8n-seg.pt",
                    "confidence": 0.5,
                    "pick_strategy": "all",
                    "custom_classes": (
                        "button, icon, text field, checkbox, radio button, "
                        "slider, dialog, menu"
                    ),
                },
            ),
            _step(
                "contours",
                "extract_contours",
                {
                    "area_min": 10,
                    "area_max": 999999,
                    "circularity_min": 0.0,
                },
            ),
        ),
    ),
)
_DEFINITION_BY_ID = {
    item.native_id: item
    for item in _DEFINITIONS
}


def builtin_pipeline_definitions() -> tuple[
    BuiltinPipelineDefinition,
    ...,
]:
    return _DEFINITIONS


def get_builtin_pipeline_definition(
    native_id: str,
) -> BuiltinPipelineDefinition:
    normalized = str(native_id or "").strip()
    try:
        return _DEFINITION_BY_ID[normalized]
    except KeyError as exc:
        raise KeyError(
            f"Unknown built-in pipeline specification: {normalized!r}."
        ) from exc


def build_builtin_pipeline_spec(native_id: str) -> PipelineSpec:
    return get_builtin_pipeline_definition(native_id).build_spec()


def builtin_pipeline_native_ref(native_id: str) -> dict[str, str]:
    return get_builtin_pipeline_definition(native_id).native_ref()


def build_builtin_pipeline_presets() -> dict[str, PipelineSpec]:
    return {
        item.preset_title: item.build_spec()
        for item in _DEFINITIONS
        if item.preset_title
    }


def _spec_id(native_id: str) -> str:
    suffix = str(native_id or "").removeprefix(
        "cv.pipeline.builtin."
    )
    return "pipeline-builtin-" + suffix.replace(".", "-").replace("_", "-")


__all__ = [
    "BUILTIN_PIPELINE_REGISTRY_ID",
    "BUILTIN_PIPELINE_SPEC_VERSION",
    "BuiltinPipelineDefinition",
    "BuiltinPipelineStep",
    "CANNY_CONTOURS_PIPELINE_ID",
    "GRABCUT_CONTOURS_PIPELINE_ID",
    "HSV_MASK_CONTOURS_PIPELINE_ID",
    "OMNIPARSER_ELEMENTS_PIPELINE_ID",
    "SHAPE_LAYOUT_PIPELINE_ID",
    "TEXT_OCR_PIPELINE_ID",
    "THRESHOLD_COMPONENTS_PIPELINE_ID",
    "YOLO_UI_CONTOURS_PIPELINE_ID",
    "build_builtin_pipeline_presets",
    "build_builtin_pipeline_spec",
    "builtin_pipeline_definitions",
    "builtin_pipeline_native_ref",
    "get_builtin_pipeline_definition",
]
