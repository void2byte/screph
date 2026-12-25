from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

import numpy as np

from .schema import ParamDef, StepDefinition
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
    CVResultStatus,
)
from .contracts import (
    CVSpatialBehavior,
    CVSpatialEffect,
    CVSpatialInputRequirement,
)
from .presentation_policy import CVPresentationSupport
from .operation_discovery import operation_discovery


def _family_default_inputs(family: CVNodeFamily | str) -> Tuple[CVInputPort, ...]:
    fam = str(getattr(family, "value", family))
    if fam == CVNodeFamily.MASK_TO_MASK.value:
        return (CVInputPort("mask", CVDataKind.MASK, "Mask"),)
    if fam == CVNodeFamily.MASK_TO_CONTOURS.value:
        return (CVInputPort("mask", CVDataKind.MASK, "Mask"),)
    if fam == CVNodeFamily.PROMPT_SEGMENTATION.value:
        return (
            CVInputPort("image", CVDataKind.IMAGE, "Image"),
            CVInputPort(
                "point", CVDataKind.POINT_PROMPT, "Point prompt", optional=True
            ),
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
    if fam == CVNodeFamily.IMAGE_TO_IMAGE.value:
        return (
            CVOutputPort("image", CVDataKind.IMAGE, "Image"),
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
    dev_only: bool = False
    dev_feature_env: str = ""
    changes_geometry: bool = False
    supports_headless: bool = False
    has_instance_ports: bool = False
    replace_derived_payloads: bool = False
    pipeline_param_exclude: Tuple[str, ...] = ()
    node_family: CVNodeFamily | str | None = None
    input_ports: Tuple[CVInputPort, ...] = ()
    output_ports: Tuple[CVOutputPort, ...] = ()
    presentation_support: CVPresentationSupport | str = CVPresentationSupport.NONE
    presentation_requirements: Tuple[str, ...] = ()
    settings_dependency_keys: Tuple[str, ...] = ()
    resource_requirements: Tuple[str, ...] = ()
    seed_requirement: str = ""
    spatial_effect: CVSpatialEffect | str = CVSpatialEffect.PRESERVE_MAPPING
    spatial_input_requirements: Tuple[CVSpatialInputRequirement, ...] = ()

    def _supports_image_output_payload(self) -> bool:
        try:
            schema = tuple(self.get_params_schema(None) or ())
        except Exception:
            return False
        names = {str(getattr(param, "name", "") or "").strip() for param in schema}
        return "output_mode" in names

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return ()

    def get_default_params(self, panel) -> Dict[str, Any]:
        return {}

    def get_authoring_defaults(self, panel, *, cv_mode, explicit_params=None) -> Dict[str, Any]:
        """Seed a new operation; never use preferences to rewrite an authored one."""
        return {**self.get_default_params(None), **dict(explicit_params or {})}

    def remember_authoring_params(self, panel, params: Dict[str, Any], *, cv_mode) -> None:
        """Record explicitly committed preferences, when this method owns any."""

    def validate_params(self, params: Dict[str, Any]) -> None:
        """Raise ValueError for an invalid authored contract without doing I/O.

        Methods with relational or semantic constraints override this hook.
        Execution must still validate its actual inputs and parameters.
        """

    def run(
        self,
        panel,
        roi_img: np.ndarray,
        params: Dict[str, Any],
        *,
        force_save: bool = False,
    ) -> CVResult:
        raise NotImplementedError()

    def on_before_run(self, panel) -> None:
        return

    def on_after_run(self, panel, result: CVResult) -> None:
        return

    def run_safe(
        self,
        panel,
        roi_img: np.ndarray,
        params: Dict[str, Any],
        *,
        force_save: bool = False,
    ) -> CVResult:
        self.on_before_run(panel)
        result = self.run(panel, roi_img, dict(params or {}), force_save=force_save)
        self.on_after_run(panel, result)
        return result

    def run_with_point(
        self,
        panel,
        current_img: np.ndarray,
        point_xy: Tuple[int, int],
        params: Dict[str, Any],
    ) -> CVResult:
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
        return CVResult.from_any(result)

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
            has_image = any(
                str(getattr(port.kind, "value", port.kind)) == CVDataKind.IMAGE.value
                for port in ports
            )
            if not has_image:
                ports.append(
                    CVInputPort("image", CVDataKind.IMAGE, "Image", optional=True)
                )
        return tuple(ports)

    def get_output_ports(self) -> Tuple[CVOutputPort, ...]:
        if self.output_ports:
            ports = list(self.output_ports)
        else:
            ports = list(_family_default_outputs(self.get_node_family()))
        if self._supports_image_output_payload():
            has_image = any(
                str(getattr(port.kind, "value", port.kind)) == CVDataKind.IMAGE.value
                for port in ports
            )
            if not has_image:
                insert_at = len(ports)
                for index, port in enumerate(ports):
                    if (
                        str(getattr(port.kind, "value", port.kind))
                        == CVDataKind.PREVIEW.value
                    ):
                        insert_at = index
                        break
                ports.insert(
                    insert_at,
                    CVOutputPort("image", CVDataKind.IMAGE, "Image", optional=True),
                )
        return tuple(ports)

    def get_spatial_behavior(self) -> CVSpatialBehavior:
        spatial_effect = CVSpatialEffect(
            str(
                getattr(self.spatial_effect, "value", self.spatial_effect)
                or CVSpatialEffect.PRESERVE_MAPPING.value
            )
        )
        if (
            bool(self.changes_geometry)
            and spatial_effect is CVSpatialEffect.PRESERVE_MAPPING
        ):
            spatial_effect = CVSpatialEffect.GEOMETRY_TRANSFORM
        return CVSpatialBehavior(
            effect=spatial_effect,
            requirements=tuple(self.spatial_input_requirements),
        )

    def get_descriptor(self) -> CVMethodDescriptor:
        family = self.get_node_family()
        spatial_behavior = self.get_spatial_behavior()
        return CVMethodDescriptor(
            name=self.name,
            display_name=self.display_name or self.name,
            step_type=self.step_type,
            category=self.category,
            discovery=operation_discovery(self.step_type),
            family=family,
            inputs=self.get_input_ports(),
            outputs=self.get_output_ports(),
            supports_ui=bool(self.supports_ui and not self.pipeline_only),
            supports_pipeline=bool(self.supports_pipeline or self.pipeline_only),
            supports_point_prompt=bool(self.supports_point_prompt),
            pipeline_only=bool(self.pipeline_only),
            terminal_in_pipeline=bool(
                self.terminal_in_pipeline
                or str(getattr(family, "value", family))
                == CVNodeFamily.IMAGE_TO_TEXT.value
            ),
            changes_geometry=spatial_behavior.changes_geometry,
            supports_headless=bool(self.supports_headless),
            replace_derived_payloads=bool(self.replace_derived_payloads),
            presentation_support=CVPresentationSupport(self.presentation_support),
            presentation_requirements=tuple(
                str(getattr(item, "value", item))
                for item in self.presentation_requirements
            ),
            settings_dependency_keys=tuple(self.settings_dependency_keys),
            resource_requirements=tuple(self.resource_requirements),
            seed_requirement=str(self.seed_requirement or ""),
            spatial_behavior=spatial_behavior,
        )

    def get_io_signature(self) -> str:
        inputs = ", ".join(port.key for port in self.get_input_ports()) or "none"
        outputs = ", ".join(port.key for port in self.get_output_ports()) or "none"
        return f"{inputs} -> {outputs}"

    def resolve_descriptor(self, params: Dict[str, Any]) -> CVMethodDescriptor:
        """Resolve instance ports from authored parameters, never serialized ports."""
        return self.get_descriptor()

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
            point, prompt_metrics = frame.resolve_point_prompt_for_current()
            current_img = frame.working_image
            if current_img is None:
                raise ValueError("Point prompt mode requires input image")
            if not bool(prompt_metrics.get("prompt_valid", False)):
                message = "Point prompt is outside the current working image."
                return CVResult.failure(
                    message,
                    status=CVResultStatus.USER_CONFIG_ERROR,
                    code="point_prompt_outside_current_image",
                    source=self.step_type or self.name,
                    metrics={**prompt_metrics, "error": message},
                )
            height, width = current_img.shape[:2]
            result = self.run_with_point(
                ctx.panel,
                current_img,
                point.as_clamped_tuple(width, height),
                payload,
            )
            cv_result = CVResult.from_any(result)
            cv_result.metrics.update(prompt_metrics)
            builder = getattr(self, "_build_output_image", None)
            if callable(builder) and cv_result.image is None:
                try:
                    cv_result.image = builder(current_img, cv_result.mask, payload)
                except Exception:
                    pass
            return cv_result

        if ctx.mode == CVExecutionMode.PIPELINE:
            img = frame.working_image
            if img is None:
                message = "No input image for pipeline step"
                return CVResult.failure(
                    message,
                    status=CVResultStatus.USER_CONFIG_ERROR,
                    code="no_input_image",
                    source=self.step_type or self.name,
                )
            result = self.run_as_step(
                img, payload, frame.to_pipeline_state(), panel=ctx.panel
            )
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
            message = "No input image for UI execution"
            return CVResult.failure(
                message,
                status=CVResultStatus.USER_CONFIG_ERROR,
                code="no_input_image",
                source=self.step_type or self.name,
            )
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
        schema = tuple(self.get_params_schema(None) or ())
        defaults = dict(self.get_default_params(None) or {})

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

        spatial_behavior = self.get_spatial_behavior()
        return StepDefinition(
            type=self.step_type,
            title=self.display_name or self.name,
            params=tuple(schema),
            default_params=dict(defaults),
            changes_geometry=spatial_behavior.changes_geometry,
        )
