"""Publish and verify the CV material used by all result-project consumers.

The canonical authoring project remains the input authority. Source bundles are
immutable artifacts; cv_delivery.json is a derived, publish-last index. Nothing
in this module executes a CV operation or imports delivered Python.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Mapping

from project_core.storage import ArtifactStore
from screen_selector.cv.delivery_contracts import project_cv_delivery_profile

CV_DELIVERY_INDEX_NAME = "cv_delivery.json"
CV_DELIVERY_INDEX_VERSION = "screph.cv_code_delivery.v1"
MAX_DELIVERY_BYTES = 64 * 1024 * 1024
MAX_DELIVERY_FILES = 512
MAX_INDEX_BYTES = 4 * 1024 * 1024


class CVProjectDeliveryError(ValueError):
    pass


@dataclass(frozen=True)
class CVDeliveredFile:
    source: Path
    source_ref: str
    target_ref: str
    sha256: str
    size_bytes: int
    media_type: str
    semantic_role: str


@dataclass(frozen=True)
class CVProjectDelivery:
    index_path: Path
    index: dict
    files: tuple[CVDeliveredFile, ...]
    index_sha256: str

    @property
    def mode(self) -> str:
        return self.index["mode"]

    def read_source_files(self) -> dict[str, bytes]:
        """Capture exact source bytes for a working copy, rejecting late changes."""
        result = {}
        for item in self.files:
            data = _read(item.source, MAX_DELIVERY_BYTES)
            if len(data) != item.size_bytes or _hash(data) != item.sha256:
                raise CVProjectDeliveryError(f"CV source changed before materialization: {item.target_ref}")
            result[item.target_ref] = data
        return result


def _json_bytes(value) -> bytes:
    return (json.dumps(value, sort_keys=True, ensure_ascii=False,
                       separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def safe_delivery_path(root: Path, ref: str) -> Path:
    if not isinstance(ref, str) or not ref or "\\" in ref:
        raise CVProjectDeliveryError("CV resource requires a relative POSIX path")
    parts = ref.split("/")
    if any(not p or p in {".", ".."} or p.endswith((".", " "))
           or any(c in p for c in '<>:"|?*') or any(ord(c) < 32 for c in p)
           or PureWindowsPath(p).is_reserved() for p in parts):
        raise CVProjectDeliveryError(f"Unsafe CV resource path: {ref!r}")
    base = Path(root).absolute()
    if base.is_symlink() or base.is_junction():
        raise CVProjectDeliveryError("CV resource root must not be a link")
    target = base
    for part in parts:
        target = target / part
        if target.is_symlink() or target.is_junction():
            raise CVProjectDeliveryError(f"CV resource path contains a link: {ref}")
    if not target.resolve().is_relative_to(base.resolve()):
        raise CVProjectDeliveryError("CV resource escapes project root")
    return target


def _read(path: Path, limit: int) -> bytes:
    if path.is_symlink() or path.is_junction() or not path.is_file() or path.stat().st_nlink != 1:
        raise CVProjectDeliveryError(f"CV resource is unavailable: {path.name}")
    with path.open("rb") as stream:
        size = os.fstat(stream.fileno()).st_size
        if size > limit:
            raise CVProjectDeliveryError(f"CV resource exceeds its byte limit: {path.name}")
        data = stream.read(size + 1)
        if os.fstat(stream.fileno()).st_size != size or len(data) != size:
            raise CVProjectDeliveryError(f"CV resource changed while reading: {path.name}")
    return data


def _artifact_store(project_path: Path, payload: Mapping) -> tuple[ArtifactStore, str]:
    ref = payload.get("artifact_root")
    root = safe_delivery_path(project_path.parent, ref)
    return ArtifactStore(root), ref


def _publish_immutable(store: ArtifactStore, ref: str, data: bytes, media_type: str) -> None:
    try:
        store.write_bytes(ref, data, media_type=media_type, producer="selector.cv_code_delivery")
    except FileExistsError:
        # Shared closures and repeat saves intentionally resolve the same CAS
        # object. Existing bytes must match exactly; corruption is never repaired
        # by overwriting immutable history.
        if _read(store.resolve_ref(ref), MAX_DELIVERY_BYTES) != data:
            raise CVProjectDeliveryError(f"Immutable CV source has changed: {ref}")


def build_cv_project_delivery(project_path: str | Path, *, native_payload: dict[str, bytes] | None = None) -> CVProjectDelivery:
    from .current_project_lock import current_project_lock

    path = Path(project_path).absolute()
    with current_project_lock(path):
        return _build_cv_project_delivery(path, native_payload=native_payload)


def update_project_cv_delivery_profile(project_path: str | Path, profile_payload: Mapping) -> None:
    from screen_selector.cv.delivery_contracts import CVDeliveryProfile
    from .current_project_lock import current_project_lock
    from .result_project_adapter import _atomic_write_json

    profile = CVDeliveryProfile.from_dict(profile_payload)
    path = Path(project_path).absolute()
    with current_project_lock(path):
        payload = json.loads(_read(path, 32 * 1024 * 1024))
        if payload.get("json_role") != "canonical_project":
            raise CVProjectDeliveryError("CV delivery profile requires a canonical project")
        payload["cv_delivery"] = profile.to_dict()
        _atomic_write_json(path, payload)


def _build_cv_project_delivery(path: Path, *, native_payload: dict[str, bytes] | None = None) -> CVProjectDelivery:
    from .project_job import check_cancelled

    canonical_bytes = _read(path, 32 * 1024 * 1024)
    payload = json.loads(canonical_bytes)
    if not isinstance(payload, dict) or payload.get("json_role") != "canonical_project":
        raise CVProjectDeliveryError("CV delivery requires a canonical source project")
    profile = project_cv_delivery_profile(payload)
    project_id = str(payload.get("project_info", {}).get("project_id") or "")
    if not project_id:
        raise CVProjectDeliveryError("CV delivery requires the existing project identity")
    source_files: dict[str, bytes] = {}
    subjects = []
    requirements: set[str] = set()
    if profile.mode == "code":
        from screen_selector.cv.code_export import generate_bundle
        from screen_selector.cv.code_export.project_subjects import capture_project_subjects

        captured = capture_project_subjects(payload, project_dir=path.parent)
        for subject in captured:
            check_cancelled()
            bundle = generate_bundle(subject, native_payload=native_payload)
            if not bundle.ready:
                raise CVProjectDeliveryError("; ".join(str(i) for i in bundle.issues))
            manifest = dict(bundle.manifest)
            package = str(manifest["package_name"])
            if not package.isidentifier() or not package.startswith("cv_"):
                raise CVProjectDeliveryError("Invalid generated CV package name")
            prefix = f"cv_methods/{package}"
            for name, data in bundle.files.items():
                safe_delivery_path(path.parent, name)
                target = f"{prefix}/{name}"
                if target in source_files or not isinstance(data, bytes):
                    raise CVProjectDeliveryError("Duplicate or invalid generated CV file")
                source_files[target] = data
            requirements.update(bundle.requirements)
            subjects.append({
                "subject_id": subject.subject_id,
                "package_name": package,
                "entrypoint": f"cv_methods.{package}.pipeline:run",
                "manifest_ref": f"{prefix}/manifest.json",
                "verification_status": "not_verified",
            })
        if subjects:
            registry = ['"""Configured CV operations. Each callable accepts its declared source image."""']
            for position, item in enumerate(subjects):
                registry.append(f"from .{item['package_name']}.pipeline import run as _run_{position}")
            registry.append("CV_METHODS = {")
            for position, item in enumerate(subjects):
                registry.append(f"    {item['subject_id']!r}: _run_{position},")
            registry.append("}")
            source_files["cv_methods/__init__.py"] = ("\n".join(registry) + "\n").encode("utf-8")
    if len(source_files) > MAX_DELIVERY_FILES or sum(map(len, source_files.values())) > MAX_DELIVERY_BYTES:
        raise CVProjectDeliveryError("CV source package exceeds its delivery budget")
    identity = {
        "schema_version": CV_DELIVERY_INDEX_VERSION,
        "project_id": project_id,
        "canonical_sha256": _hash(canonical_bytes),
        "profile": profile.to_dict(),
        "subjects": subjects, "requirements": sorted(requirements),
        "files": {name: _hash(data) for name, data in sorted(source_files.items())},
    }
    generation_id = _hash(_json_bytes(identity))
    store, artifact_root = _artifact_store(path, payload)
    records = []
    for name, data in sorted(source_files.items()):
        check_cancelled()
        media = "application/octet-stream" if name.endswith(".so") else "text/x-python" if name.endswith(".py") else "application/json" if name.endswith(".json") else "text/plain"
        role = "cv_dependencies" if name.endswith(".so") else "cv_method_code" if name.endswith(".py") else "cv_code_manifest" if name.endswith("manifest.json") else "cv_code_resource"
        # Flat content addressing avoids duplicating the package tree below a
        # long Windows project path and deduplicates shared algorithm sources.
        artifact_ref = f"cv_code/objects/{_hash(data)}"
        _publish_immutable(store, artifact_ref, data, media)
        records.append({
            "source_ref": f"{artifact_root}/{artifact_ref}",
            "target_ref": name, "sha256": _hash(data), "size_bytes": len(data),
            "media_type": media, "semantic_role": role,
        })
    index = {
        "schema_version": CV_DELIVERY_INDEX_VERSION,
        "json_role": "cv_code_delivery_index",
        "project_id": project_id,
        "generation_id": generation_id,
        "canonical_sha256": identity["canonical_sha256"],
        "mode": profile.mode, "profile": profile.to_dict(),
        "coverage": "complete", "subjects": subjects,
        "requirements": sorted(requirements), "files": records,
    }
    data = _json_bytes(index)
    if len(data) > MAX_INDEX_BYTES:
        raise CVProjectDeliveryError("CV delivery index exceeds its byte limit")
    # Check the frozen authority immediately before making the new index visible.
    check_cancelled()
    if _read(path, 32 * 1024 * 1024) != canonical_bytes:
        raise CVProjectDeliveryError("Project changed while producing CV delivery")
    _publish_immutable(store, f"cv_code/generations/{generation_id}.json", data, "application/json")
    from .result_project_adapter import _atomic_write_json

    index_path = safe_delivery_path(path.parent, CV_DELIVERY_INDEX_NAME)
    _atomic_write_json(index_path, index)
    return load_cv_project_delivery(path)


def load_cv_project_delivery(project_path: str | Path) -> CVProjectDelivery:
    """Read a complete exact generation; never regenerate during resource access."""
    path = Path(project_path).absolute()
    canonical_bytes = _read(path, 32 * 1024 * 1024)
    payload = json.loads(canonical_bytes)
    if not isinstance(payload, dict) or payload.get("json_role") != "canonical_project":
        raise CVProjectDeliveryError("CV delivery requires a canonical source project")
    profile = project_cv_delivery_profile(payload)
    index_path = safe_delivery_path(path.parent, CV_DELIVERY_INDEX_NAME)
    index_bytes = _read(index_path, MAX_INDEX_BYTES)
    index = json.loads(index_bytes)
    fields = {"schema_version", "json_role", "project_id", "generation_id",
              "canonical_sha256", "mode", "profile", "coverage", "subjects", "requirements", "files"}
    if not isinstance(index, dict) or set(index) != fields:
        raise CVProjectDeliveryError("Invalid CV delivery index fields")
    if (index["schema_version"] != CV_DELIVERY_INDEX_VERSION
            or index["json_role"] != "cv_code_delivery_index"
            or index["coverage"] != "complete"
            or index["mode"] != profile.mode or index["profile"] != profile.to_dict()
            or index["canonical_sha256"] != _hash(canonical_bytes)
            or index["project_id"] != payload.get("project_info", {}).get("project_id")):
        raise CVProjectDeliveryError("CV delivery is stale or has an invalid contract")
    if (not isinstance(index["files"], list) or len(index["files"]) > MAX_DELIVERY_FILES
            or not isinstance(index["subjects"], list)
            or not isinstance(index["requirements"], list)
            or any(not isinstance(r, str) for r in index["requirements"])):
        raise CVProjectDeliveryError("Invalid CV delivery inventory")
    if profile.mode == "parameters" and (index["files"] or index["subjects"] or index["requirements"]):
        raise CVProjectDeliveryError("Parameter mode cannot select executable CV sources")
    entries=[]; names=set(); total=0
    for item in index["files"]:
        if not isinstance(item, dict) or set(item) != {"source_ref", "target_ref", "sha256", "size_bytes", "media_type", "semantic_role"}:
            raise CVProjectDeliveryError("Invalid CV source descriptor")
        target = item["target_ref"]
        safe_delivery_path(path.parent, target)
        if not target.startswith("cv_methods/") or target.casefold() in names:
            raise CVProjectDeliveryError("Invalid or duplicate CV destination")
        names.add(target.casefold())
        if item["source_ref"] != f"{payload['artifact_root']}/cv_code/objects/{item['sha256']}":
            raise CVProjectDeliveryError("CV file does not belong to its generation")
        source = safe_delivery_path(path.parent, item["source_ref"])
        data = _read(source, MAX_DELIVERY_BYTES)
        total += len(data)
        if total > MAX_DELIVERY_BYTES or type(item["size_bytes"]) is not int or len(data) != item["size_bytes"] or _hash(data) != item["sha256"]:
            raise CVProjectDeliveryError("CV source integrity verification failed")
        media = "application/octet-stream" if target.endswith(".so") else "text/x-python" if target.endswith(".py") else "application/json" if target.endswith(".json") else "text/plain"
        if item["media_type"] != media:
            raise CVProjectDeliveryError("CV source media type mismatch")
        role = "cv_dependencies" if target.endswith(".so") else "cv_method_code" if target.endswith(".py") else "cv_code_manifest" if target.endswith("manifest.json") else "cv_code_resource"
        if item["semantic_role"] != role:
            raise CVProjectDeliveryError("CV source semantic role mismatch")
        entries.append(CVDeliveredFile(source=source, **item))
    identity = {
        "schema_version": CV_DELIVERY_INDEX_VERSION,
        "project_id": index["project_id"], "canonical_sha256": index["canonical_sha256"],
        "profile": index["profile"], "files": {f.target_ref: f.sha256 for f in entries},
        "subjects": index["subjects"], "requirements": index["requirements"],
    }
    if _hash(_json_bytes(identity)) != index["generation_id"]:
        raise CVProjectDeliveryError("CV generation identity mismatch")
    for subject in index["subjects"]:
        if (not isinstance(subject, dict) or set(subject) != {
                "subject_id", "package_name", "entrypoint", "manifest_ref", "verification_status"}
                or str(subject["manifest_ref"]).casefold() not in names
                or subject["verification_status"] != "not_verified"):
            raise CVProjectDeliveryError("CV subject has an incomplete source package")
    return CVProjectDelivery(index_path, index, tuple(entries), _hash(index_bytes))
