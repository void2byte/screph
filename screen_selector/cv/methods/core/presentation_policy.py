"""Unified fail-closed eligibility policy for full-image presentations."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Iterable, Mapping


class CVPresentationSupport(StrEnum):
    NONE = "none"
    EXACT_IMAGE = "exact_image"
    EXACT_MASK = "exact_mask"
    EXACT_CONTOURS = "exact_contours"
    MAPPED_IMAGE = "mapped_image"


class CVPresentationRequirement(StrEnum):
    SELECTION = "selection"
    POINT_PROMPT = "point_prompt"
    REFERENCE = "reference"
    TIMELINE = "timeline"
    CALIBRATION = "calibration"
    EXTERNAL_ASSET = "external_asset"
    SIDE_EFFECT = "side_effect"


@dataclass(frozen=True, slots=True)
class CVPresentationEligibility:
    allowed: bool
    code: str
    message: str
    method_key: str = ""
    step_index: int = -1

    @classmethod
    def allow(cls, method_key="", step_index=-1):
        return cls(True, "presentation_method_allowed", "Method is allowed for exact full-image presentation processing.", method_key, step_index)

    @classmethod
    def reject(cls, code, message, method_key="", step_index=-1):
        return cls(False, code, message, method_key, step_index)


def _kind(port: Any) -> str:
    return str(getattr(getattr(port, "kind", ""), "value", getattr(port, "kind", "")) or "").strip()


def validate_presentation_method(descriptor: Any, *, as_root: bool = False, step_index: int = -1) -> CVPresentationEligibility:
    method_key = str(getattr(descriptor, "step_type", "") or getattr(descriptor, "name", "") or "").strip()
    if descriptor is None or not method_key:
        return CVPresentationEligibility.reject("method_not_registered", "Unknown method is not allowed for presentation processing.", method_key, step_index)
    try:
        support = CVPresentationSupport(getattr(descriptor, "presentation_support", CVPresentationSupport.NONE))
    except ValueError:
        return CVPresentationEligibility.reject("presentation_support_invalid", "Method declares an unknown presentation support capability.", method_key, step_index)
    if support is CVPresentationSupport.NONE:
        return CVPresentationEligibility.reject("method_not_allowed_for_presentation", "Method has no audited presentation capability.", method_key, step_index)
    requirements = tuple(str(getattr(item, "value", item)) for item in getattr(descriptor, "presentation_requirements", ()) or ())
    if requirements:
        return CVPresentationEligibility.reject(
            "presentation_requirement_not_supported",
            "P0 full-image presentation cannot satisfy: " + ", ".join(sorted(requirements)),
            method_key, step_index,
        )
    if bool(getattr(descriptor, "changes_geometry", False)) and support is not CVPresentationSupport.MAPPED_IMAGE:
        return CVPresentationEligibility.reject("presentation_geometry_contract_missing", "Geometry-changing method requires mapped_image support.", method_key, step_index)
    outputs = {_kind(port) for port in getattr(descriptor, "outputs", ())}
    expected = {
        CVPresentationSupport.EXACT_MASK: "mask",
        CVPresentationSupport.EXACT_CONTOURS: "contours",
    }.get(support, "image")
    if expected not in outputs:
        return CVPresentationEligibility.reject("presentation_output_kind_mismatch", f"{support.value} method must expose a typed {expected.upper()} output.", method_key, step_index)
    if as_root:
        required_inputs = [_kind(port) for port in getattr(descriptor, "inputs", ()) if not bool(getattr(port, "optional", False))]
        if required_inputs != ["image"]:
            return CVPresentationEligibility.reject("presentation_root_requires_exact_image", "Root presentation method must require exactly one IMAGE input.", method_key, step_index)
    return CVPresentationEligibility.allow(method_key, step_index)


def validate_presentation_pipeline(descriptors: Iterable[Any]) -> CVPresentationEligibility:
    available = {"image"}
    enabled = tuple(descriptors or ())
    if not enabled:
        return CVPresentationEligibility.reject("presentation_pipeline_empty", "Presentation pipeline has no enabled methods.")
    for index, descriptor in enumerate(enabled):
        decision = validate_presentation_method(descriptor, as_root=index == 0, step_index=index)
        if not decision.allowed:
            return decision
        required = {
            _kind(port) for port in getattr(descriptor, "inputs", ())
            if not bool(getattr(port, "optional", False))
        }
        if not required.issubset(available):
            missing = sorted(required - available)
            return CVPresentationEligibility.reject(
                "presentation_input_kind_unavailable",
                "Typed presentation pipeline input is unavailable: " + ", ".join(missing),
                decision.method_key, index,
            )
        available.update(_kind(port) for port in getattr(descriptor, "outputs", ()))
    return CVPresentationEligibility.allow("pipeline", len(enabled) - 1)


def validate_presentation_method_keys(method_keys: Iterable[str], descriptor_resolver) -> CVPresentationEligibility:
    descriptors = []
    for index, key in enumerate(method_keys):
        descriptor = descriptor_resolver(str(key))
        if descriptor is None:
            return CVPresentationEligibility.reject("method_not_registered", f"Unknown presentation method: {key}", str(key), index)
        descriptors.append(descriptor)
    return validate_presentation_pipeline(descriptors)


def presentation_catalog_decisions(descriptors: Iterable[Any]) -> Mapping[str, CVPresentationEligibility]:
    return {
        str(getattr(item, "step_type", "") or getattr(item, "name", "")): validate_presentation_method(item, as_root=True)
        for item in descriptors
    }
