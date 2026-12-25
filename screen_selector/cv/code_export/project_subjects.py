"""Read applied CV subjects through declared project/run/config/recipe references."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from .contracts import CVCodeError, CVCodeSubject, capture_subject, digest

_MAX_JSON_BYTES = 16 * 1024 * 1024


def _path(root: Path, ref: Any, *, label: str) -> Path:
    if not isinstance(ref, str) or not ref or "\\" in ref:
        raise CVCodeError("invalid_project_ref", f"{label} must be an explicit relative reference.")
    relative = Path(ref)
    if relative.is_absolute() or relative.drive or ".." in relative.parts:
        raise CVCodeError("invalid_project_ref", f"{label} escapes its owner root.")
    raw = root / relative
    if any(p.is_symlink() or (hasattr(p, "is_junction") and p.is_junction()) for p in [raw, *raw.parents] if p.is_relative_to(root)):
        raise CVCodeError("invalid_project_ref", f"{label} traverses a link or junction.")
    target = raw.resolve(strict=True)
    if not target.is_relative_to(root) or not target.is_file() or target.stat().st_nlink != 1:
        raise CVCodeError("invalid_project_ref", f"{label} is not a contained regular file.")
    return target


def _read_json(path: Path) -> dict:
    if path.stat().st_size > _MAX_JSON_BYTES:
        raise CVCodeError("project_json_limit", f"CV JSON is too large: {path.name}.")
    payload = json.loads(path.read_bytes())
    if not isinstance(payload, dict):
        raise CVCodeError("invalid_project_json", f"CV JSON must be an object: {path.name}.")
    return payload


def _subjects(payload: Mapping[str, Any]) -> dict[str, set[str]]:
    """Follow only declared CV ref-bearing project fields, never arbitrary sidecars."""
    result: dict[str, set[str]] = {}

    def collect(node: Any, owner: str, depth: int = 0):
        if depth > 8:
            raise CVCodeError("project_ref_depth", "CV ref nesting exceeds its contract limit.")
        if not isinstance(node, Mapping):
            return
        for key in ("cv_run_id", "source_cv_run_id"):
            run = node.get(key)
            if run:
                if not isinstance(run, str):
                    raise CVCodeError("invalid_run_ref", f"{owner}.{key} must be a run ID.")
                result.setdefault(run, set()).add(owner)
        # Artifact-envelope source provenance uses run_id, explicitly CV-typed.
        for key in ("cv_metadata", "cv_result", "cv_run"):
            child = node.get(key)
            if isinstance(child, Mapping) and child.get("run_id"):
                result.setdefault(str(child["run_id"]), set()).add(owner)
            collect(child, owner, depth + 1)
        for key in ("image_series", "assets"):
            for item in node.get(key, []) if isinstance(node.get(key), list) else []:
                collect(item, owner, depth + 1)
        for key in ("properties", "source", "metadata", "asset_meta"):
            child = node.get(key)
            if isinstance(child, Mapping):
                collect(child, owner, depth + 1)
                if key == "asset_meta":
                    for entry in child.values():
                        collect(entry, owner, depth + 1)

    regions = payload.get("regions", {})
    if isinstance(regions, Mapping):
        for key, region in regions.items():
            collect(region, f"region:{key}")
    elif isinstance(regions, list):
        for region in regions:
            collect(region, f"region:{region.get('id', '')}")
    for group in ("gui_elements", "image_features"):
        for item in payload.get(group, []) if isinstance(payload.get(group), list) else []:
            if isinstance(item, Mapping):
                collect(item, f"{group}:{item.get('id', '')}")
    return result


def _source_binding(recipe: dict, run: dict, selection: dict, config: dict) -> dict:
    lineage = recipe.get("lineage") or {}
    inputs = recipe.get("inputs") or []
    if len(inputs) != 1 or not isinstance(inputs[0], dict):
        raise CVCodeError("unresolved_source", "An applied CV subject requires one declared immutable frame input.")
    item = inputs[0]
    shape = item.get("shape")
    if not isinstance(shape, list) or len(shape) not in (2, 3):
        raise CVCodeError("unresolved_source", "Applied recipe does not declare input pixel geometry.")
    contracts = [asset.get("coordinate_contract", {}) for asset in run.get("outputs", {}).get("assets", []) if isinstance(asset, dict)]
    mapped = next((c for c in contracts if c.get("canonical_source_size_px")), {})
    canonical_size = mapped.get("canonical_source_size_px")
    if canonical_size:
        shape = [int(canonical_size["h"]), int(canonical_size["w"]), *shape[2:]]
    bbox = selection.get("bbox") or {}
    roi = [bbox.get(k) for k in ("x", "y", "w", "h")]
    crop_nodes = [n for n in recipe.get("nodes", []) if n.get("kind") == "roi_crop"]
    if crop_nodes:
        roi = crop_nodes[0].get("params", {}).get("rect")
        if isinstance(roi, dict):
            roi = [roi.get(k) for k in ("x", "y", "w", "h")]
        if isinstance(roi, list) and all(isinstance(v, (int, float)) and int(v) == v for v in roi):
            roi = [int(v) for v in roi]
    if not isinstance(roi, list) or len(roi) != 4 or not all(type(v) is int for v in roi):
        raise CVCodeError("unresolved_roi", "Applied selection lacks an exact integer ROI.")
    color = item.get("color_space") or item.get("pixel_format")
    accepted = {"BGR": "BGR", "bgr": "BGR", "bgr8": "BGR", "GRAY": "GRAY", "gray": "GRAY", "gray8": "GRAY", "grayscale": "GRAY"}
    if color not in accepted:
        raise CVCodeError("unresolved_color", "Applied recipe does not declare supported BGR/GRAY pixels.")
    return {"source_ref": lineage.get("canonical_source_ref"), "source_revision": lineage.get("source_revision"),
            "context_revision": lineage.get("context_revision", 0), "shape": shape, "dtype": item.get("dtype"),
            "color_order": accepted[color], "roi": roi, "coordinate_space": "source_image_px",
            "presentation_id": lineage.get("input_presentation_id", ""),
            "material_revision": lineage.get("input_material_revision", 0),
            "applied_pipeline_revision": lineage.get("applied_pipeline_revision", 0),
            "source_sha256": mapped.get("canonical_source_sha256", ""),
            "config_sha256": digest(json.dumps(config, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode())}


def capture_project_subjects(canonical_payload: Mapping[str, Any], *, project_dir: str | Path) -> tuple[CVCodeSubject, ...]:
    """Return complete applied CV subjects or raise; missing refs are never skipped."""
    from project_core.storage import ArtifactStore
    from screen_selector.cv.result_store.contracts import CvRunRecord
    from screen_selector.cv.result_store.recipe_persistence import CVRecipePersistenceError, load_verified_recipe_for_run

    refs = _subjects(canonical_payload)
    if not refs:
        return ()
    root = Path(project_dir).resolve(strict=True)
    try:
        manifest = _read_json(_path(root, canonical_payload.get("cv_result_manifest_path"), label="CV result manifest"))
        if manifest.get("json_role") != "cv_result_manifest":
            raise CVCodeError("invalid_manifest", "The CV result manifest role is invalid.")
        artifact_ref = canonical_payload.get("artifact_root")
        if not isinstance(artifact_ref, str) or not artifact_ref or Path(artifact_ref).is_absolute() or ".." in Path(artifact_ref).parts:
            raise CVCodeError("invalid_artifact_root", "Applied CV artifact root is invalid.")
        artifact_root = (root / artifact_ref).resolve(strict=True)
        if not artifact_root.is_relative_to(root) or artifact_root.is_symlink():
            raise CVCodeError("invalid_artifact_root", "Applied CV artifact root escapes the project.")
        store = ArtifactStore(artifact_root)
        runs = {r["run_id"]: r for r in manifest.get("cv_runs", [])}
        selections = {s["selection_id"]: s for s in manifest.get("selections", [])}
        if len(runs) != len(manifest.get("cv_runs", [])) or len(selections) != len(manifest.get("selections", [])):
            raise CVCodeError("duplicate_cv_identity", "CV manifest contains duplicate identities.")
        subjects = []
        for run_id, owners in sorted(refs.items()):
            if run_id not in runs:
                raise CVCodeError("missing_cv_run", f"Applied CV run {run_id} is missing from the manifest.", subject_id=run_id)
            run = runs[run_id]
            selection = selections.get(run.get("selection_id"))
            if selection is None:
                raise CVCodeError("missing_cv_selection", f"CV run {run_id} has no declared source selection.", subject_id=run_id)
            config_path = _path(artifact_root, run.get("config_snapshot_ref"), label="CV config snapshot")
            config = _read_json(config_path)
            if config.get("json_role") != "cv_config_snapshot":
                raise CVCodeError("invalid_config_role", "Applied CV config has an invalid role.", subject_id=run_id)
            recipe = load_verified_recipe_for_run(store, CvRunRecord.from_dict(run)).to_dict()
            source = _source_binding(recipe, run, selection, config)
            source["entity_refs"] = sorted(owners)
            # Numeric IDs can be remapped by import or reused after deleting
            # markup. Bind navigation to identity captured with this subject.
            identities = {}
            for row in canonical_payload.get("gui_elements", ()):
                if isinstance(row, Mapping) and row.get("uuid_val"):
                    identities[f"gui_elements:{row.get('id', '')}"] = str(row["uuid_val"])
            for row in canonical_payload.get("image_features", ()):
                if isinstance(row, Mapping) and row.get("id"):
                    identities[f"image_features:{row['id']}"] = str(row["id"])
            source["entity_identities"] = {owner: identities[owner] for owner in owners if owner in identities}
            source["run_id"] = run_id
            subjects.append(capture_subject("run:" + run_id, config, source_binding=source, recipe=recipe))
        return tuple(subjects)
    except CVCodeError:
        raise
    except (OSError, ValueError, TypeError, KeyError, CVRecipePersistenceError) as exc:
        raise CVCodeError("invalid_applied_cv", f"Applied CV subject cannot be resolved: {exc}") from exc
