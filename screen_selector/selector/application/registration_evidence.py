"""Build central-canvas presentations from accepted Industrial ECC evidence."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from typing import Any, Mapping

import cv2
import numpy as np

from screen_selector.cv.artifacts_2d import FrameTransform2D
from screen_selector.cv.industrial.domain.inputs import IndustrialFrameInput
from screen_selector.cv.inspection.registration import (
    REGISTRATION_EVIDENCE_PLUGIN_ID,
)
from screen_selector.selector.domain.canvas_presentation import (
    CanvasArtifactMaterial,
    CanvasPresentationKind,
    CanvasPresentationSpec,
)


class RegistrationEvidenceMaterialError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = str(code)
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class RegistrationEvidenceSession:
    specs: tuple[CanvasPresentationSpec, ...]
    materials: Mapping[str, CanvasArtifactMaterial]
    evidence: Mapping[str, Any]
    primary_presentation_ids: tuple[str, ...]


def load_registration_evidence_images(
    run_payload: Mapping[str, Any],
    *,
    run_root: str | Path,
    action_id: str = "",
) -> tuple[dict[str, np.ndarray], np.ndarray | None, tuple[dict[str, Any], ...]]:
    """Load revision-checked persisted pixels; no registration code is called."""

    root = Path(run_root)
    output_id, output, registration = _registration_output(run_payload, action_id)
    images: dict[str, np.ndarray] = {}
    diagnostics: list[dict[str, Any]] = []
    for item in run_payload.get("inputs", ()) or ():
        if not isinstance(item, Mapping):
            continue
        source_ref = str(item.get("source_ref") or "").strip()
        artifact_ref = str(item.get("artifact_ref") or "").strip()
        if not source_ref or not artifact_ref:
            continue
        path = _safe_artifact_path(root, artifact_ref)
        image = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
        if image is None:
            raise RegistrationEvidenceMaterialError(
                "registration_input_artifact_unreadable",
                f"Registration input artifact is unreadable: {artifact_ref}",
            )
        images[source_ref] = image

    aligned: np.ndarray | None = None
    aligned_ref = str(registration.get("aligned_artifact_ref") or "").strip()
    if aligned_ref:
        path = _safe_artifact_path(root, aligned_ref)
        content = path.read_bytes()
        expected = str(registration.get("aligned_artifact_sha256") or "").strip()
        actual = f"sha256:{hashlib.sha256(content).hexdigest()}"
        if expected and actual != expected:
            raise RegistrationEvidenceMaterialError(
                "registration_aligned_artifact_hash_mismatch",
                f"Aligned artifact hash mismatch for action {output_id!r}.",
            )
        aligned = cv2.imdecode(np.frombuffer(content, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
        if aligned is None:
            raise RegistrationEvidenceMaterialError(
                "registration_aligned_artifact_unreadable",
                f"Aligned registration artifact is unreadable: {aligned_ref}",
            )
    elif str(registration.get("status") or "") == "accepted":
        diagnostics.append(
            {
                "code": "registration_aligned_artifact_unavailable",
                "severity": "error",
            }
        )
    return images, aligned, tuple(diagnostics)


def build_registration_evidence_session(
    run_payload: Mapping[str, Any],
    *,
    input_images: Mapping[str, np.ndarray],
    aligned_image: np.ndarray | None = None,
    valid_overlap_mask: np.ndarray | None = None,
    action_id: str = "",
    canonical_source_ref: str = "",
    source_revision: int = 0,
    context_revision: int = 0,
    integrity_diagnostics: tuple[Mapping[str, Any], ...] = (),
) -> RegistrationEvidenceSession:
    action_id, output, registration = _registration_output(run_payload, action_id)
    transform = FrameTransform2D.from_data(registration.get("frame_transform_2d"))
    source_ref = str(dict(output.get("source", {}) or {}).get("source_ref") or "")
    reference_ref = str(registration.get("reference_ref") or "")
    input_index = {
        str(item.get("source_ref") or ""): dict(item)
        for item in run_payload.get("inputs", ()) or ()
        if isinstance(item, Mapping) and str(item.get("source_ref") or "")
    }
    current = _checked_input(input_images, input_index, source_ref)
    reference = _checked_input(input_images, input_index, reference_ref)
    diagnostics = [dict(item) for item in integrity_diagnostics]

    accepted = bool(
        str(registration.get("status") or "").lower() == "accepted"
        and transform.valid
    )
    aligned = None if aligned_image is None else _checked_u8_image(aligned_image, "aligned")
    if accepted and aligned is not None:
        expected = (transform.target_size[1], transform.target_size[0])
        if aligned.shape[:2] != expected:
            raise RegistrationEvidenceMaterialError(
                "registration_aligned_geometry_mismatch",
                f"Aligned geometry {aligned.shape[:2]!r} does not match {expected!r}.",
            )
    if accepted and aligned is None:
        diagnostics.append(
            {
                "code": "registration_aligned_artifact_unavailable",
                "severity": "error",
            }
        )

    overlap = None
    if accepted:
        if valid_overlap_mask is not None:
            overlap = np.asarray(valid_overlap_mask, dtype=np.uint8)
        else:
            source_mask = np.full(
                (transform.source_size[1], transform.source_size[0]),
                255,
                dtype=np.uint8,
            )
            overlap = cv2.warpAffine(
                source_mask,
                transform.normalized_matrix()[:2],
                transform.target_size,
                flags=cv2.INTER_NEAREST,
                borderMode=cv2.BORDER_CONSTANT,
                borderValue=0,
            )

    run_id = str(run_payload.get("run_id") or "")
    recipe = dict(
        dict(run_payload.get("execution_recipes", {}) or {}).get(action_id, {}) or {}
    )
    recipe_hash = str(
        dict(run_payload.get("execution_recipe_hashes", {}) or {}).get(action_id)
        or recipe.get("recipe_hash")
        or ""
    )
    recipe_ref = str(
        dict(run_payload.get("execution_recipe_refs", {}) or {}).get(action_id)
        or ""
    )
    evidence = {
        **dict(registration),
        "run_id": run_id,
        "action_id": action_id,
        "frame_transform_2d": transform.to_data(),
        "execution_recipe_ref": recipe_ref,
        "execution_recipe_hash": recipe_hash,
        "material_status": {
            "current_available": current is not None,
            "reference_available": reference is not None,
            "aligned_available": aligned is not None,
            "valid_overlap_available": overlap is not None,
        },
        "diagnostics": diagnostics,
    }
    base_id = _safe_id(f"registration-{run_id}-{action_id}")
    common = {
        "canonical_source_ref": str(canonical_source_ref or ""),
        "source_revision": int(source_revision),
        "context_revision": int(context_revision),
        "run_ref": run_id,
        "step_ref": action_id,
        "content_revision": 1,
    }
    provenance = {
        "adapter_id": "default",
        "evidence_plugin_id": REGISTRATION_EVIDENCE_PLUGIN_ID,
        "registration_evidence": evidence,
        "sampleability": "not_sampleable",
        "read_only": True,
        "material_revision": 1,
        "artifact_revision": 1,
    }
    specs: list[CanvasPresentationSpec] = []
    materials: dict[str, CanvasArtifactMaterial] = {}

    def raster(role: str, label: str, image: np.ndarray, *, space: str, mapping_ref: str):
        presentation_id = f"{base_id}-{role}"
        artifact_ref = f"industrial:{run_id}:{action_id}:{role}"
        spec = CanvasPresentationSpec(
            presentation_id=presentation_id,
            kind=CanvasPresentationKind.RASTER_ARTIFACT,
            label=label,
            artifact_ref=artifact_ref,
            source_space=transform.source_space if role == "current" else transform.target_space,
            presentation_space=space,
            mapping_ref=mapping_ref,
            frame_transform_summary=(transform.to_data() if role == "aligned" else {}),
            provenance={**provenance, "registration_role": role},
            **common,
        )
        materials[artifact_ref] = CanvasArtifactMaterial(
            payload=_presentation_pixels(image),
            material_kind="image",
            pixel_format="rgb8" if image.ndim == 3 else "gray8",
            geometry=(int(image.shape[1]), int(image.shape[0])),
            space=space,
            material_revision=1,
            artifact_revision=1,
            source_revision=int(source_revision),
            context_revision=int(context_revision),
            provenance={"registration_role": role, "run_id": run_id, "action_id": action_id},
            execution_recipe=recipe if role == "aligned" else {},
            execution_recipe_hash=recipe_hash if role == "aligned" and recipe else "",
        )
        specs.append(spec)
        return presentation_id

    current_id = raster(
        "current",
        "Registration current",
        current,
        space=transform.source_space,
        mapping_ref="registration_evidence_source",
    )
    reference_id = raster(
        "reference",
        "Registration reference",
        reference,
        space=transform.target_space,
        mapping_ref="registration_evidence_reference",
    )
    aligned_id = ""
    overlap_id = ""
    if accepted and aligned is not None:
        transform_hash = _json_hash(transform.to_data())
        aligned_id = raster(
            "aligned",
            "Registered current",
            aligned,
            space=transform.target_space,
            mapping_ref=f"frame_transform_2d:{transform_hash}",
        )
        if overlap is not None:
            overlap_id = f"{base_id}-valid-overlap"
            overlap_ref = f"industrial:{run_id}:{action_id}:valid-overlap"
            specs.append(
                CanvasPresentationSpec(
                    presentation_id=overlap_id,
                    kind=CanvasPresentationKind.MASK_OVERLAY,
                    label="Registration valid overlap",
                    artifact_ref=overlap_ref,
                    source_space=transform.source_space,
                    presentation_space=transform.target_space,
                    mapping_ref=f"frame_transform_2d:{transform_hash}",
                    frame_transform_summary=transform.to_data(),
                    display_options={"color": [0, 220, 120], "alpha": 112},
                    provenance={**provenance, "registration_role": "valid_overlap"},
                    **common,
                )
            )
            materials[overlap_ref] = CanvasArtifactMaterial(
                payload=np.ascontiguousarray(overlap),
                material_kind="mask",
                pixel_format="u8",
                geometry=(int(overlap.shape[1]), int(overlap.shape[0])),
                space=transform.target_space,
                material_revision=1,
                artifact_revision=1,
                source_revision=int(source_revision),
                context_revision=int(context_revision),
                provenance={"registration_role": "valid_overlap"},
            )
        for mode, label in (
            ("wipe", "Registration wipe"),
            ("blend", "Registration blend"),
            ("checkerboard", "Registration checkerboard"),
            ("flicker", "Registration flicker"),
            ("signed_diff", "Registration signed diff"),
            ("absolute_diff", "Registration absolute diff"),
        ):
            specs.append(
                CanvasPresentationSpec(
                    presentation_id=f"{base_id}-{mode.replace('_', '-')}",
                    kind=CanvasPresentationKind.PAIR_COMPOSITE,
                    label=label,
                    source_space=transform.target_space,
                    presentation_space=transform.target_space,
                    mapping_ref="display_only_comparison",
                    frame_transform_summary=transform.to_data(),
                    display_options={
                        "presentation_ids": [reference_id, aligned_id],
                        "mode": mode,
                        "amount": 0.5,
                    },
                    provenance={**provenance, "registration_role": mode},
                    upstream_presentation_ids=(reference_id, aligned_id),
                    **common,
                )
            )

    ordered = _primary_first(specs, reference_id, aligned_id or current_id)
    return RegistrationEvidenceSession(
        specs=ordered,
        materials=materials,
        evidence=evidence,
        primary_presentation_ids=(reference_id, aligned_id or current_id),
    )


def open_registration_evidence_session(
    session: RegistrationEvidenceSession,
    *,
    presentation_controller: Any,
    open_canvas_comparison: Any,
) -> tuple[str, ...]:
    from screen_selector.selector.application.canvas.presentations.evidence_launcher import (open_canvas_evidence_comparison)

    return open_canvas_evidence_comparison(
        specs=session.specs,
        materials=session.materials,
        presentation_ids=session.primary_presentation_ids,
        presentation_controller=presentation_controller,
        open_canvas_comparison=open_canvas_comparison,
        layout="split_vertical",
        evidence_plugin_id=REGISTRATION_EVIDENCE_PLUGIN_ID,
    )


def _registration_output(run_payload: Mapping[str, Any], action_id: str):
    candidates = []
    for key, value in dict(run_payload.get("outputs", {}) or {}).items():
        if action_id and str(key) != str(action_id):
            continue
        output = dict(value or {})
        registration = dict(
            dict(dict(output.get("data", {}) or {}).get("industrial", {}) or {}).get(
                "registration", {}
            )
            or {}
        )
        if registration:
            candidates.append((str(key), output, registration))
    if len(candidates) != 1:
        raise RegistrationEvidenceMaterialError(
            "registration_evidence_action_ambiguous",
            "Select exactly one Industrial action with registration evidence.",
        )
    return candidates[0]


def _checked_input(images, index, source_ref: str) -> np.ndarray:
    if not source_ref or source_ref not in images:
        raise RegistrationEvidenceMaterialError(
            "registration_input_artifact_missing",
            f"Registration input is missing: {source_ref!r}.",
        )
    image = _checked_u8_image(images[source_ref], source_ref)
    expected = dict(index.get(source_ref, {}) or {}).get("content_hash")
    actual = IndustrialFrameInput(source_ref=source_ref, image=image).content_hash
    if expected and str(expected) != actual:
        raise RegistrationEvidenceMaterialError(
            "registration_input_hash_mismatch",
            f"Registration input hash mismatch: {source_ref!r}.",
        )
    return image


def _checked_u8_image(value: Any, role: str) -> np.ndarray:
    image = np.asarray(value)
    if image.dtype != np.uint8 or image.size == 0:
        raise RegistrationEvidenceMaterialError(
            "registration_material_invalid", f"{role} must be a non-empty uint8 image."
        )
    if image.ndim == 2 or (image.ndim == 3 and image.shape[2] == 3):
        return np.ascontiguousarray(image)
    raise RegistrationEvidenceMaterialError(
        "registration_material_invalid", f"{role} must be grayscale or BGR."
    )


def _presentation_pixels(image: np.ndarray) -> np.ndarray:
    return (
        cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
        if image.ndim == 3
        else np.ascontiguousarray(image)
    )


def _safe_artifact_path(root: Path, ref: str) -> Path:
    if Path(ref).is_absolute():
        raise RegistrationEvidenceMaterialError(
            "registration_artifact_ref_invalid", "Artifact refs must be relative."
        )
    resolved_root = root.resolve()
    resolved = (resolved_root / ref).resolve()
    if resolved != resolved_root and resolved_root not in resolved.parents:
        raise RegistrationEvidenceMaterialError(
            "registration_artifact_ref_invalid", "Artifact ref escapes the run root."
        )
    if not resolved.is_file():
        raise RegistrationEvidenceMaterialError(
            "registration_artifact_missing", f"Artifact does not exist: {ref}"
        )
    return resolved


def _json_hash(payload: Mapping[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _safe_id(value: str) -> str:
    return "".join(char if char.isalnum() or char in {"-", "_"} else "-" for char in value)


def _primary_first(specs, first_id: str, second_id: str):
    by_id = {spec.presentation_id: spec for spec in specs}
    first = [by_id[item] for item in (first_id, second_id) if item in by_id]
    used = {spec.presentation_id for spec in first}
    return tuple(first + [spec for spec in specs if spec.presentation_id not in used])
