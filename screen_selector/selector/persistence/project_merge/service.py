"""Offline Selector import using the canonical reader, writer and domain owners.

Publication is new-only: a complete private directory is validated and renamed
once. Existing documents and their source packages are never edited.
"""
from __future__ import annotations

from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
import json
import shutil
import uuid

from project_core.paths import project_artifact_dir_name
from project_core.storage import ArtifactStore
from screen_selector.cv.result_store.contracts import ResultManifest
from screen_selector.capture.domain.project_timeline_state import (
    read_project_timeline_state, write_project_timeline_state,
)
from screen_selector.capture.domain.temporal_identity import SourceFrameRef, TimelineMappingService
from screen_selector.selector.persistence.project_package_reader import ProjectPackageReader
from screen_selector.selector.persistence.project_package_writer import ProjectPackageWriter
from screen_selector.selector.application.save_profile_service import save_profile_to_dict
from screen_selector.selector.persistence.project_load_preparation import prepare_project_load
from screen_selector.selector.persistence.project_location import safe_project_path
from screen_selector.selector.persistence.serializers import PROJECT_SCHEMA_URI, PROJECT_SCHEMA_VERSION
from screen_selector.selector.persistence.source_material_identity import IMAGE_IDENTITY_SCHEME
from .contracts import MergeInput, MergeOrigin, ProjectMergeError, ProjectMergePlan, sha256, stable_id
from .materials import inventory_materials, copy_materials, make_timeline, relocate_materials, inventory_extra_images
from .remap import allocate_maps, build_domain, reference


def plan_project_merge(inputs: list[MergeInput], destination: Path, *, project_name: str,
                       project_id: str | None = None, images=(), progress=None) -> ProjectMergePlan:
    if not inputs:
        raise ProjectMergeError("At least one input document is required")
    destination = safe_project_path(destination)
    if destination.suffix.lower() != ".json":
        raise ProjectMergeError("Destination must be a canonical .json path")
    plan = ProjectMergePlan(destination, project_name, str(uuid.UUID(project_id)) if project_id else str(uuid.uuid4()), [])
    paths = set()
    for source in inputs:
        if progress is not None:
            progress(str(source.path))
        path = safe_project_path(source.path)
        key = str(path).casefold()
        if key in paths:
            raise ProjectMergeError(f"Duplicate source document: {path}")
        paths.add(key)
        if destination == path or destination.parent == path.parent:
            raise ProjectMergeError("Merge must publish into a separate new directory")
        result = ProjectPackageReader().read(str(path), expected_entry_sha256=source.expected_sha256 or None)
        if not result.ok:
            plan.issues.append({"severity": "error", "origin": str(path), "code": result.error,
                                "detail": result.error_detail})
            continue
        if Path(result.canonical_project_path) != path:
            raise ProjectMergeError("Input manifest must identify canonical documents directly")
        namespace = stable_id(str(path), "origin", result.payload["project_info"]["project_id"]).replace("-", "")
        origin = MergeOrigin(source, namespace, result.canonical_content_sha256, deepcopy(result.payload))
        plan.origins.append(origin)
        try:
            for field in ("sequence_experiment_library", "cv_named_graph_artifact_library", "cv_variant_library", "tree_modules"):
                if origin.payload.get(field):
                    raise ProjectMergeError(f"Owner library requires explicit import support: {field}")
            calibration = origin.payload.get("camera_calibration_library", {})
            if any(calibration.get(field) for field in ("profiles", "bindings", "advanced_artifacts")):
                raise ProjectMergeError("Camera calibration library requires explicit import support")
            temporal = origin.payload.get("temporal_markup") or {}
            if temporal and temporal.get("state") != "empty":
                raise ProjectMergeError("Nonempty temporal markup requires explicit timeline identity import")
            if origin.payload.get("cv_result_manifest_path"):
                raise ProjectMergeError("CV result manifest requires explicit result-bundle import")
        except (ValueError, OSError) as exc:
            origin.issues.append({"severity": "error", "origin": str(path), "code": "material_import_failed", "detail": str(exc)})
    # PNG identity is the Capture owner's exact encoder, potentially expensive.
    # Bound independent detached image work; no live Qt objects enter workers.
    def inspect(origin):
        if origin.issues:
            return
        try:
            inventory_materials(origin)
        except (ValueError, OSError) as exc:
            origin.issues.append({"severity": "error", "origin": str(origin.input.path),
                                 "code": "material_import_failed", "detail": str(exc)})
    with ThreadPoolExecutor(max_workers=4, thread_name_prefix="project-import") as pool:
        tuple(pool.map(inspect, plan.origins))
    if plan.origins:
        allocate_maps(plan.origins, plan.project_id)
    for index, frame in enumerate(f for origin in plan.origins for f in origin.source_frames):
        frame["timeline_frame_index"] = index
        frame["timeline_id"] = "timeline_" + plan.project_id.replace("-", "")
    try:
        plan.extra_frames = inventory_extra_images(images)
    except (ValueError, OSError) as exc:
        plan.issues.append({"severity": "error", "code": "additional_image_import_failed", "detail": str(exc)})
    return plan


def _assert_pinned(plan):
    issues = plan.report()["issues"]
    if any(row.get("severity") == "error" for row in issues):
        raise ProjectMergeError("Merge plan contains blocking issues: " + json.dumps(issues, ensure_ascii=False))
    for origin in plan.origins:
        if sha256(origin.input.path) != origin.digest:
            raise ProjectMergeError(f"Input document changed after planning: {origin.input.path}")
        root = origin.input.path.parent / origin.payload["artifact_root"]
        for relative, material in origin.artifacts.items():
            if sha256(root / relative) != material["sha256"]:
                raise ProjectMergeError(f"Input material changed after planning: {root / relative}")
    for frame in plan.extra_frames:
        for origin in frame["origins"]:
            if sha256(Path(origin["path"])) != frame["file_sha256"]:
                raise ProjectMergeError(f"Additional image changed after planning: {origin['path']}")


def _payload(plan, artifact_root):
    domain, groups = build_domain(plan, artifact_root)
    first = plan.origins[0]
    root = {"$schema": PROJECT_SCHEMA_URI, "schema_version": PROJECT_SCHEMA_VERSION,
        "image_identity_scheme": IMAGE_IDENTITY_SCHEME,
        "json_role": "canonical_project", "artifact_root": artifact_root,
        "project_info": {"project_id": plan.project_id, "name": plan.project_name, "version": "2.0.0",
            "annotation_timestamp": datetime.now(timezone.utc).isoformat(), "annotator_version": "Screph_v_dev",
            "persistence_mode": "artifact_manifest"},
        "coordinate_contract": deepcopy(first.payload["coordinate_contract"]),
        "canvas_layer_state": deepcopy(first.payload["canvas_layer_state"]),
        "cv_delivery": deepcopy(first.payload.get("cv_delivery", {})),
        "feature_schema_version": "0.2.0", "feature_schema_version_numeric": 2,
        "feature_match_schema_version": 1,
        "temporal_markup": {"schema_version": "selector-temporal-markup-ref.v1", "state": "empty",
                            "sidecar_schema_version": 2, "revision": 0},
        **domain}
    source_images = []
    for origin in plan.origins:
        for raw, frame in zip(origin.payload["source_images"], origin.source_frames):
            data = relocate_materials(raw, origin, artifact_root)
            data["id"] = reference(origin, "image", raw["id"])
            data["source_screenshot_id"] = data["id"]
            data["is_primary"] = not source_images
            data["source_frame_ref"] = SourceFrameRef(frame["asset_id"], frame["asset_revision_id"], 0).to_dict()
            data["preview_image_sha256"] = frame["preview_sha256"]
            data.pop("preview_image_metadata", None)
            usage = data.get("used_by", {})
            for field, kind in (("element_ids", "element"), ("image_feature_ids", "feature"), ("feature_match_ids", "match")):
                if field in usage:
                    usage[field] = [reference(origin, kind, value) for value in usage[field]]
            if "coordinate_contract" in data:
                data["coordinate_contract"]["source_screenshot_id"] = data["id"]
            source_images.append(data)
    for frame in plan.extra_frames:
        image_path = f"{artifact_root}/{frame['destination_ref']}"
        source_images.append({"id": frame["source_id"], "source_screenshot_id": frame["source_id"],
            "kind": "full_source_image", "role": "source_image", "source_kind": "imported_image",
            "ref": frame["destination_ref"], "artifact_ref": frame["destination_ref"], "path": image_path,
            "mime": "image/png" if image_path.endswith(".png") else "image/jpeg",
            "sha256": frame["file_sha256"], "size_px": {"w": frame["width"], "h": frame["height"]},
            "coordinate_contract": {"space": "screenshot_raw_px", "units": "px", "origin": "top_left",
                "raw_size_px": {"w": frame["width"], "h": frame["height"]},
                "source_screenshot_id": frame["source_id"], "source_image_ref": image_path,
                "source_image_sha256": frame["file_sha256"]},
            "used_by": {}, "is_primary": False, "import_origins": deepcopy(frame["origins"])})
        source_images[-1]["source_frame_ref"] = SourceFrameRef(frame["asset_id"], frame["asset_revision_id"], 0).to_dict()
    primary = source_images[0]
    root["source_images"] = source_images
    root["context"] = {"base_screenshot_path": primary["path"]}
    root["capture_context"] = {"source_mode": "image_file", "capture_source_type": "image",
        "source_image_ref": primary["path"], "source_image_hash": primary["sha256"],
        "source_screenshot_id": primary["id"], "primary_source_image_id": primary["id"],
        "raw_size_px": primary["size_px"], "coordinate_origin": "top_left"}
    root["coordinate_contract"].update(source_screenshot_id=primary["id"],
        source_image_ref=primary["path"], source_image_sha256=primary["sha256"])
    root["project_import"] = {"format": "screph.project-merge.v1", "receipt_ref": f"{artifact_root}/import_receipt.json",
                              "input_count": len(plan.origins), "root_element_id": groups["root"]}
    regions = {}
    for origin in plan.origins:
        for key, value in origin.payload.get("regions", {}).items():
            if key in regions:
                raise ProjectMergeError(f"Region cache identity collision requires remap: {key}")
            regions[key] = relocate_materials(value, origin, artifact_root)
    return root, regions


def verify_merged_project(path: Path, plan: ProjectMergePlan, *, expected_payload=None) -> dict:
    """Reopen through the same loader used by the GUI, then check coverage."""
    prepared = prepare_project_load(str(path), attempt_id="project-merge-verification")
    payload = prepared.read_result.payload
    from screen_selector.selector.persistence.source_material_identity import decode_source_material, read_verified_source_material
    declarations = {}
    for row in payload["source_images"]:
        if row.get("preview_image_sha256"):
            key = (row["sha256"], row["preview_image_sha256"])
            declarations[key] = row
    def verify_preview(row):
        encoded = read_verified_source_material(path.parent / row["path"], file_sha256=row["sha256"])
        decode_source_material(encoded, image_identity_sha256=row["preview_image_sha256"])
    with ThreadPoolExecutor(max_workers=4, thread_name_prefix="project-preview-verify") as pool:
        tuple(pool.map(verify_preview, declarations.values()))
    timeline = read_project_timeline_state(path)
    if timeline is None:
        raise ProjectMergeError("Merged timeline is missing")
    mapper = TimelineMappingService(timeline_id=timeline.timeline_id,
        timeline_revision=timeline.timeline_revision, clips=timeline.clips)
    for origin in plan.origins:
        for frame in origin.source_frames:
            ref = SourceFrameRef(frame["asset_id"], frame["asset_revision_id"], frame["source_frame_ordinal"])
            if len(mapper.project_source_ref(ref)) != 1:
                raise ProjectMergeError(f"Imported frame has no unique placement: {frame['frame_ref']}")
            copied = path.parent / payload["artifact_root"] / frame["destination_ref"]
            if sha256(copied) != frame["file_sha256"]:
                raise ProjectMergeError(f"Imported source bytes changed: {copied}")
    for frame in plan.extra_frames:
        ref = SourceFrameRef(frame["asset_id"], frame["asset_revision_id"], 0)
        if len(mapper.project_source_ref(ref)) != 1:
            raise ProjectMergeError("Additional image has no unique timeline placement")
        if sha256(path.parent / payload["artifact_root"] / frame["destination_ref"]) != frame["file_sha256"]:
            raise ProjectMergeError("Additional source bytes changed")
    expected_elements = sum(len(o.payload.get("gui_elements", [])) for o in plan.origins)
    added_containers = 1 + len({o.input.branch for o in plan.origins}) + len(plan.origins)
    if len(prepared.domain.graph_manager.elements) != expected_elements + added_containers:
        raise ProjectMergeError("Reopened element count does not equal complete import")
    if len(prepared.domain.features) != sum(len(o.payload.get("image_features", [])) for o in plan.origins):
        raise ProjectMergeError("Reopened feature count does not equal complete import")
    if len(prepared.domain.graph_manager.edge_objects) != len(payload["edges"]):
        raise ProjectMergeError("Reopened relation count does not equal published relations")
    if expected_payload is not None:
        for section in ("gui_elements", "image_features", "edges", "markup_groups", "feature_matches"):
            if payload.get(section, []) != expected_payload.get(section, []):
                raise ProjectMergeError(f"Canonical readback altered authored section: {section}")
    return {"elements": len(prepared.domain.graph_manager.elements),
            "imported_elements": expected_elements, "containers": added_containers,
            "features": len(prepared.domain.features), "edges": len(payload["edges"]),
            "timeline_frames": timeline.frame_count, "source_files_verified": sum(len(o.source_frames) for o in plan.origins) + len(plan.extra_frames),
            "warnings": prepared.report["warnings"], "canonical_sha256": sha256(path)}


def publish_project_merge(plan: ProjectMergePlan) -> dict:
    return _materialize_project_merge(plan, publish=True)


def validate_project_merge(plan: ProjectMergePlan) -> dict:
    """Exercise the real writer/loader in private staging; publish no document."""
    return _materialize_project_merge(plan, publish=False)


def _materialize_project_merge(plan: ProjectMergePlan, *, publish: bool) -> dict:
    _assert_pinned(plan)
    destination = safe_project_path(plan.destination)
    if destination.parent.exists():
        raise ProjectMergeError(f"Destination directory already exists; refusing replacement: {destination.parent}")
    destination.parent.parent.mkdir(parents=True, exist_ok=True)
    staging = destination.parent.with_name(f".{destination.parent.name}.merge-{uuid.uuid4().hex}")
    staging.mkdir()
    staged_project = staging / destination.name
    artifact_root = project_artifact_dir_name(destination)
    committed = False
    try:
        store = ArtifactStore(staging / artifact_root)
        for origin in plan.origins:
            copy_materials(origin, store)
        for frame in plan.extra_frames:
            store.write_file(frame["destination_ref"], frame["source_path"],
                expected_source_digest="sha256:" + frame["file_sha256"], producer="selector.project_merge")
        root, regions = _payload(plan, artifact_root)
        receipt = plan.report()
        receipt["format"] = "screph.project-merge-receipt.v1"
        receipt["preserved_origin_sections"] = [{"namespace": o.namespace,
            "project_info": o.payload["project_info"], "original_document": o.payload} for o in plan.origins]
        record = store.write_json("import_receipt.json", receipt, producer="selector.project_merge")
        root["project_import"].update(artifact_ref=record.artifact_ref,
                                      sha256=record.content_sha256.removeprefix("sha256:"))
        timeline = make_timeline(plan.origins, staging, artifact_root, plan.project_id, plan.extra_frames)
        write_project_timeline_state(staged_project, timeline, resource_root=staging)
        result = ProjectPackageWriter(filepath=str(staged_project), project_dir=str(staging),
            artifact_dir_name=artifact_root, artifact_store=store,
            save_profile_payload=save_profile_to_dict(None),
            publish_artifacts=lambda _tmp: True,
            post_publish_artifact_store_factory=lambda: store,
        ).finalize_and_write(root_dict=root, manifest=ResultManifest(schema_version=3),
            regions_dict=regions, source_images_write_report={}, domain_write_report={})
        if not result.ok:
            raise ProjectMergeError(f"Canonical writer rejected import: {result.error}")
        verification = verify_merged_project(staged_project, plan, expected_payload=root)
        _assert_pinned(plan)
        if not publish:
            return {"canonical_written": False, "destination": str(destination),
                    "project_id": plan.project_id, "verification": verification}
        if destination.parent.exists():
            raise ProjectMergeError("Destination appeared during import")
        staging.rename(destination.parent)
        committed = True
        # Relative artifact and timeline paths must survive the outer publication.
        verification = verify_merged_project(destination, plan, expected_payload=root)
        return {"canonical_written": True, "destination": str(destination),
                "project_id": plan.project_id, "verification": verification,
                "receipt": str(destination.parent / artifact_root / "import_receipt.json")}
    except BaseException as exc:
        if committed:
            raise ProjectMergeError(f"canonical_written=true; reopen verification failed: {exc}") from exc
        raise
    finally:
        if not committed and staging.exists():
            # This unique, checked sibling is the only directory owned by us.
            if staging.parent != destination.parent.parent or not staging.name.startswith(f".{destination.parent.name}.merge-"):
                raise ProjectMergeError("Unexpected staging cleanup path")
            shutil.rmtree(staging)
