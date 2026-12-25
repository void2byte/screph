"""Verified material relocation and Capture-owned timeline composition."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import hashlib

from project_core.paths import resolve_project_artifact_root
from screen_selector.capture.domain.external_sources import MediaSourceSpec, TimelineMediaClip
from screen_selector.capture.domain.project_timeline_state import (
    build_project_timeline_state, read_project_timeline_state,
)
from screen_selector.selector.persistence.source_material_identity import (
    decode_source_material, image_identity, read_verified_source_material,
)
from .contracts import MergeOrigin, ProjectMergeError, sha256, stable_id


def inventory_materials(origin: MergeOrigin) -> None:
    root_ref = origin.payload["artifact_root"]
    root = resolve_project_artifact_root(origin.input.path.parent, root_ref, require_exists=True)
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
            raise ProjectMergeError(f"Linked project material: {path}")
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        # Derived executable deliveries are recreated from the merged canonical.
        if rel.startswith("cv_code/"):
            continue
        origin.artifacts[rel] = {"sha256": sha256(path), "size_bytes": path.stat().st_size,
                                 "destination_ref": f"imports/{origin.namespace}/{rel}"}
    for index, source in enumerate(origin.payload.get("source_images", [])):
        ref = str(source.get("artifact_ref") or source.get("ref") or "")
        if not ref:
            raise ProjectMergeError(f"Source image has no artifact ref: {origin.input.path}:{index}")
        material = origin.artifacts.get(ref)
        if material is None:
            raise ProjectMergeError(f"Missing source image: {origin.input.path}:{ref}")
        expected = str(source.get("sha256", "")).removeprefix("sha256:")
        if expected and material["sha256"] != expected:
            raise ProjectMergeError(f"Source image checksum mismatch: {origin.input.path}:{ref}")
        image = decode_source_material(read_verified_source_material(root / ref, file_sha256=material["sha256"]))
        source_id = str(source["id"])
        asset = "asset_" + stable_id(origin.namespace, "source", source_id).replace("-", "")
        revision = "rev_" + material["sha256"]
        origin.source_frames.append({
            "source_id": source_id, "source_ref": str(source.get("path", f"{root_ref}/{ref}")),
            "artifact_ref": ref, "destination_ref": material["destination_ref"],
            "file_sha256": material["sha256"], "preview_sha256": image_identity(image),
            "rgba_sha256": hashlib.sha256(bytes(image.constBits())).hexdigest(),
            "width": image.width(), "height": image.height(),
            "asset_id": asset, "asset_revision_id": revision, "source_frame_ordinal": 0,
            "frame_ref": f"{asset}@{revision}:0", "binding_ref": f"{asset}@{revision}",
            "is_primary": bool(source.get("is_primary", index == 0)),
        })
    if not origin.source_frames:
        raise ProjectMergeError(f"Project has no portable source image: {origin.input.path}")
    timeline = read_project_timeline_state(origin.input.path)
    if timeline is not None and timeline.frame_count:
        # Explicitly reject until all frame kinds can be preserved. Never drop a
        # recorded/video sequence while claiming a complete import.
        raise ProjectMergeError(f"Nonempty source timeline requires explicit frame import: {origin.input.path}")


def copy_materials(origin: MergeOrigin, store) -> None:
    from screen_selector.cv.reference_assets import preserve_reference_inventory
    from screen_selector.selector.persistence.write_report import WriteReport

    from project_core.storage_import import ImmutableImport

    root = resolve_project_artifact_root(
        origin.input.path.parent, origin.payload["artifact_root"], require_exists=True)
    # One bulk import of the store owner: digest, no-overwrite and read-back
    # per material; directory chains and the topology lock are set up once.
    store.import_files(root, [
        ImmutableImport(material["destination_ref"], rel, "sha256:" + material["sha256"])
        for rel, material in origin.artifacts.items()
    ], producer="selector.project_merge")
    preserve_reference_inventory(source_project_dir=str(origin.input.path.parent),
                                 source_artifact_root_rel=origin.payload["artifact_root"],
                                 destination_store=store, write_report=WriteReport.create())


def inventory_extra_images(inputs):
    frames = {}
    for source in inputs:
        from screen_selector.selector.persistence.project_location import safe_project_path
        path = safe_project_path(source.path)
        if sha256(path) != source.expected_sha256:
            raise ProjectMergeError(f"Additional image checksum mismatch: {path}")
        digest = source.expected_sha256
        origin = {"path": str(path), "label": source.label, "metadata": deepcopy(source.metadata)}
        if digest in frames:
            frames[digest]["origins"].append(origin)
            continue
        image = decode_source_material(read_verified_source_material(path, file_sha256=digest))
        asset = "asset_" + stable_id(digest, "image", "original").replace("-", "")
        revision = "rev_" + digest
        frames[digest] = {"source_id": "image_" + digest, "file_sha256": digest,
            "source_path": str(path), "destination_ref": f"sources/{digest}{path.suffix.lower()}",
            "size_bytes": path.stat().st_size, "width": image.width(), "height": image.height(),
            "rgba_sha256": hashlib.sha256(bytes(image.constBits())).hexdigest(),
            "asset_id": asset, "asset_revision_id": revision, "source_frame_ordinal": 0,
            "binding_ref": f"{asset}@{revision}", "frame_ref": f"{asset}@{revision}:0",
            "label": source.label, "origins": [origin]}
    return list(frames.values())


# Only declared material-reference fields are relocated. Historical execution
# context, user prose, Python source and arbitrary string values are untouched.
_MATERIAL_FIELDS = {"artifact_ref", "ref", "path", "image_path", "source_image_ref",
                    "base_screenshot_path", "cv_metadata_path", "mask_path", "preview_path"}


def relocate_materials(value, origin: MergeOrigin, destination_root: str):
    old_root = origin.payload["artifact_root"]
    artifact_map = {rel: item["destination_ref"] for rel, item in origin.artifacts.items()}
    path_map = {f"{old_root}/{rel}": f"{destination_root}/{dest}" for rel, dest in artifact_map.items()}
    path_map.update({str((origin.input.path.parent / old_root / rel).resolve()): dest
                     for rel, dest in [(r, f"{destination_root}/{d}") for r, d in artifact_map.items()]})

    def visit(item):
        if isinstance(item, list):
            return [visit(child) for child in item]
        if not isinstance(item, dict):
            return deepcopy(item)
        result = {}
        for key, child in item.items():
            if key in {"agent_region", "cv_metadata", "cv_compute_lifecycle"}:
                result[key] = deepcopy(child)
            elif key in _MATERIAL_FIELDS and isinstance(child, str):
                normalized = child.replace("\\", "/")
                result[key] = path_map.get(child, path_map.get(normalized,
                    artifact_map.get(normalized, child)))
            else:
                result[key] = visit(child)
        return result
    return visit(value)


def make_timeline(origins, project_dir: Path, artifact_root: str, project_id: str, extra_frames=()):
    sources, clips = [], []
    for origin in origins:
        for frame in origin.source_frames:
            index = len(sources)
            path = str(project_dir / artifact_root / frame["destination_ref"])
            clip_id = "clip_" + stable_id(origin.namespace, "clip", frame["source_id"]).replace("-", "")
            source = MediaSourceSpec(kind="image_file", path=path,
                asset_id=frame["asset_id"], asset_revision_id=frame["asset_revision_id"],
                clip_id=clip_id, frame_count=1, segment_frame_count=1,
                width=frame["width"], height=frame["height"],
                fingerprint_algorithm="sha256", fingerprint_digest=frame["file_sha256"],
                fingerprint_size_bytes=origin.artifacts[frame["artifact_ref"]]["size_bytes"],
                fingerprint_verification_level="content_verified")
            sources.append(source)
            clips.append(TimelineMediaClip(clip_id, source.asset_id, source.asset_revision_id,
                index, source.kind, path, index, index, 1,
                f"{origin.input.branch} / {origin.input.label or origin.input.path.stem} / {frame['source_id']}",
                width=source.width, height=source.height).to_dict())
    for frame in extra_frames:
        index = len(sources)
        path = str(project_dir / artifact_root / frame["destination_ref"])
        clip_id = "clip_" + stable_id(project_id, "extra", frame["file_sha256"]).replace("-", "")
        source = MediaSourceSpec(kind="image_file", path=path,
            asset_id=frame["asset_id"], asset_revision_id=frame["asset_revision_id"], clip_id=clip_id,
            frame_count=1, segment_frame_count=1, width=frame["width"], height=frame["height"],
            fingerprint_algorithm="sha256", fingerprint_digest=frame["file_sha256"],
            fingerprint_size_bytes=frame["size_bytes"], fingerprint_verification_level="content_verified")
        sources.append(source)
        clips.append(TimelineMediaClip(clip_id, source.asset_id, source.asset_revision_id,
            index, source.kind, path, index, index, 1, frame["label"],
            width=source.width, height=source.height).to_dict())
    return build_project_timeline_state(sources=sources, clips=clips, frame_count=len(sources),
        current_frame=0, timeline_id="timeline_" + project_id.replace("-", ""), timeline_revision=1)
