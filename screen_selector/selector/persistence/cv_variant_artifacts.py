"""The Selector artifact producer/reader for portable frame-variant studies."""

from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
import json
from typing import Any, Mapping

from project_core.storage import ArtifactStore
from screen_selector.cv.variant_lab.contracts import json_bytes
from screen_selector.cv.variant_lab.persistence import (
    LIBRARY_SCHEMA, MAX_LIBRARY_BYTES, MAX_MANIFEST_BYTES, MAX_ASSETS, validate_library,
)
from .project_cv_store import resolve_project_path

CV_VARIANT_LIBRARY_PROJECT_FIELD = "cv_variant_library"
CV_VARIANT_LIBRARY_ARTIFACT_REF = "cv/authoring/variant_library.v1.json"
CV_VARIANT_LIBRARY_SCHEMA_VERSION = LIBRARY_SCHEMA


@dataclass(frozen=True)
class CVVariantArtifactLoadResult:
    payload: dict | None = None
    artifact_ref: str = ""
    content_hash: str = ""
    error: str = ""


def write_cv_variant_project_artifact(*, artifact_store: ArtifactStore,
                                      library_payload: Mapping[str, Any], project_id: str) -> dict:
    payload, codec = validate_library(dict(library_payload))
    if payload["project_id"] != project_id:
        raise ValueError("Variant library belongs to a different project.")
    assets = {}
    for key, content in codec.assets.items():
        ref = f"cv/variants/assets/{key}.bin"
        existing = artifact_store.current_digest(ref)
        if existing is None:
            artifact_store.write_bytes(ref, content, media_type="application/octet-stream",
                                       file_ext="bin", producer="selector.cv_variants")
        elif str(existing).removeprefix("sha256:") != key:
            raise ValueError("An existing variant blob has different bytes.")
        assets[key] = {"artifact_ref": ref, "content_hash": key, "size": len(content)}
    encoded = json_bytes({**payload, "assets": assets})
    if len(encoded) > MAX_MANIFEST_BYTES:
        raise ValueError("Variant manifest exceeds its byte budget.")
    current = artifact_store.current_digest(CV_VARIANT_LIBRARY_ARTIFACT_REF)
    kwargs = dict(media_type="application/json", file_ext="json", producer="selector.cv_variants")
    if current is None:
        record = artifact_store.write_bytes(CV_VARIANT_LIBRARY_ARTIFACT_REF, encoded, **kwargs)
    else:
        record = artifact_store.replace_bytes(CV_VARIANT_LIBRARY_ARTIFACT_REF, encoded,
                                              expected_current_digest=current, **kwargs)
    return {"artifact_ref": record.artifact_ref,
            "content_hash": record.content_sha256.removeprefix("sha256:"),
            "schema_version": LIBRARY_SCHEMA, "revision": payload["revision"],
            "study_count": len(payload["studies"])}


def load_cv_variant_project_artifact(*, project_payload: Mapping[str, Any], project_dir: str,
                                     artifact_root_rel: str) -> CVVariantArtifactLoadResult:
    ref = project_payload.get(CV_VARIANT_LIBRARY_PROJECT_FIELD)
    if ref is None:
        return CVVariantArtifactLoadResult()
    try:
        if not isinstance(ref, Mapping) or set(ref) != {"artifact_ref", "content_hash", "schema_version", "revision", "study_count"}:
            raise ValueError("Invalid variant project ref.")
        if ref["artifact_ref"] != CV_VARIANT_LIBRARY_ARTIFACT_REF or ref["schema_version"] != LIBRARY_SCHEMA:
            raise ValueError("Unsupported variant project ref.")
        root = resolve_project_path(project_dir, artifact_root_rel)
        if root is None:
            raise ValueError("Variant artifact root is unavailable.")
        store = ArtifactStore(root)
        path = store.resolve_ref(ref["artifact_ref"])
        if path.stat().st_size > MAX_MANIFEST_BYTES:
            raise ValueError("Variant manifest exceeds its byte budget.")
        encoded = path.read_bytes()
        if hashlib.sha256(encoded).hexdigest() != ref["content_hash"]:
            raise ValueError("Variant manifest hash mismatch.")
        payload = json.loads(encoded)
        if len(payload["assets"]) > MAX_ASSETS:
            raise ValueError("Variant asset budget exceeded.")
        assets, total = {}, 0
        for key, item in payload["assets"].items():
            if len(key) != 64 or any(character not in "0123456789abcdef" for character in key):
                raise ValueError("Invalid variant asset digest.")
            expected_ref = f"cv/variants/assets/{key}.bin"
            if item != {"artifact_ref": expected_ref, "content_hash": key, "size": item.get("size")}:
                raise ValueError("Invalid variant asset ref.")
            blob_path = store.resolve_ref(expected_ref)
            size = blob_path.stat().st_size
            total += size
            if total > MAX_LIBRARY_BYTES or size != item["size"]:
                raise ValueError("Variant asset size mismatch or exceeded budget.")
            content = blob_path.read_bytes()
            if hashlib.sha256(content).hexdigest() != key:
                raise ValueError("Variant asset hash mismatch.")
            assets[key] = base64.b64encode(content).decode("ascii")
        payload["assets"] = assets
        validate_library(payload)
        project_id = str(dict(project_payload.get("project_info") or {}).get("project_id") or "")
        if (payload["project_id"] != project_id or payload["revision"] != ref["revision"]
                or len(payload["studies"]) != ref["study_count"]):
            raise ValueError("Variant project identity/revision mismatch.")
        return CVVariantArtifactLoadResult(payload, ref["artifact_ref"], ref["content_hash"])
    except Exception as exc:
        return CVVariantArtifactLoadResult(error=f"CV variant library unavailable: {exc}")
