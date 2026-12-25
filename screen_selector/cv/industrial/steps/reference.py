from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from typing import Any, Dict, Tuple

import cv2
import numpy as np

from vision.cv_algorithms.gui_features import template_match
from vision.cv_algorithms.registration import register_image_2d

from ...methods.core.nodes import (
    ImageToDetectionsMethod,
    ImageToImageStep,
    ImageToMaskMethod,
)
from ...methods.core.schema import Choice, ParamDef
from ...methods.core.schema_helpers import defaults_from_schema
from ...methods.core.types import (
    CVDataKind,
    CVOutputPort,
    CVResult,
    CVResultStatus,
)
from ..runtime_resources import (
    INDUSTRIAL_REGISTRATION_MATERIAL_KEY,
    runtime_resources_from_state,
)
from .value_method import IndustrialValueContext
from ..measurement_values import envelope_from_state, payload_with_decisions


class TemplateMatchStep(ImageToDetectionsMethod):
    name = "_IndustrialTemplateMatch"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Template Match")
    step_type = "template_match"
    category = "industrial"
    pipeline_only = True
    supports_ui = False

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("reference_ref", QCoreApplication.translate("CVParameterLabels", "Reference"), "str", ""),
            ParamDef(
                "method",
                QCoreApplication.translate("CVParameterLabels", "Method"),
                "choice",
                "ccoeff_normed",
                choices=(
                    Choice("ccoeff_normed", QCoreApplication.translate("CVParameterLabels", "CCOEFF")),
                    Choice("ccorr_normed", QCoreApplication.translate("CVParameterLabels", "CCORR")),
                    Choice("sqdiff_normed", QCoreApplication.translate("CVParameterLabels", "SQDIFF")),
                ),
            ),
            ParamDef("threshold", QCoreApplication.translate("CVParameterLabels", "Threshold"), "float", 0.85, 0.0, 1.0, 0.01),
            ParamDef("nms_iou", QCoreApplication.translate("CVParameterLabels", "NMS IoU"), "float", 0.25, 0.0, 1.0, 0.01),
            ParamDef("max_results", QCoreApplication.translate("CVParameterLabels", "Max results"), "int", 20, 1, 500, 1),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(
        self,
        panel,
        roi_img,
        params,
        *,
        force_save: bool = False,
    ) -> CVResult:
        return _reference_missing(self.step_type, params.get("reference_ref"))

    def run_as_step(
        self,
        img: np.ndarray,
        params: Dict[str, Any],
        state: Dict[str, Any],
        *,
        panel=None,
    ) -> CVResult:
        reference, failure = _resolve_reference(self.step_type, params, state)
        if failure is not None:
            return failure
        assert reference is not None
        input_failure = _validate_uint8_image(self.step_type, img, "input")
        if input_failure is not None:
            return input_failure
        reference_failure = _validate_uint8_image(
            self.step_type,
            reference.image,
            "reference",
        )
        if reference_failure is not None:
            return reference_failure
        if (
            reference.image.shape[0] > img.shape[0]
            or reference.image.shape[1] > img.shape[1]
        ):
            return _failure(
                self.step_type,
                (
                    "template_match reference image must fit inside the "
                    "input image."
                ),
                "reference_space_mismatch",
                details={
                    "input_shape": list(img.shape),
                    "reference_shape": list(reference.image.shape),
                },
            )

        method = str(
            params.get("method", "ccoeff_normed") or ""
        ).strip().lower()
        if method not in {"ccoeff_normed", "ccorr_normed", "sqdiff_normed"}:
            return _invalid(
                self.step_type,
                f"Unsupported template_match method: {method!r}.",
            )
        threshold = float(params.get("threshold", 0.85))
        nms_iou = float(params.get("nms_iou", 0.25))
        max_results = int(params.get("max_results", 20))
        if not 0.0 <= threshold <= 1.0:
            return _invalid(
                self.step_type,
                "template_match threshold must be within [0, 1].",
            )
        if not 0.0 <= nms_iou <= 1.0:
            return _invalid(
                self.step_type,
                "template_match nms_iou must be within [0, 1].",
            )
        if max_results < 1:
            return _invalid(
                self.step_type,
                "template_match max_results must be positive.",
            )

        # CCOEFF subtracts each channel's spatial mean. Constant colour
        # templates therefore have a zero denominator even when channels
        # differ. Alpha is ignored by this matching method's BGR kernel.
        template_pixels = (
            reference.image[:, :, :3]
            if reference.image.ndim == 3
            else reference.image
        )
        if method == "ccoeff_normed" and not np.any(
            template_pixels != template_pixels[0, 0]
        ):
            return _invalid(
                self.step_type,
                "template_match ccoeff_normed requires a reference with spatial variation.",
            )

        detections, mask, metrics = template_match(
            img,
            reference.image,
            method=method,
            threshold=threshold,
            scale_min=1.0,
            scale_max=1.0,
            scale_steps=1,
            use_edges=False,
            nms_iou=nms_iou,
            top_k=max_results,
        )
        matches = []
        for index, item in enumerate(detections):
            match = dict(item)
            match.update(
                {
                    "match_id": f"template_match_{index + 1:03d}",
                    "reference_ref": reference.source_ref,
                    "reference_hash": reference.content_hash,
                    "space": "current_px",
                }
            )
            matches.append(match)
        industrial = _industrial_payload(state)
        industrial["template_matches"] = matches
        industrial["template_match"] = {
            "reference_ref": reference.source_ref,
            "reference_hash": reference.content_hash,
            "best_score": float(metrics.get("best_score", 0.0)),
            "match_count": len(matches),
        }
        return CVResult(
            mask=mask,
            detections=matches,
            data={"industrial": industrial},
            metrics={
                "industrial.template_match.reference_ref": (
                    reference.source_ref
                ),
                "industrial.template_match.best_score": float(
                    metrics.get("best_score", 0.0)
                ),
                "industrial.template_match.match_count": len(matches),
            },
            status=CVResultStatus.OK if matches else CVResultStatus.OK_EMPTY,
        )


class ReferenceDiffStep(IndustrialValueContext, ImageToMaskMethod):
    name = "_IndustrialReferenceDiff"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Reference Diff")
    step_type = "reference_diff"
    category = "industrial"
    pipeline_only = True
    supports_ui = False
    output_ports = (
        *ImageToMaskMethod.output_ports,
        CVOutputPort("values", CVDataKind.VALUES, "Decision"),
    )

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("reference_ref", QCoreApplication.translate("CVParameterLabels", "Reference"), "str", ""),
            ParamDef(
                "alignment",
                QCoreApplication.translate("CVParameterLabels", "Alignment"),
                "choice",
                "none",
                choices=(
                    Choice("none", QCoreApplication.translate("CVParameterLabels", "None")),
                    Choice("translation_only", QCoreApplication.translate("CVParameterLabels", "Translation only")),
                ),
            ),
            ParamDef("diff_threshold", QCoreApplication.translate("CVParameterLabels", "Diff threshold"), "int", 24, 0, 255, 1),
            ParamDef(
                "max_changed_area_px2",
                QCoreApplication.translate("CVParameterLabels", "Max changed area"),
                "int",
                0,
                0,
                1000000000,
                1,
                suffix=QCoreApplication.translate("CVParameterLabels", " px2"),
            ),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(
        self,
        panel,
        roi_img,
        params,
        *,
        force_save: bool = False,
    ) -> CVResult:
        return _reference_missing(self.step_type, params.get("reference_ref"))

    def run_as_step(
        self,
        img: np.ndarray,
        params: Dict[str, Any],
        state: Dict[str, Any],
        *,
        panel=None,
    ) -> CVResult:
        reference, failure = _resolve_reference(self.step_type, params, state)
        if failure is not None:
            return failure
        assert reference is not None
        input_failure = _validate_uint8_image(self.step_type, img, "input")
        if input_failure is not None:
            return input_failure
        reference_failure = _validate_uint8_image(
            self.step_type,
            reference.image,
            "reference",
        )
        if reference_failure is not None:
            return reference_failure
        if reference.image.shape[:2] != img.shape[:2]:
            return _failure(
                self.step_type,
                "reference_diff input and reference image sizes must match.",
                "reference_space_mismatch",
                details={
                    "input_shape": list(img.shape),
                    "reference_shape": list(reference.image.shape),
                },
            )

        alignment = str(params.get("alignment", "none") or "").strip().lower()
        if alignment not in {"none", "translation_only"}:
            return _invalid(
                self.step_type,
                f"Unsupported reference_diff alignment: {alignment!r}.",
            )
        diff_threshold = int(params.get("diff_threshold", 24))
        max_changed_area = int(params.get("max_changed_area_px2", 0))
        if not 0 <= diff_threshold <= 255:
            return _invalid(
                self.step_type,
                "reference_diff diff_threshold must be within [0, 255].",
            )
        if max_changed_area < 0:
            return _invalid(
                self.step_type,
                "reference_diff max_changed_area_px2 must be non-negative.",
            )

        current_gray = _grayscale(img)
        reference_gray = _grayscale(reference.image)
        shift_x = 0.0
        shift_y = 0.0
        alignment_response = 1.0
        aligned_reference = reference_gray
        if alignment == "translation_only":
            shift, alignment_response = cv2.phaseCorrelate(
                reference_gray.astype(np.float32),
                current_gray.astype(np.float32),
            )
            shift_x, shift_y = float(shift[0]), float(shift[1])
            aligned_reference = cv2.warpAffine(
                reference_gray,
                np.asarray(
                    [[1.0, 0.0, shift_x], [0.0, 1.0, shift_y]],
                    dtype=np.float64,
                ),
                (int(current_gray.shape[1]), int(current_gray.shape[0])),
                flags=cv2.INTER_NEAREST,
                borderMode=cv2.BORDER_CONSTANT,
                borderValue=0,
            )

        absolute_diff = cv2.absdiff(current_gray, aligned_reference)
        mask = (absolute_diff >= diff_threshold).astype(np.uint8) * 255
        industrial = _industrial_payload(state)
        registration = dict(industrial.get("registration", {}) or {})
        registration_overlap_applied = False
        if (
            alignment == "none"
            and registration.get("mask_role")
            == "registration_valid_overlap"
        ):
            overlap_mask = state.get("mask")
            if (
                not isinstance(overlap_mask, np.ndarray)
                or overlap_mask.shape[:2] != mask.shape[:2]
            ):
                return _failure(
                    self.step_type,
                    "reference_diff registration overlap mask is missing or stale.",
                    "registration_overlap_missing",
                    details={
                        "reference_ref": reference.source_ref,
                        "mask_role": registration.get("mask_role"),
                    },
                )
            mask = cv2.bitwise_and(
                mask,
                (np.asarray(overlap_mask) > 0).astype(np.uint8) * 255,
            )
            registration_overlap_applied = True
        changed_area = int(np.count_nonzero(mask))
        changed_bbox = _changed_bbox(mask)
        contours, _hierarchy = cv2.findContours(
            mask,
            cv2.RETR_EXTERNAL,
            cv2.CHAIN_APPROX_SIMPLE,
        )
        passed = changed_area <= max_changed_area
        decision = {
            "decision_id": "reference_diff_001",
            "kind": "reference_diff",
            "passed": passed,
            "actual": changed_area,
            "maximum": max_changed_area,
            "unit": "px2",
            "reference_ref": reference.source_ref,
        }
        reference_diff = {
            "reference_ref": reference.source_ref,
            "reference_hash": reference.content_hash,
            "alignment": alignment,
            "alignment_shift": {"x": shift_x, "y": shift_y},
            "alignment_response": float(alignment_response),
            "diff_threshold": diff_threshold,
            "changed_area_px2": changed_area,
            "changed_ratio": float(changed_area / max(mask.size, 1)),
            "changed_component_count": len(contours),
            "changed_bbox": changed_bbox,
            "max_changed_area_px2": max_changed_area,
            "passed": passed,
        }
        industrial["reference_diff"] = reference_diff
        if registration_overlap_applied:
            reference_diff["registration_overlap_applied"] = True
            reference_diff["registration_transform"] = registration.get(
                "frame_transform_2d"
            )
        decisions = list(industrial.get("decisions", []) or [])
        decisions.append(decision)
        industrial["decisions"] = decisions
        envelope = envelope_from_state(state, self.step_type)
        decision["decision_id"] = f"{envelope['producer']['step_id'] or self.step_type}:reference_diff:0"
        values = payload_with_decisions(envelope, [{
            "decision_id": decision["decision_id"], "kind": "reference_diff", "measurement_id": "",
            "quantity": "changed_area", "unit": "px2", "value": changed_area, "passed": passed,
            "spec": {"maximum": max_changed_area, "reference_ref": reference.source_ref,
                     "reference_hash": reference.content_hash, "diff_threshold": diff_threshold},
        }])
        return CVResult(
            values=values,
            mask=mask,
            contours=contours,
            data={"industrial": industrial},
            metrics={
                "industrial.reference_diff.reference_ref": (
                    reference.source_ref
                ),
                "industrial.reference_diff.changed_area_px2": changed_area,
                "industrial.reference_diff.changed_component_count": len(
                    contours
                ),
                "industrial.reference_diff.passed": passed,
            },
            status=CVResultStatus.OK,
        )


class AlignReferenceEccStep(ImageToImageStep):
    name = "_IndustrialAlignReferenceEcc"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Align Reference (ECC)")
    step_type = "align_reference_ecc"
    category = "industrial"
    pipeline_only = True
    supports_ui = False
    supports_headless = True
    presentation_support = "none"
    output_ports = (
        CVOutputPort("image", CVDataKind.IMAGE, "Aligned current"),
        CVOutputPort(
            "valid_overlap",
            CVDataKind.MASK,
            "Valid overlap",
        ),
        CVOutputPort(
            "transform",
            CVDataKind.TRANSFORM_2D,
            "Source to reference transform",
        ),
    )

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("reference_ref", QCoreApplication.translate("CVParameterLabels", "Reference"), "str", ""),
            ParamDef(
                "motion_model",
                QCoreApplication.translate("CVParameterLabels", "Motion model"),
                "choice",
                "translation",
                choices=(
                    Choice("translation", QCoreApplication.translate("CVParameterLabels", "Translation")),
                    Choice("euclidean", QCoreApplication.translate("CVParameterLabels", "Euclidean")),
                    Choice("affine", QCoreApplication.translate("CVParameterLabels", "Affine")),
                ),
            ),
            ParamDef(
                "initializer",
                QCoreApplication.translate("CVParameterLabels", "Initializer"),
                "choice",
                "phase_translation",
                choices=(
                    Choice("phase_translation", QCoreApplication.translate("CVParameterLabels", "Phase translation")),
                    Choice("identity", QCoreApplication.translate("CVParameterLabels", "Identity")),
                ),
            ),
            ParamDef("max_iterations", QCoreApplication.translate("CVParameterLabels", "Max iterations"), "int", 200, 1, 2000, 1),
            ParamDef("epsilon", QCoreApplication.translate("CVParameterLabels", "Epsilon"), "float", 1e-6, 1e-9, 0.1, 1e-9, decimals=9),
            ParamDef(
                "min_correlation", QCoreApplication.translate("CVParameterLabels", "Min correlation"), "float", 0.7, 0.0, 1.0, 0.01
            ),
            ParamDef(
                "min_overlap_ratio", QCoreApplication.translate("CVParameterLabels", "Min overlap"), "float", 0.7, 0.01, 1.0, 0.01
            ),
            ParamDef("min_texture_std", QCoreApplication.translate("CVParameterLabels", "Min texture std"), "float", 2.0, 0.0, 255.0, 0.1),
            ParamDef(
                "max_translation_px", QCoreApplication.translate("CVParameterLabels", "Max translation"), "float", 64.0, 0.01, 100000.0, 0.01
            ),
            ParamDef(
                "max_rotation_deg", QCoreApplication.translate("CVParameterLabels", "Max rotation"), "float", 10.0, 0.01, 180.0, 0.01
            ),
            ParamDef(
                "max_scale_deviation", QCoreApplication.translate("CVParameterLabels", "Max scale deviation"), "float", 0.15, 0.0, 10.0, 0.01
            ),
            ParamDef("max_shear", QCoreApplication.translate("CVParameterLabels", "Max shear"), "float", 0.15, 0.0, 10.0, 0.01),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(
        self,
        panel,
        roi_img,
        params,
        *,
        force_save: bool = False,
    ) -> CVResult:
        return _reference_missing(self.step_type, params.get("reference_ref"))

    def run_as_step(
        self,
        img: np.ndarray,
        params: Dict[str, Any],
        state: Dict[str, Any],
        *,
        panel=None,
    ) -> CVResult:
        reference, failure = _resolve_reference(self.step_type, params, state)
        if failure is not None:
            return failure
        assert reference is not None
        input_failure = _validate_registration_image(self.step_type, img, "input")
        if input_failure is not None:
            return input_failure
        reference_failure = _validate_registration_image(
            self.step_type, reference.image, "reference"
        )
        if reference_failure is not None:
            return reference_failure

        industrial = _industrial_payload(state)
        source_identity = dict(industrial.get("source", {}) or {})
        source_frame_ref = (
            source_identity
            if source_identity
            else str(industrial.get("action_id") or "industrial_current")
        )
        result = register_image_2d(
            img,
            reference.image,
            model=str(params.get("motion_model", "translation")),
            initializer=str(params.get("initializer", "phase_translation")),
            max_iterations=int(params.get("max_iterations", 200)),
            epsilon=float(params.get("epsilon", 1e-6)),
            shape_policy="strict",
            interpolation="linear",
            border_policy="constant",
            min_correlation=float(params.get("min_correlation", 0.7)),
            min_overlap_ratio=float(params.get("min_overlap_ratio", 0.7)),
            min_texture_std=float(params.get("min_texture_std", 2.0)),
            max_translation_px=float(params.get("max_translation_px", 64.0)),
            max_rotation_deg=float(params.get("max_rotation_deg", 10.0)),
            max_scale_deviation=float(params.get("max_scale_deviation", 0.15)),
            max_shear=float(params.get("max_shear", 0.15)),
            source_space="industrial_current_px",
            target_space="industrial_reference_px",
            source_frame_ref=source_frame_ref,
            target_frame_ref={
                "source_ref": reference.source_ref,
                "content_hash": reference.content_hash,
            },
        )
        transform_data = result.transform.to_data()
        registration = {
            "status": "accepted" if result.valid else "rejected",
            "reference_ref": reference.source_ref,
            "reference_hash": reference.content_hash,
            "frame_transform_2d": transform_data,
            "motion_model": str(params.get("motion_model", "translation")),
            "initializer": str(params.get("initializer", "phase_translation")),
            "correlation": result.correlation,
            "overlap_ratio": result.overlap_ratio,
            "residual": dict(result.residual_summary),
            "mask_role": "registration_valid_overlap",
            "source_size": list(result.transform.source_size),
            "target_size": list(result.transform.target_size),
            "transformed_source_polygon": [
                [float(x), float(y)]
                for x, y in result.transformed_source_polygon
            ],
            "issue_code": result.issue_code,
            "issue_message": result.issue_message,
            "effective_params": {
                key: params.get(key)
                for key in (
                    "motion_model",
                    "initializer",
                    "max_iterations",
                    "epsilon",
                    "min_correlation",
                    "min_overlap_ratio",
                    "min_texture_std",
                    "max_translation_px",
                    "max_rotation_deg",
                    "max_scale_deviation",
                    "max_shear",
                )
            },
        }
        industrial["registration"] = registration
        metrics = {
            "industrial.align_reference_ecc.reference_ref": reference.source_ref,
            "industrial.align_reference_ecc.reference_hash": reference.content_hash,
            "industrial.align_reference_ecc.valid": result.valid,
            "industrial.align_reference_ecc.correlation": result.correlation,
            "industrial.align_reference_ecc.overlap_ratio": result.overlap_ratio,
            "industrial.align_reference_ecc.residual_mean_abs": dict(
                result.residual_summary
            ).get("mean_abs"),
            "industrial.align_reference_ecc.issue_code": result.issue_code,
        }
        if not result.valid:
            return CVResult.failure(
                result.issue_message or "ECC registration was rejected.",
                status=CVResultStatus.USER_CONFIG_ERROR,
                code=result.issue_code or "registration_non_converged",
                source=self.step_type,
                details={
                    "reference_ref": reference.source_ref,
                    "reference_hash": reference.content_hash,
                    "frame_transform_2d": transform_data,
                },
                metrics=metrics,
                data={
                    "frame_transform_2d": transform_data,
                    "industrial": industrial,
                },
            )
        assert result.aligned_image is not None
        assert result.valid_overlap_mask is not None
        return CVResult(
            image=result.aligned_image,
            mask=result.valid_overlap_mask,
            data={
                "frame_transform_2d": transform_data,
                "industrial": industrial,
                # Runtime-only accepted material. The runner lifts it into its
                # evidence channel; it is deliberately stripped from run.json.
                INDUSTRIAL_REGISTRATION_MATERIAL_KEY: {
                    "aligned_image": result.aligned_image,
                    "valid_overlap_mask": result.valid_overlap_mask,
                },
            },
            metrics=metrics,
            status=CVResultStatus.OK,
        )


def _resolve_reference(step_type: str, params: dict, state: dict):
    reference_ref = str(params.get("reference_ref") or "").strip()
    if not reference_ref:
        return None, _reference_missing(step_type, reference_ref)
    resources = runtime_resources_from_state(state)
    reference = resources.get(reference_ref) if resources is not None else None
    if reference is None:
        return None, _reference_missing(step_type, reference_ref)
    return reference, None


def _reference_missing(step_type: str, reference_ref: Any) -> CVResult:
    normalized_ref = str(reference_ref or "").strip()
    message = (
        f"{step_type} could not resolve reference_ref {normalized_ref!r}."
        if normalized_ref
        else f"{step_type} requires reference_ref."
    )
    return _failure(
        step_type,
        message,
        "reference_missing",
        details={"reference_ref": normalized_ref},
    )


def _validate_uint8_image(
    step_type: str,
    image: Any,
    role: str,
) -> CVResult | None:
    if (
        not isinstance(image, np.ndarray)
        or image.size == 0
        or image.ndim not in {2, 3}
    ):
        return _invalid(
            step_type,
            f"{step_type} requires a non-empty {role} image.",
        )
    if image.ndim == 3 and image.shape[2] not in {3, 4}:
        return _invalid(
            step_type,
            (
                f"{step_type} {role} image must have one, three, or four "
                "channels."
            ),
        )
    if image.dtype != np.uint8:
        return _invalid(
            step_type,
            f"{step_type} requires a uint8 {role} image.",
        )
    return None


def _validate_registration_image(
    step_type: str,
    image: Any,
    role: str,
) -> CVResult | None:
    failure = _validate_uint8_image(step_type, image, role)
    if failure is not None:
        return failure
    if isinstance(image, np.ndarray) and image.ndim == 3 and image.shape[2] != 3:
        return _invalid(
            step_type,
            f"{step_type} {role} image must be grayscale or BGR.",
        )
    return None


def _grayscale(image: np.ndarray) -> np.ndarray:
    if image.ndim == 2:
        return image
    if image.shape[2] == 4:
        return cv2.cvtColor(image, cv2.COLOR_BGRA2GRAY)
    return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)


def _changed_bbox(mask: np.ndarray) -> dict[str, int] | None:
    points = cv2.findNonZero(mask)
    if points is None:
        return None
    x, y, width, height = cv2.boundingRect(points)
    return {
        "x": int(x),
        "y": int(y),
        "width": int(width),
        "height": int(height),
    }


def _industrial_payload(state: Dict[str, Any]) -> dict[str, Any]:
    data = dict(state.get("data", {}) or {})
    return dict(data.get("industrial", {}) or {})


def _invalid(step_type: str, message: str) -> CVResult:
    return _failure(step_type, message, "invalid_action_contract")


def _failure(
    step_type: str,
    message: str,
    code: str,
    *,
    details: dict[str, Any] | None = None,
) -> CVResult:
    return CVResult.failure(
        message,
        status=CVResultStatus.USER_CONFIG_ERROR,
        code=code,
        source=step_type,
        details=dict(details or {}),
    )
