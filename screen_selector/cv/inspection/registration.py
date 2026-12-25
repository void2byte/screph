"""Read-only reports reconstructed from persisted Industrial ECC evidence.

This module intentionally has no dependency on OpenCV or the registration
kernel: opening evidence must never run ECC again.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from screen_selector.cv.artifacts_2d import FrameTransform2D

from .contracts import (
    InspectionCapability,
    InspectionPluginDescriptor,
    InspectionReport,
    InspectionRequest,
)


REGISTRATION_EVIDENCE_PLUGIN_ID = "industrial.registration"
REGISTRATION_EVIDENCE_SCHEMA = "industrial-registration-evidence.v1"
REGISTRATION_COMPARISON_VIEWS = (
    "side_by_side",
    "wipe",
    "blend",
    "checkerboard",
    "flicker",
    "signed_diff",
    "absolute_diff",
    "valid_overlap",
)


def registration_evidence_descriptor() -> InspectionPluginDescriptor:
    return InspectionPluginDescriptor(
        plugin_id=REGISTRATION_EVIDENCE_PLUGIN_ID,
        label="Industrial registration evidence",
        capabilities=(
            InspectionCapability.REGISTRATION,
            InspectionCapability.COMPARISON,
            InspectionCapability.PROVENANCE,
        ),
    )


class RegistrationEvidenceInspector:
    def __init__(self, evidence_provider: Callable[[str], Mapping[str, Any] | None]):
        if not callable(evidence_provider):
            raise TypeError("evidence_provider must be callable")
        self._evidence_provider = evidence_provider

    def __call__(self, request: InspectionRequest) -> InspectionReport:
        supplied = self._evidence_provider(request.presentation_id)
        presentation_status = (
            str(supplied.get("_presentation_status") or "")
            if isinstance(supplied, Mapping)
            else ""
        )
        if presentation_status and presentation_status != "ready":
            return InspectionReport(
                plugin_id=REGISTRATION_EVIDENCE_PLUGIN_ID,
                presentation_id=request.presentation_id,
                summary={"status": presentation_status, "available_views": []},
                diagnostics=(
                    {
                        "code": f"registration_evidence_{presentation_status}",
                        "severity": "error",
                    },
                ),
            )
        if isinstance(supplied, Mapping) and not _revisions_match(
            supplied, request
        ):
            return InspectionReport(
                plugin_id=REGISTRATION_EVIDENCE_PLUGIN_ID,
                presentation_id=request.presentation_id,
                summary={"status": "stale", "available_views": []},
                diagnostics=(
                    {
                        "code": "registration_evidence_revision_stale",
                        "severity": "error",
                    },
                ),
            )
        payload = _evidence_payload(supplied)
        if not payload:
            return InspectionReport(
                plugin_id=REGISTRATION_EVIDENCE_PLUGIN_ID,
                presentation_id=request.presentation_id,
                summary={"status": "unavailable", "available_views": []},
                diagnostics=(
                    {
                        "code": "registration_evidence_unavailable",
                        "severity": "error",
                    },
                ),
            )

        diagnostics = _mapping_items(payload.get("diagnostics"))
        transform_payload = payload.get("frame_transform_2d")
        transform: FrameTransform2D | None = None
        try:
            transform = FrameTransform2D.from_data(transform_payload)
        except (TypeError, ValueError) as exc:
            diagnostics.append(
                {
                    "code": "registration_transform_invalid",
                    "severity": "error",
                    "message": str(exc),
                }
            )

        accepted = bool(
            transform is not None
            and transform.valid
            and str(payload.get("status") or "").lower() == "accepted"
        )
        material_status = _mapping_dict(payload.get("material_status"))
        aligned_available = bool(material_status.get("aligned_available"))
        reference_available = bool(material_status.get("reference_available"))
        available_views = ["side_by_side"] if reference_available else []
        if accepted and aligned_available and reference_available:
            available_views = list(REGISTRATION_COMPARISON_VIEWS)
        elif accepted and not aligned_available:
            diagnostics.append(
                {
                    "code": "registration_aligned_artifact_unavailable",
                    "severity": "error",
                }
            )
        issue_code = str(payload.get("issue_code") or "").strip()
        if issue_code:
            diagnostics.append(
                {
                    "code": issue_code,
                    "severity": "error" if not accepted else "warning",
                    "message": str(payload.get("issue_message") or ""),
                }
            )

        transform_data = transform.to_data() if transform is not None else {}
        effective_params = _mapping_dict(payload.get("effective_params"))
        summary = {
            "schema_version": REGISTRATION_EVIDENCE_SCHEMA,
            "status": "accepted" if accepted else "rejected",
            "transform_valid": bool(transform is not None and transform.valid),
            "model": str(payload.get("motion_model") or transform_data.get("model") or ""),
            "direction": str(transform_data.get("direction") or ""),
            "source_space": str(transform_data.get("source_space") or ""),
            "target_space": str(transform_data.get("target_space") or ""),
            "matrix": transform_data.get("matrix", []),
            "correlation": payload.get("correlation"),
            "overlap_ratio": payload.get("overlap_ratio"),
            "residual": _mapping_dict(payload.get("residual")),
            "initializer": str(payload.get("initializer") or ""),
            "transform_bounds": {
                key: value
                for key, value in effective_params.items()
                if key.startswith("max_") or key.startswith("min_")
            },
            "mask_role": str(payload.get("mask_role") or ""),
            "available_views": available_views,
            "disabled_views": [
                view for view in REGISTRATION_COMPARISON_VIEWS if view not in available_views
            ],
            "read_only": True,
            "main_roi_sampleability": "not_sampleable",
        }
        return InspectionReport(
            plugin_id=REGISTRATION_EVIDENCE_PLUGIN_ID,
            presentation_id=request.presentation_id,
            summary=summary,
            diagnostics=tuple(diagnostics),
            provenance={
                "run_id": str(payload.get("run_id") or ""),
                "action_id": str(payload.get("action_id") or ""),
                "reference_ref": str(payload.get("reference_ref") or ""),
                "reference_hash": str(payload.get("reference_hash") or ""),
                "frame_transform_2d": transform_data,
                "effective_params": effective_params,
                "execution_recipe_ref": str(payload.get("execution_recipe_ref") or ""),
                "execution_recipe_hash": str(payload.get("execution_recipe_hash") or ""),
                "aligned_artifact_ref": str(payload.get("aligned_artifact_ref") or ""),
                "aligned_artifact_sha256": str(payload.get("aligned_artifact_sha256") or ""),
                "derivation": "persisted_transform_and_accepted_artifacts_no_ecc",
            },
        )


def _evidence_payload(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        return {}
    payload = dict(value)
    nested = payload.get("registration_evidence")
    if isinstance(nested, Mapping):
        return dict(nested)
    industrial = payload.get("industrial")
    if isinstance(industrial, Mapping) and isinstance(
        industrial.get("registration"), Mapping
    ):
        return dict(industrial["registration"])
    registration = payload.get("registration")
    if isinstance(registration, Mapping):
        return dict(registration)
    if "frame_transform_2d" in payload:
        return payload
    return {}


def _revisions_match(
    supplied: Mapping[str, Any], request: InspectionRequest
) -> bool:
    for key, expected in (
        ("_source_revision", request.source_revision),
        ("_context_revision", request.context_revision),
    ):
        value = supplied.get(key)
        if value is None:
            continue
        try:
            if int(value) != int(expected):
                return False
        except (TypeError, ValueError, OverflowError):
            return False
    return True


def _mapping_dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _mapping_items(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        return []
    return [dict(item) for item in value if isinstance(item, Mapping)]
