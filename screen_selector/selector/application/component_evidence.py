"""Central-canvas T4 adapter for persisted Industrial component evidence."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from screen_selector.cv.inspection.components import (
    COMPONENT_EVIDENCE_PLUGIN_ID,
    COMPONENT_EVIDENCE_SCHEMA_VERSION,
)
from screen_selector.cv.result_store.execution_recipe import CVExecutionRecipeGraph
from screen_selector.selector.domain.canvas_presentation import (
    CanvasArtifactMaterial,
    CanvasPresentationIssue,
    CanvasPresentationKind,
    CanvasPresentationSpec,
    CanvasPresentationStatus,
)


@dataclass(frozen=True, slots=True)
class ComponentEvidenceSession:
    specs: tuple[CanvasPresentationSpec, ...]
    materials: Mapping[str, CanvasArtifactMaterial]
    evidence: Mapping[str, Any]
    primary_presentation_ids: tuple[str, str]


def build_component_evidence_session(
    *,
    run_id: str,
    action_id: str,
    industrial_payload: Mapping[str, Any],
    source_image: np.ndarray,
    component_mask: np.ndarray,
    execution_recipe: Mapping[str, Any],
    canonical_source_ref: str,
    source_revision: int,
    context_revision: int,
    intensity_source_image: np.ndarray | None = None,
    integrity_diagnostics: Sequence[Mapping[str, Any]] = (),
) -> ComponentEvidenceSession:
    industrial = dict(industrial_payload or {})
    schema_version = industrial.get("component_evidence_schema_version")
    if schema_version != COMPONENT_EVIDENCE_SCHEMA_VERSION:
        raise ValueError(
            f"Unsupported component evidence schema: {schema_version!r}."
        )
    records = [
        dict(item)
        for item in industrial.get("component_evidence", ())
        if isinstance(item, Mapping)
    ]
    links = [
        dict(item)
        for item in industrial.get("component_evidence_links", ())
        if isinstance(item, Mapping)
    ]
    context = dict(industrial.get("component_evidence_context", {}) or {})
    recipe = CVExecutionRecipeGraph.from_dict(dict(execution_recipe))
    if str(context.get("execution_recipe_hash") or "") != recipe.recipe_hash:
        raise ValueError("Component evidence execution recipe hash mismatch.")
    if str(context.get("execution_recipe_root") or "") != recipe.root_node_id:
        raise ValueError("Component evidence execution recipe root mismatch.")
    evidence_source_ref = str(context.get("canonical_source_ref") or "").strip()
    current_source_ref = str(canonical_source_ref or "").strip()
    evidence_source_revision = _context_revision(
        context.get("source_revision"), "source_revision"
    )
    evidence_context_revision = _context_revision(
        context.get("context_revision"), "context_revision"
    )
    if not current_source_ref or evidence_source_ref != current_source_ref:
        raise ValueError("Component evidence canonical source identity mismatch.")
    if evidence_source_revision != int(source_revision):
        raise ValueError("Component evidence source revision mismatch.")
    if evidence_context_revision != int(context_revision):
        raise ValueError("Component evidence context revision mismatch.")
    if (
        recipe.lineage.canonical_source_ref != evidence_source_ref
        or recipe.lineage.source_revision != evidence_source_revision
        or recipe.lineage.context_revision != evidence_context_revision
    ):
        raise ValueError("Component evidence recipe lineage mismatch.")

    source = _source_image(source_image)
    mask = _component_mask(component_mask)
    mask_size = _size2(context.get("mask_size"))
    canonical_size = _size2(context.get("canonical_size"))
    matrix = _matrix3(context.get("current_to_canonical_matrix"))
    geometry_valid = bool(
        mask_size == (mask.shape[1], mask.shape[0])
        and canonical_size == (source.shape[1], source.shape[0])
        and matrix is not None
        and abs(float(np.linalg.det(matrix))) > 1e-12
    )
    diagnostics = [
        dict(item) for item in integrity_diagnostics if isinstance(item, Mapping)
    ]
    intensity = None
    if intensity_source_image is not None:
        try:
            candidate = _source_image(intensity_source_image)
            if candidate.shape[:2] != mask.shape:
                raise ValueError("component intensity/mask geometry mismatch")
            intensity = candidate
        except (TypeError, ValueError):
            diagnostics.append(
                {
                    "code": "component_intensity_geometry_mismatch",
                    "severity": "error",
                }
            )
    if not geometry_valid:
        diagnostics.append(
            {
                "code": "component_evidence_geometry_mismatch",
                "severity": "error",
            }
        )
    base = _safe_id(f"components-{run_id}-{action_id}")
    source_id = f"{base}-source"
    mask_id = f"{base}-mask"
    source_ref = f"industrial:{run_id}:{action_id}:component-source"
    mask_ref = f"industrial:{run_id}:{action_id}:component-mask"
    evidence = {
        "schema_version": COMPONENT_EVIDENCE_SCHEMA_VERSION,
        "records": records,
        "links": links,
        "context": context,
        "component_mask_size": [int(mask.shape[1]), int(mask.shape[0])],
        "canonical_size": [int(source.shape[1]), int(source.shape[0])],
        "material_status": {
            "source_available": True,
            "mask_available": geometry_valid,
            "intensity_available": intensity is not None and geometry_valid,
        },
        "diagnostics": diagnostics,
    }
    common_provenance = {
        "adapter_id": "default",
        "evidence_plugin_id": COMPONENT_EVIDENCE_PLUGIN_ID,
        "sampleability": "not_sampleable",
        "component_evidence": evidence,
        "component_mask_presentation_id": mask_id,
        "run_id": str(run_id),
        "action_id": str(action_id),
    }
    common = {
        "canonical_source_ref": str(canonical_source_ref or ""),
        "source_revision": int(source_revision),
        "context_revision": int(context_revision),
        "run_ref": str(run_id),
        "step_ref": str(action_id),
        "content_revision": 1,
    }
    source_spec = CanvasPresentationSpec(
        presentation_id=source_id,
        kind=CanvasPresentationKind.RASTER_ARTIFACT,
        label=(
            "Component-stage intensity source"
            if intensity is not None and geometry_valid
            else "Canonical source (component intensity unavailable)"
        ),
        artifact_ref=source_ref,
        source_space="canonical_image_px",
        presentation_space="canonical_image_px",
        mapping_ref="identity",
        provenance={**common_provenance, "component_evidence_role": "source"},
        **common,
    )
    display_source = source
    source_role = "canonical_source_fallback"
    if intensity is not None and geometry_valid:
        assert matrix is not None
        display_source = cv2.warpPerspective(
            intensity,
            matrix,
            (source.shape[1], source.shape[0]),
            flags=cv2.INTER_NEAREST,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=0,
        )
        source_role = "component_stage_intensity"
    materials: dict[str, CanvasArtifactMaterial] = {
        source_ref: _image_material(
            display_source,
            source_revision=source_revision,
            context_revision=context_revision,
            provenance={"component_evidence_role": source_role},
            recipe=recipe,
        )
    }
    if geometry_valid:
        assert matrix is not None
        remapped_mask = cv2.warpPerspective(
            mask,
            matrix,
            (source.shape[1], source.shape[0]),
            flags=cv2.INTER_NEAREST,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=0,
        )
        mapping_hash = hashlib.sha256(
            json.dumps(matrix.tolist(), separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        mask_spec = CanvasPresentationSpec(
            presentation_id=mask_id,
            kind=CanvasPresentationKind.MASK_OVERLAY,
            label="Mask, Components & Contours",
            artifact_ref=mask_ref,
            source_space="current_px",
            presentation_space="canonical_image_px",
            mapping_ref=f"component_current_to_canonical:{mapping_hash}",
            display_options={"color": [255, 0, 255], "alpha": 112},
            provenance={
                **common_provenance,
                "component_evidence_role": "mask",
                "material_revision": 1,
                "artifact_revision": 1,
            },
            upstream_presentation_ids=(source_id,),
            **common,
        )
        materials[mask_ref] = CanvasArtifactMaterial(
            payload=np.ascontiguousarray(remapped_mask),
            material_kind="mask",
            pixel_format="u8",
            geometry=(int(source.shape[1]), int(source.shape[0])),
            space="canonical_image_px",
            material_revision=1,
            artifact_revision=1,
            source_revision=int(source_revision),
            context_revision=int(context_revision),
            provenance={
                "component_evidence_role": "mask",
                "component_mask_size": [mask.shape[1], mask.shape[0]],
            },
            execution_recipe=recipe.to_dict(),
            execution_recipe_hash=recipe.recipe_hash,
        )
    else:
        mask_spec = CanvasPresentationSpec(
            presentation_id=mask_id,
            kind=CanvasPresentationKind.MASK_OVERLAY,
            label="Component evidence unavailable",
            artifact_ref=mask_ref,
            source_space="current_px",
            presentation_space="canonical_image_px",
            mapping_ref="component_mapping_invalid",
            status=CanvasPresentationStatus.INVALID,
            issues=(
                CanvasPresentationIssue(
                    code="component_evidence_geometry_mismatch",
                    message=(
                        "Component mask geometry/mapping does not match the exact source."
                    ),
                ),
            ),
            provenance={
                **common_provenance,
                "component_evidence_role": "invalid",
            },
            upstream_presentation_ids=(source_id,),
            **common,
        )
    return ComponentEvidenceSession(
        specs=(source_spec, mask_spec),
        materials=materials,
        evidence=evidence,
        primary_presentation_ids=(source_id, mask_id),
    )


def open_component_evidence_session(
    session: ComponentEvidenceSession,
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
        evidence_plugin_id=COMPONENT_EVIDENCE_PLUGIN_ID,
    )


def load_component_evidence_images(
    run_payload: Mapping[str, Any],
    *,
    run_root: Path,
    action_id: str,
) -> tuple[np.ndarray | None, np.ndarray | None, np.ndarray | None, tuple[dict[str, Any], ...]]:
    output = dict(dict(run_payload.get("outputs", {}) or {}).get(action_id, {}) or {})
    industrial = dict(dict(output.get("data", {}) or {}).get("industrial", {}) or {})
    context = dict(industrial.get("component_evidence_context", {}) or {})
    diagnostics: list[dict[str, Any]] = []
    mask = _load_artifact(
        run_root,
        context.get("mask_artifact_ref"),
        context.get("mask_artifact_sha256"),
        "component_mask",
        diagnostics,
        require_hash=True,
    )
    intensity = _load_artifact(
        run_root,
        context.get("intensity_artifact_ref"),
        context.get("intensity_artifact_sha256"),
        "component_intensity",
        diagnostics,
        require_hash=True,
    )
    wanted_source = str(context.get("canonical_source_ref") or "")
    source_entry = next(
        (
            dict(item)
            for item in run_payload.get("inputs", ())
            if str(dict(item).get("source_ref") or "") == wanted_source
        ),
        None,
    )
    if source_entry is None:
        output_source = dict(output.get("source", {}) or {})
        source_ref = str(output_source.get("source_ref") or "")
        source_entry = next(
            (
                dict(item)
                for item in run_payload.get("inputs", ())
                if str(dict(item).get("source_ref") or "") == source_ref
            ),
            None,
        )
    source = _load_artifact(
        run_root,
        None if source_entry is None else source_entry.get("artifact_ref"),
        None,
        "component_source",
        diagnostics,
    )
    if source is not None and source_entry is not None:
        expected_content_hash = str(source_entry.get("content_hash") or "")
        if (
            expected_content_hash
            and _image_content_hash(source) != expected_content_hash
        ):
            diagnostics.append(
                {
                    "code": "component_source_content_hash_mismatch",
                    "severity": "error",
                }
            )
            source = None
    return source, mask, intensity, tuple(diagnostics)


def _load_artifact(
    run_root,
    ref,
    expected_hash,
    role,
    diagnostics,
    *,
    require_hash=False,
):
    ref_text = str(ref or "").strip()
    if not ref_text:
        diagnostics.append({"code": f"{role}_artifact_ref_missing", "severity": "error"})
        return None
    if require_hash and not str(expected_hash or "").strip():
        diagnostics.append(
            {"code": f"{role}_artifact_hash_missing", "severity": "error"}
        )
        return None
    path = (Path(run_root) / Path(ref_text)).resolve()
    root = Path(run_root).resolve()
    if root not in path.parents or not path.is_file():
        diagnostics.append({"code": f"{role}_artifact_missing", "severity": "error"})
        return None
    content = path.read_bytes()
    if expected_hash:
        actual = f"sha256:{hashlib.sha256(content).hexdigest()}"
        if actual != str(expected_hash):
            diagnostics.append({"code": f"{role}_artifact_hash_mismatch", "severity": "error"})
            return None
    image = cv2.imdecode(np.frombuffer(content, np.uint8), cv2.IMREAD_UNCHANGED)
    if image is None:
        diagnostics.append({"code": f"{role}_artifact_decode_failed", "severity": "error"})
        return None
    return image


def _image_material(image, *, source_revision, context_revision, provenance, recipe):
    array = np.asarray(image)
    if array.ndim == 2:
        pixels = np.ascontiguousarray(array)
        pixel_format = "gray8"
    elif array.ndim == 3 and array.shape[2] == 3:
        pixels = cv2.cvtColor(array, cv2.COLOR_BGR2RGB)
        pixel_format = "rgb8"
    elif array.ndim == 3 and array.shape[2] == 4:
        pixels = cv2.cvtColor(array, cv2.COLOR_BGRA2RGBA)
        pixel_format = "rgba8"
    else:
        raise ValueError("Component evidence source must have 1, 3, or 4 channels.")
    return CanvasArtifactMaterial(
        payload=np.ascontiguousarray(pixels),
        material_kind="image",
        pixel_format=pixel_format,
        geometry=(int(pixels.shape[1]), int(pixels.shape[0])),
        space="canonical_image_px",
        material_revision=1,
        artifact_revision=1,
        source_revision=int(source_revision),
        context_revision=int(context_revision),
        provenance=dict(provenance),
        execution_recipe=recipe.to_dict(),
        execution_recipe_hash=recipe.recipe_hash,
    )


def _source_image(value):
    image = np.asarray(value)
    if image.dtype != np.uint8 or image.size == 0 or image.ndim not in {2, 3}:
        raise ValueError("Component evidence source must be a non-empty uint8 image.")
    return np.ascontiguousarray(image)


def _component_mask(value):
    mask = np.asarray(value)
    if mask.dtype != np.uint8 or mask.size == 0 or mask.ndim != 2:
        raise ValueError("Component evidence mask must be a non-empty uint8 image.")
    if not set(int(item) for item in np.unique(mask)).issubset({0, 255}):
        raise ValueError("Component evidence mask must be binary.")
    return np.ascontiguousarray(mask)


def _matrix3(value):
    try:
        matrix = np.asarray(value, dtype=np.float64)
    except (TypeError, ValueError):
        return None
    return matrix if matrix.shape == (3, 3) and np.all(np.isfinite(matrix)) else None


def _size2(value):
    try:
        values = tuple(int(item) for item in value)
    except (TypeError, ValueError):
        return None
    return values if len(values) == 2 and min(values) > 0 else None


def _context_revision(value: Any, name: str) -> int:
    try:
        revision = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Component evidence {name} is invalid.") from exc
    if revision < 0:
        raise ValueError(f"Component evidence {name} is invalid.")
    return revision


def _safe_id(value: str) -> str:
    return "".join(char if char.isalnum() or char in {"-", "_"} else "-" for char in value)


def _image_content_hash(image: np.ndarray) -> str:
    array = np.ascontiguousarray(image)
    digest = hashlib.sha256()
    digest.update(str(array.dtype).encode("ascii"))
    digest.update(b"\0")
    digest.update(",".join(str(value) for value in array.shape).encode("ascii"))
    digest.update(b"\0")
    digest.update(memoryview(array).cast("B"))
    return f"sha256:{digest.hexdigest()}"


__all__ = [
    "ComponentEvidenceSession",
    "build_component_evidence_session",
    "load_component_evidence_images",
    "open_component_evidence_session",
]
