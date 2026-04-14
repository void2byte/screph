from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

import numpy as np

from .schema import ParamDef
from .types import (
    CVDataKind,
    CVExecutionContext,
    CVExecutionMode,
    CVFrame,
    CVInputPort,
    CVMethodDescriptor,
    CVNodeFamily,
    CVOutputPort,
    CVResult,
    MethodResult,
)


def _family_default_inputs(family: CVNodeFamily | str) -> Tuple[CVInputPort, ...]:
    fam = str(getattr(family, "value", family))
    if fam == CVNodeFamily.MASK_TO_MASK.value:
        return (CVInputPort("mask", CVDataKind.MASK, "Mask"),)
    if fam == CVNodeFamily.MASK_TO_CONTOURS.value:
        return (CVInputPort("mask", CVDataKind.MASK, "Mask"),)
    if fam == CVNodeFamily.PROMPT_SEGMENTATION.value:
        return (
            CVInputPort("image", CVDataKind.IMAGE, "Image"),
            CVInputPort("point", CVDataKind.POINT_PROMPT, "Point prompt", optional=True),
        )
    return (CVInputPort("image", CVDataKind.IMAGE, "Image"),)


def _family_default_outputs(family: CVNodeFamily | str) -> Tuple[CVOutputPort, ...]:
    fam = str(getattr(family, "value", family))
    if fam == CVNodeFamily.IMAGE_TO_MASK.value:
        return (
            CVOutputPort("mask", CVDataKind.MASK, "Mask"),
            CVOutputPort("contours", CVDataKind.CONTOURS, "Contours", optional=True),
            CVOutputPort("preview", CVDataKind.PREVIEW, "Preview", optional=True),
        )
    if fam == CVNodeFamily.IMAGE_TO_CONTOURS.value:
        return (
            CVOutputPort("contours", CVDataKind.CONTOURS, "Contours"),
            CVOutputPort("mask", CVDataKind.MASK, "Mask", optional=True),
            CVOutputPort("preview", CVDataKind.PREVIEW, "Preview", optional=True),
        )
    if fam == CVNodeFamily.IMAGE_TO_DETECTIONS.value:
        return (
            CVOutputPort("detections", CVDataKind.DETECTIONS, "Detections"),
            CVOutputPort("mask", CVDataKind.MASK, "Mask", optional=True),
            CVOutputPort("contours", CVDataKind.CONTOURS, "Contours", optional=True),
            CVOutputPort("preview", CVDataKind.PREVIEW, "Preview", optional=True),
        )
    if fam == CVNodeFamily.IMAGE_TO_ELEMENTS.value:
        return (
            CVOutputPort("elements", CVDataKind.ELEMENTS, "Elements"),
            CVOutputPort("mask", CVDataKind.MASK, "Mask", optional=True),
            CVOutputPort("contours", CVDataKind.CONTOURS, "Contours", optional=True),
            CVOutputPort("preview", CVDataKind.PREVIEW, "Preview", optional=True),
        )
    if fam == CVNodeFamily.IMAGE_TO_TEXT.value:
        return (
            CVOutputPort("text", CVDataKind.TEXT, "Text"),
            CVOutputPort("mask", CVDataKind.MASK, "Mask", optional=True),
            CVOutputPort("contours", CVDataKind.CONTOURS, "Contours", optional=True),
            CVOutputPort("preview", CVDataKind.PREVIEW, "Preview", optional=True),
        )
    if fam == CVNodeFamily.PROMPT_SEGMENTATION.value:
        return (
            CVOutputPort("mask", CVDataKind.MASK, "Mask"),
            CVOutputPort("contours", CVDataKind.CONTOURS, "Contours", optional=True),
            CVOutputPort("preview", CVDataKind.PREVIEW, "Preview", optional=True),
        )
    if fam == CVNodeFamily.MASK_TO_MASK.value:
        return (
            CVOutputPort("mask", CVDataKind.MASK, "Mask"),
            CVOutputPort("contours", CVDataKind.CONTOURS, "Contours", optional=True),
        )
    if fam == CVNodeFamily.MASK_TO_CONTOURS.value:
        return (
            CVOutputPort("contours", CVDataKind.CONTOURS, "Contours"),
            CVOutputPort("mask", CVDataKind.MASK, "Mask", optional=True),
        )
    return ()


class BaseCVMethod:
    """Base class for CV methods and typed CV nodes."""

    name: str = ""
    display_name: str = ""
    step_type: str = ""
    category: str = "general"
    supports_point_prompt: bool = False
    supports_ui: bool = True
    supports_pipeline: bool = True
    pipeline_only: bool = False
    terminal_in_pipeline: bool = False
    pipeline_param_exclude: Tuple[str, ...] = ()
    node_family: CVNodeFamily | str | None = None
    input_ports: Tuple[CVInputPort, ...] = ()
    output_ports: Tuple[CVOutputPort, ...] = ()

    def _supports_image_output_payload(self) -> bool:
        try:
            schema = tuple(self.get_params_schema(None) or ())
        except Exception:
            return False
        names = {str(getattr(param, "name", "") or "").strip() for param in schema}
        return "output_mode" in names or "simple_cut" in names

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return ()

    def get_default_params(self, panel) -> Dict[str, Any]:
        return {}

    def run(
        self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False
    ) -> MethodResult:
        raise NotImplementedError()

    def on_before_run(self, panel) -> None:
        return

    def on_after_run(self, panel, result: MethodResult) -> None:
        return

    def run_safe(
        self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False
    ) -> MethodResult:
        self.on_before_run(panel)
        result = self.run(panel, roi_img, dict(params or {}), force_save=force_save)
        self.on_after_run(panel, result)
        return result

    def run_with_point(
        self,
        panel,
        full_img: np.ndarray,
        point_xy: Tuple[int, int],
        params: Dict[str, Any],
    ) -> MethodResult:
        raise NotImplementedError(
            f"{self.__class__.__name__} does not support point prompt"
        )

    def run_as_step(
        self,
        img: np.ndarray,
        params: Dict[str, Any],
        state: Dict[str, Any],
        *,
        panel=None,
    ) -> CVResult:
        result = self.run(panel, img, dict(params or {}))
        return CVResult.from_method_result(result)

    def get_node_family(self) -> CVNodeFamily | str:
        if self.node_family:
            return self.node_family
        if self.pipeline_only:
            if self.step_type == "extract_contours":
                return CVNodeFamily.MASK_TO_CONTOURS
            return CVNodeFamily.MASK_TO_MASK
        if self.supports_point_prompt:
            return CVNodeFamily.PROMPT_SEGMENTATION
        if self.step_type == "contours_detect":
            return CVNodeFamily.IMAGE_TO_CONTOURS
        if self.step_type == "text_ocr" or self.category == "text":
            return CVNodeFamily.IMAGE_TO_TEXT
        if self.step_type == "omniparser":
            return CVNodeFamily.IMAGE_TO_ELEMENTS
        if self.step_type == "yolo_seg":
            return CVNodeFamily.IMAGE_TO_DETECTIONS
        if self.category in {"edges", "color", "segmentation", "ai", "shapes"}:
            return CVNodeFamily.IMAGE_TO_MASK
        return CVNodeFamily.GENERAL

    def get_input_ports(self) -> Tuple[CVInputPort, ...]:
        if self.input_ports:
            ports = list(self.input_ports)
        else:
            ports = list(_family_default_inputs(self.get_node_family()))
        if self._supports_image_output_payload():
            has_image = any(str(getattr(port.kind, "value", port.kind)) == CVDataKind.IMAGE.value for port in ports)
            if not has_image:
                ports.append(CVInputPort("image", CVDataKind.IMAGE, "Image", optional=True))
        return tuple(ports)

    def get_output_ports(self) -> Tuple[CVOutputPort, ...]:
        if self.output_ports:
            ports = list(self.output_ports)
        else:
            ports = list(_family_default_outputs(self.get_node_family()))
        if self._supports_image_output_payload():
            has_image = any(str(getattr(port.kind, "value", port.kind)) == CVDataKind.IMAGE.value for port in ports)
            if not has_image:
                insert_at = len(ports)
                for index, port in enumerate(ports):
                    if str(getattr(port.kind, "value", port.kind)) == CVDataKind.PREVIEW.value:
                        insert_at = index
                        break
                ports.insert(insert_at, CVOutputPort("image", CVDataKind.IMAGE, "Image", optional=True))
        return tuple(ports)

    def get_descriptor(self) -> CVMethodDescriptor:
        family = self.get_node_family()
        return CVMethodDescriptor(
            name=self.name,
            display_name=self.display_name or self.name,
            step_type=self.step_type,
            category=self.category,
            family=family,
            inputs=self.get_input_ports(),
            outputs=self.get_output_ports(),
            supports_ui=bool(self.supports_ui and not self.pipeline_only),
            supports_pipeline=bool(self.supports_pipeline or self.pipeline_only),
            supports_point_prompt=bool(self.supports_point_prompt),
            pipeline_only=bool(self.pipeline_only),
            terminal_in_pipeline=bool(
                self.terminal_in_pipeline
                or str(getattr(family, "value", family)) == CVNodeFamily.IMAGE_TO_TEXT.value
            ),
        )

    def get_io_signature(self) -> str:
        inputs = ", ".join(port.key for port in self.get_input_ports()) or "none"
        outputs = ", ".join(port.key for port in self.get_output_ports()) or "none"
        return f"{inputs} -> {outputs}"

    def run_node_result(
        self,
        frame: CVFrame,
        params: Dict[str, Any],
        *,
        context: Optional[CVExecutionContext] = None,
    ) -> CVResult:
        ctx = context or CVExecutionContext()
        payload = dict(params or {})

        if ctx.mode == CVExecutionMode.POINT_PROMPT:
            if not self.supports_point_prompt:
                raise NotImplementedError(
                    f"{self.__class__.__name__} does not support point prompt"
                )
            point = frame.get_point_prompt()
            if point is None:
                raise ValueError("Point prompt mode requires frame.prompt['point']")
            full_img = frame.base_image if frame.base_image is not None else frame.working_image
            if full_img is None:
                raise ValueError("Point prompt mode requires input image")
            result = self.run_with_point(ctx.panel, full_img, point.as_tuple(), payload)
            cv_result = CVResult.from_any(result)
            builder = getattr(self, "_build_output_image", None)
            if callable(builder) and cv_result.image is None:
                try:
                    cv_result.image = builder(full_img, cv_result.mask, payload)
                except Exception:
                    pass
            return cv_result

        if ctx.mode == CVExecutionMode.PIPELINE:
            img = frame.working_image
            if img is None:
                return CVResult(metrics={"error": "No input image for pipeline step"})
            result = self.run_as_step(img, payload, frame.to_pipeline_state(), panel=ctx.panel)
            cv_result = CVResult.from_any(result)
            builder = getattr(self, "_build_output_image", None)
            if callable(builder) and cv_result.image is None:
                try:
                    cv_result.image = builder(img, cv_result.mask, payload)
                except Exception:
                    pass
            return cv_result

        img = frame.working_image
        if img is None:
            return CVResult(metrics={"error": "No input image for UI execution"})
        result = self.run_safe(ctx.panel, img, payload, force_save=ctx.force_save)
        cv_result = CVResult.from_any(result)
        builder = getattr(self, "_build_output_image", None)
        if callable(builder) and cv_result.image is None:
            try:
                cv_result.image = builder(img, cv_result.mask, payload)
            except Exception:
                pass
        return cv_result

    def run_node(
        self,
        frame: CVFrame,
        params: Dict[str, Any],
        *,
        context: Optional[CVExecutionContext] = None,
    ) -> CVFrame:
        base_frame = frame.clone()
        if base_frame.base_image is None:
            base_frame.base_image = base_frame.working_image
        result = self.run_node_result(base_frame, params, context=context)
        return base_frame.apply_result(result)

    def get_step_definition(self) -> Optional["StepDefinition"]:
        if not self.step_type:
            return None
        from ...pipeline.registry import StepDefinition as PipelineStepDef

        try:
            schema = self.get_params_schema(None)
        except Exception:
            schema = ()

        try:
            defaults = self.get_default_params(None)
        except Exception:
            defaults = {}

        excluded = {
            str(name or "").strip()
            for name in tuple(getattr(self, "pipeline_param_exclude", ()) or ())
            if str(name or "").strip()
        }
        schema_names = {
            str(getattr(param, "name", "") or "").strip()
            for param in tuple(schema or ())
            if str(getattr(param, "name", "") or "").strip()
        }
        if "output_mode" in schema_names and "simple_cut" in schema_names:
            excluded.add("simple_cut")
        if excluded:
            schema = tuple(
                param
                for param in tuple(schema or ())
                if str(getattr(param, "name", "") or "").strip() not in excluded
            )
            defaults = {
                key: value
                for key, value in dict(defaults or {}).items()
                if str(key or "").strip() not in excluded
            }

        from ...pipeline.registry import Choice as PipelineChoice, ParamDef as PipelineParamDef

        converted_params = []
        for param in schema:
            choices = tuple(
                PipelineChoice(choice.value, choice.label)
                for choice in (param.choices or ())
            )
            converted_params.append(
                PipelineParamDef(
                    name=param.name,
                    label=param.label,
                    kind=param.kind,
                    default=param.default,
                    min_value=param.min_value,
                    max_value=param.max_value,
                    step=param.step,
                    choices=choices,
                )
            )

        return PipelineStepDef(
            type=self.step_type,
            title=self.display_name or self.name,
            params=tuple(converted_params),
            default_params=dict(defaults),
        )
