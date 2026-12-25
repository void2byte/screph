"""Read-only T7 reports from persisted UAV stabilization observations."""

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


STABILIZATION_EVIDENCE_PLUGIN_ID = "uav.stabilization"
STABILIZATION_EVIDENCE_SCHEMA = "uav-stabilization-evidence.v1"


def stabilization_evidence_descriptor() -> InspectionPluginDescriptor:
    return InspectionPluginDescriptor(
        plugin_id=STABILIZATION_EVIDENCE_PLUGIN_ID,
        label="T7 UAV stabilization evidence",
        capabilities=(
            InspectionCapability.STABILIZATION,
            InspectionCapability.COMPARISON,
            InspectionCapability.PROVENANCE,
        ),
    )


class StabilizationEvidenceInspector:
    def __init__(self, evidence_provider: Callable[[str], Mapping[str, Any] | None]):
        if not callable(evidence_provider):
            raise TypeError("evidence_provider must be callable")
        self._provider = evidence_provider

    def __call__(self, request: InspectionRequest) -> InspectionReport:
        supplied = self._provider(request.presentation_id)
        if not isinstance(supplied, Mapping):
            return self._unavailable(request, "stabilization_evidence_unavailable")
        status = str(supplied.get("_presentation_status") or "")
        if status and status != "ready":
            return self._unavailable(request, f"stabilization_evidence_{status}", status)
        if not _revisions_match(supplied, request):
            return self._unavailable(request, "stabilization_evidence_revision_stale", "stale")
        payload = supplied.get("stabilization_evidence")
        if not isinstance(payload, Mapping):
            return self._unavailable(request, "stabilization_evidence_unavailable")
        payload = dict(payload)
        state = str(payload.get("state") or "invalid")
        diagnostics = _mapping_items(payload.get("diagnostics"))
        issue = payload.get("issue")
        if isinstance(issue, Mapping) and issue.get("code"):
            diagnostics.append(
                {
                    "code": str(issue["code"]),
                    "message": str(issue.get("message") or ""),
                    "severity": "error" if state == "invalid" else "warning",
                }
            )
        transforms = {}
        for key in (
            "interframe_transform", "raw_path_transform",
            "smoothed_path_transform", "correction_transform",
        ):
            raw = payload.get(key)
            if raw is None:
                transforms[key] = None
                continue
            try:
                transforms[key] = FrameTransform2D.from_data(raw).to_data()
            except (TypeError, ValueError) as exc:
                transforms[key] = None
                diagnostics.append(
                    {
                        "code": f"stabilization_{key}_invalid",
                        "message": str(exc),
                        "severity": "error",
                    }
                )
        valid = state in {"warmup", "valid"} and transforms["correction_transform"] is not None
        available_views = ["original"]
        if valid:
            available_views.extend(
                ("stabilized", "side_by_side", "wipe", "tracks", "trajectory", "valid_rect")
            )
        quality = _mapping_dict(payload.get("quality"))
        tracks = _mapping_dict(payload.get("tracks"))
        return InspectionReport(
            plugin_id=STABILIZATION_EVIDENCE_PLUGIN_ID,
            presentation_id=request.presentation_id,
            summary={
                "schema_version": STABILIZATION_EVIDENCE_SCHEMA,
                "status": state,
                "stabilized": valid,
                "quality": quality,
                "tracks": {
                    "detected": tracks.get("detected", 0),
                    "accepted": tracks.get("accepted", 0),
                    "inliers": tracks.get("inliers", 0),
                    "sample_truncated": bool(tracks.get("sample_truncated", False)),
                },
                "valid_rect": payload.get("valid_rect"),
                "trajectory": payload.get("trajectory", []),
                "available_views": available_views,
                "read_only": True,
                "main_roi_sampleability": "not_sampleable",
            },
            diagnostics=tuple(diagnostics),
            provenance={
                "run_id": str(payload.get("run_id") or ""),
                "source_frame_ref": payload.get("source_frame_ref"),
                "transforms": transforms,
                "execution_recipe_hash": str(payload.get("execution_recipe_hash") or ""),
                "implementation_provenance": _mapping_dict(
                    payload.get("implementation_provenance")
                ),
                "derivation": "source_frame_plus_persisted_correction_no_motion_reestimation",
            },
        )

    @staticmethod
    def _unavailable(request, code: str, status: str = "unavailable") -> InspectionReport:
        return InspectionReport(
            plugin_id=STABILIZATION_EVIDENCE_PLUGIN_ID,
            presentation_id=request.presentation_id,
            summary={"status": status, "available_views": [], "read_only": True},
            diagnostics=({"code": code, "severity": "error"},),
        )


def _revisions_match(
    supplied: Mapping[str, Any], request: InspectionRequest
) -> bool:
    for key, expected in (
        ("_source_revision", request.source_revision),
        ("_context_revision", request.context_revision),
    ):
        value = supplied.get(key, expected)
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


__all__ = [
    "STABILIZATION_EVIDENCE_PLUGIN_ID",
    "StabilizationEvidenceInspector",
    "stabilization_evidence_descriptor",
]
