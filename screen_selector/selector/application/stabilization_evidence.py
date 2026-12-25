"""Central-canvas adapter for one persisted UAV stabilization frame and T7 evidence."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from typing import Any, Mapping, Sequence

import cv2
import numpy as np

from screen_selector.cv.artifacts_2d import FrameTransform2D
from screen_selector.cv.inspection.stabilization import (
    STABILIZATION_EVIDENCE_PLUGIN_ID,
)
from screen_selector.cv.temporal.contracts import TemporalObservation
from screen_selector.cv.temporal.execution_recipe import (
    validate_temporal_execution_recipe,
)
from screen_selector.cv.temporal.stabilized_frame import StabilizedFrameRenderer
from screen_selector.selector.domain.canvas_presentation import (
    CanvasArtifactMaterial,
    CanvasPresentationIssue,
    CanvasPresentationKind,
    CanvasPresentationSpec,
    CanvasPresentationStatus,
)


@dataclass(frozen=True, slots=True)
class StabilizationEvidenceSession:
    specs: tuple[CanvasPresentationSpec, ...]
    materials: Mapping[str, CanvasArtifactMaterial]
    evidence: Mapping[str, Any]
    primary_presentation_ids: tuple[str, str]


def stabilization_trajectory_from_observations(
    observations: Sequence[TemporalObservation],
) -> list[dict[str, Any]]:
    trajectory = []
    for item in observations:
        if item.output_kind != "uav_stabilization_transform":
            continue
        payload = dict(item.payload)
        raw = payload.get("raw_path_transform")
        smooth = payload.get("smoothed_path_transform")
        if not isinstance(raw, Mapping) or not isinstance(smooth, Mapping):
            continue
        raw_matrix = FrameTransform2D.from_data(raw).normalized_matrix()
        smooth_matrix = FrameTransform2D.from_data(smooth).normalized_matrix()
        trajectory.append(
            {
                "sequence_number": item.sequence_number,
                "source_frame_ref": item.source_frame_ref.to_dict(),
                "raw": _path_components(raw_matrix),
                "smoothed": _path_components(smooth_matrix),
                "state": str(payload.get("state") or "invalid"),
            }
        )
    return trajectory


def build_stabilization_evidence_session(
    *,
    run_id: str,
    observation: TemporalObservation,
    source_image: np.ndarray,
    execution_recipe: Mapping[str, Any],
    execution_recipe_hash: str,
    trajectory: Sequence[Mapping[str, Any]] = (),
    canonical_source_ref: str = "",
    source_revision: int = 0,
    context_revision: int = 0,
) -> StabilizationEvidenceSession:
    if observation.output_kind != "uav_stabilization_transform":
        raise ValueError("Stabilization evidence requires the primary transform observation")
    source = np.asarray(source_image)
    if source.dtype != np.uint8 or source.size == 0 or source.ndim not in (2, 3):
        raise ValueError("Stabilization evidence source must be a non-empty uint8 image")
    recipe = validate_temporal_execution_recipe(execution_recipe)
    if str(recipe["recipe_hash"]) != str(execution_recipe_hash):
        raise ValueError("Stabilization evidence recipe hash mismatch")
    rendered = StabilizedFrameRenderer().render(
        source, observation, expected_source_frame_ref=observation.source_frame_ref
    )
    payload = dict(observation.payload)
    correction = rendered.correction_transform
    frame_ref = observation.source_frame_ref.to_dict()
    frame_ref_text = json.dumps(frame_ref, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    frame_hash = hashlib.sha256(frame_ref_text.encode("utf-8")).hexdigest()
    base = _safe_id(f"stabilization-{run_id}-{observation.sequence_number}-{frame_hash[:10]}")
    original_id = f"{base}-original"
    stabilized_id = f"{base}-stabilized"
    annotated_id = f"{base}-tracks-crop"
    wipe_id = f"{base}-wipe"
    original_ref = f"temporal:{run_id}:{observation.sequence_number}:original"
    stabilized_ref = f"temporal:{run_id}:{observation.sequence_number}:stabilized"
    annotated_ref = f"temporal:{run_id}:{observation.sequence_number}:tracks-crop"
    trajectory_payload = [dict(item) for item in trajectory]
    evidence = {
        **payload,
        "run_id": run_id,
        "source_frame_ref": frame_ref,
        "execution_recipe_hash": execution_recipe_hash,
        "implementation_provenance": dict(recipe.get("implementation_provenance") or {}),
        "trajectory": trajectory_payload,
        "material_status": {
            "original_available": True,
            "stabilized_available": rendered.stabilized,
            "annotated_available": rendered.stabilized,
        },
        "diagnostics": [],
    }
    common = {
        "canonical_source_ref": str(canonical_source_ref or ""),
        "source_revision": int(source_revision),
        "context_revision": int(context_revision),
        "run_ref": str(run_id),
        "frame_ref": frame_ref_text,
        "content_revision": 1,
    }
    provenance = {
        "adapter_id": "default",
        "evidence_plugin_id": STABILIZATION_EVIDENCE_PLUGIN_ID,
        "sampleability": "not_sampleable",
        "temporal_frame_identity": frame_ref,
        "stabilization_evidence": evidence,
    }
    specs = [
        CanvasPresentationSpec(
            presentation_id=original_id,
            kind=CanvasPresentationKind.RASTER_ARTIFACT,
            label="Original UAV frame",
            artifact_ref=original_ref,
            source_space="frame_px",
            presentation_space="frame_px",
            mapping_ref=f"temporal_frame:{frame_hash}",
            provenance={**provenance, "stabilization_role": "original"},
            **common,
        )
    ]
    materials: dict[str, CanvasArtifactMaterial] = {
        original_ref: _image_material(
            source,
            source_revision=source_revision,
            context_revision=context_revision,
            space="frame_px",
            provenance={"stabilization_role": "original", "source_frame_ref": frame_ref},
            recipe=recipe,
        )
    }
    if rendered.stabilized and correction is not None:
        transform_hash = hashlib.sha256(
            json.dumps(correction.to_data(), sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        annotated = _annotate_stabilized(rendered.image, payload, correction)
        summary = correction.to_data()
        cursor_constraint = _linked_cursor_constraint(
            group_ref=f"temporal:{run_id}:{frame_hash}",
            correction=correction,
            valid_rect=rendered.valid_rect,
        )
        original_provenance = {
            **provenance,
            "linked_cursor_mapping": {
                **cursor_constraint,
                "canonical_to_presentation_matrix": _identity_matrix(),
            },
        }
        specs[0] = CanvasPresentationSpec(
            **{
                **specs[0].to_dict(),
                "provenance": {
                    **original_provenance,
                    "stabilization_role": "original",
                },
            }
        )
        stabilized_provenance = {
            **provenance,
            "linked_cursor_mapping": {
                **cursor_constraint,
                "canonical_to_presentation_matrix": correction.to_data()["matrix"],
            },
        }
        specs.extend(
            (
                CanvasPresentationSpec(
                    presentation_id=stabilized_id,
                    kind=CanvasPresentationKind.RASTER_ARTIFACT,
                    label="Stabilized UAV frame",
                    artifact_ref=stabilized_ref,
                    source_space="frame_px",
                    presentation_space="stabilized_frame_px",
                    mapping_ref=f"frame_transform_2d:{transform_hash}",
                    frame_transform_summary=summary,
                    provenance={**stabilized_provenance, "stabilization_role": "stabilized"},
                    **common,
                ),
                CanvasPresentationSpec(
                    presentation_id=annotated_id,
                    kind=CanvasPresentationKind.RASTER_ARTIFACT,
                    label="Stabilization tracks and valid crop",
                    artifact_ref=annotated_ref,
                    source_space="frame_px",
                    presentation_space="stabilized_frame_px",
                    mapping_ref=f"frame_transform_2d:{transform_hash}",
                    frame_transform_summary=summary,
                    provenance={
                        **stabilized_provenance,
                        "stabilization_role": "tracks_and_valid_rect",
                    },
                    **common,
                ),
                CanvasPresentationSpec(
                    presentation_id=wipe_id,
                    kind=CanvasPresentationKind.PAIR_COMPOSITE,
                    label="Original / Stabilized wipe",
                    source_space="frame_px",
                    presentation_space="stabilized_frame_px",
                    mapping_ref="display_only_comparison",
                    frame_transform_summary=summary,
                    display_options={
                        "presentation_ids": [original_id, stabilized_id],
                        "mode": "wipe",
                        "amount": 0.5,
                    },
                    provenance={**provenance, "stabilization_role": "wipe"},
                    upstream_presentation_ids=(original_id, stabilized_id),
                    **common,
                ),
            )
        )
        materials[stabilized_ref] = _image_material(
            rendered.image,
            source_revision=source_revision,
            context_revision=context_revision,
            space="stabilized_frame_px",
            provenance={"stabilization_role": "stabilized", "frame_transform_2d": summary},
            recipe=recipe,
        )
        materials[annotated_ref] = _image_material(
            annotated,
            source_revision=source_revision,
            context_revision=context_revision,
            space="stabilized_frame_px",
            provenance={"stabilization_role": "tracks_and_valid_rect", "frame_transform_2d": summary},
            recipe=recipe,
        )
    else:
        issue = dict(payload.get("issue") or {})
        issue_code = str(issue.get("code") or "invalid_stabilization")
        specs.append(
            CanvasPresentationSpec(
                presentation_id=stabilized_id,
                kind=CanvasPresentationKind.RASTER_ARTIFACT,
                label=f"Not stabilized: {issue_code}",
                artifact_ref=stabilized_ref,
                source_space="frame_px",
                presentation_space="stabilized_frame_px",
                mapping_ref="unavailable_stabilization",
                status=CanvasPresentationStatus.INVALID,
                issues=(
                    CanvasPresentationIssue(
                        code=issue_code,
                        message=str(issue.get("message") or "Frame was not stabilized."),
                    ),
                ),
                provenance={**provenance, "stabilization_role": "invalid"},
                **common,
            )
        )

    ordered = tuple(specs)
    return StabilizationEvidenceSession(
        specs=ordered,
        materials=materials,
        evidence=evidence,
        primary_presentation_ids=(original_id, stabilized_id),
    )


def open_stabilization_evidence_session(
    session: StabilizationEvidenceSession,
    *,
    presentation_controller: Any,
    open_canvas_comparison: Any,
    presentation_ids: Sequence[str] | None = None,
    layout: str = "split_vertical",
) -> tuple[str, ...]:
    selected_ids = tuple(presentation_ids or session.primary_presentation_ids)
    from screen_selector.selector.application.canvas.presentations.evidence_launcher import (open_canvas_evidence_comparison)

    return open_canvas_evidence_comparison(
        specs=session.specs,
        materials=session.materials,
        presentation_ids=selected_ids,
        presentation_controller=presentation_controller,
        open_canvas_comparison=open_canvas_comparison,
        layout=layout,
        evidence_plugin_id=STABILIZATION_EVIDENCE_PLUGIN_ID,
    )


def _image_material(image, *, source_revision, context_revision, space, provenance, recipe):
    pixels = (
        cv2.cvtColor(np.asarray(image), cv2.COLOR_BGR2RGB)
        if np.asarray(image).ndim == 3
        else np.ascontiguousarray(image)
    )
    return CanvasArtifactMaterial(
        payload=np.ascontiguousarray(pixels),
        material_kind="image",
        pixel_format="rgb8" if pixels.ndim == 3 else "gray8",
        geometry=(int(pixels.shape[1]), int(pixels.shape[0])),
        space=space,
        material_revision=1,
        artifact_revision=1,
        source_revision=int(source_revision),
        context_revision=int(context_revision),
        provenance=dict(provenance),
        execution_recipe=recipe,
        execution_recipe_hash=str(recipe["recipe_hash"]),
    )


def _annotate_stabilized(image, payload, correction):
    annotated = np.asarray(image).copy()
    if annotated.ndim == 2:
        annotated = cv2.cvtColor(annotated, cv2.COLOR_GRAY2BGR)
    sample = dict(payload.get("tracks") or {}).get("sample") or ()
    for item in sample:
        if not isinstance(item, Mapping):
            continue
        target = item.get("target")
        if not isinstance(target, (list, tuple)) or len(target) != 2:
            continue
        mapped = correction.map_points((target,))[0]
        if bool(item.get("ransac_inlier")):
            color = (0, 220, 0)
        elif bool(item.get("lk_accepted")):
            color = (0, 210, 255)
        else:
            color = (0, 0, 255)
        cv2.circle(annotated, (round(mapped[0]), round(mapped[1])), 3, color, 1)
    rect = payload.get("valid_rect")
    if isinstance(rect, Mapping):
        x, y, width, height = (round(float(rect.get(key, 0))) for key in ("x", "y", "width", "height"))
        if width > 0 and height > 0:
            cv2.rectangle(annotated, (x, y), (x + width - 1, y + height - 1), (255, 255, 0), 1)
    return annotated


def _path_components(matrix: np.ndarray) -> dict[str, float]:
    return {
        "tx": float(matrix[0, 2]),
        "ty": float(matrix[1, 2]),
        "angle_deg": float(np.degrees(np.arctan2(matrix[1, 0], matrix[0, 0]))),
        "scale": float(np.hypot(matrix[0, 0], matrix[1, 0])),
    }


def _linked_cursor_constraint(*, group_ref, correction, valid_rect):
    rect = dict(valid_rect or {})
    return {
        "schema_version": "screph.canvas_linked_cursor_mapping.v1",
        "group_ref": str(group_ref),
        "canonical_to_overlap_matrix": correction.to_data()["matrix"],
        "valid_rect": {
            key: float(rect.get(key, 0.0))
            for key in ("x", "y", "width", "height")
        },
    }


def _identity_matrix():
    return (
        (1.0, 0.0, 0.0),
        (0.0, 1.0, 0.0),
        (0.0, 0.0, 1.0),
    )


def _safe_id(value: str) -> str:
    return "".join(char if char.isalnum() or char in {"-", "_"} else "-" for char in value)


__all__ = [
    "StabilizationEvidenceSession",
    "build_stabilization_evidence_session",
    "open_stabilization_evidence_session",
    "stabilization_trajectory_from_observations",
]
