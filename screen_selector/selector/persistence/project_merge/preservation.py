"""Retain imported source identities through ordinary Save/Save As rotation."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from pathlib import Path

from project_core.paths import resolve_project_artifact_root
from project_core.storage import ArtifactStore
from project_core.storage_import import ImmutableImport
from .contracts import ProjectMergeError


def _copy_materials(root, materials, destination_store, check_current):
    # One bulk import of the store owner: each material keeps its digest,
    # no-overwrite and read-back proofs; the source and staging directory
    # chains, root identity and topology lock are established once.
    destination_store.import_files(
        root,
        [ImmutableImport(ref, ref, "sha256:" + digest) for ref, digest in materials.items()],
        producer="selector.project_merge.preserve",
        check_current=check_current,
    )


def read_project_import_receipt(reference, *, source_project_dir, source_artifact_root):
    if not reference:
        return None, b"", None
    if reference.get("format") != "screph.project-merge.v1":
        raise ProjectMergeError("Unsupported project import reference")
    root = resolve_project_artifact_root(source_project_dir, source_artifact_root, require_exists=True)
    source = ArtifactStore(root)
    raw = source.read_bytes(reference["artifact_ref"], max_bytes=32 * 1024 * 1024)
    if hashlib.sha256(raw).hexdigest() != reference["sha256"]:
        raise ProjectMergeError("Project import receipt checksum mismatch")
    receipt = json.loads(raw)
    if receipt.get("format") != "screph.project-merge-receipt.v1":
        raise ProjectMergeError("Unsupported project import receipt")
    return root, raw, receipt


def preserve_project_import_materials(reference, *, source_project_dir,
                                     source_artifact_root, destination_store,
                                     destination_artifact_root, check_current=None):
    root, raw, receipt = read_project_import_receipt(reference,
        source_project_dir=source_project_dir, source_artifact_root=source_artifact_root)
    if receipt is None:
        return None
    materials = {}
    for origin in receipt["origins"]:
        for item in origin["artifacts"].values():
            materials[item["destination_ref"]] = item["sha256"]
    for frame in receipt.get("extra_frames", []):
        materials[frame["destination_ref"]] = frame["file_sha256"]
    _copy_materials(root, materials, destination_store, check_current)
    if check_current is not None:
        check_current()
    destination_store.write_bytes(reference["artifact_ref"], raw, media_type="application/json",
                                  file_ext="json", producer="selector.project_merge.preserve")
    result = deepcopy(reference)
    result["receipt_ref"] = f"{destination_artifact_root}/{reference['artifact_ref']}"
    return result


def relocate_imported_timeline(state, *, source_root, destination_root, destination_store):
    """Rebase copied project material paths; retain Capture frame/clip identity."""
    if state is None or state.kind != "media":
        return state
    from dataclasses import replace
    from screen_selector.capture.domain.project_timeline_state import normalize_project_timeline_state

    source_root, destination_root = Path(source_root).resolve(), Path(destination_root).absolute()
    def relocate(value):
        path = Path(value).resolve()
        if not path.is_relative_to(source_root):
            return value
        relative = path.relative_to(source_root).as_posix()
        if not destination_store.has_artifact(relative):
            raise ProjectMergeError(f"Imported timeline material was not retained: {relative}")
        return str(destination_root / relative)
    with destination_store.pinned_batch():
        sources = tuple(replace(source, path=relocate(source.path),
            resolved_frame_paths=tuple(relocate(path) for path in source.resolved_frame_paths)) for source in state.sources)
    clips = tuple(dict(clip, source_path=source.path) for clip, source in zip(state.clips, sources))
    return normalize_project_timeline_state(replace(state, sources=sources, clips=clips))
