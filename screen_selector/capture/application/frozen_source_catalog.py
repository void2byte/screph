"""Capture-owned immutable file inputs for offline temporal replay."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from time import monotonic
from typing import Mapping

from project_core.serialization import thaw_json_value
from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from .temporal_reader import ImageSequenceTemporalFrameReader, ResolvedFrameSource

CATALOG_SCHEMA = "screph.capture.replay_source_catalog.v1"
MAX_SOURCE_BYTES = 512 * 1024 * 1024


class FrozenSourceError(ValueError):
    pass


class ReplaySourceUnsupported(FrozenSourceError):
    pass


def checkpoint(cancellation=None, deadline=None):
    if cancellation is not None and cancellation.is_cancelled:
        raise FrozenSourceError("replay_cancelled")
    if deadline is not None and monotonic() >= deadline:
        raise FrozenSourceError("replay_deadline_exceeded")


def canonical_bytes(value):
    return json.dumps(thaw_json_value(value), ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(value):
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def validate_source_catalog(value: Mapping, snapshot=None):
    data = json.loads(canonical_bytes(dict(value)))
    if set(data) != {"schema_version", "input_snapshot_id", "input_order",
                     "reader_implementation_id", "color_space", "assets", "catalog_sha256"}:
        raise FrozenSourceError("replay_source_catalog_fields")
    declared = data.pop("catalog_sha256")
    if (data["schema_version"] != CATALOG_SCHEMA or data["input_order"] != "effective"
            or data["reader_implementation_id"] != ImageSequenceTemporalFrameReader.implementation_id
            or data["color_space"] != "BGR" or digest(data) != declared
            or not isinstance(data["assets"], list) or not data["assets"]):
        raise FrozenSourceError("replay_source_catalog_integrity")
    refs = set()
    assets = set()
    total = 0
    for asset in data["assets"]:
        if set(asset) != {"asset_id", "asset_revision_id", "kind", "fingerprint", "members"}:
            raise FrozenSourceError("replay_source_asset_fields")
        identity = (asset["asset_id"], asset["asset_revision_id"])
        if identity in assets or asset["kind"] not in {"image_file", "image_folder"}:
            raise FrozenSourceError("replay_source_asset_identity")
        assets.add(identity)
        fingerprint = asset["fingerprint"]
        if (set(fingerprint) != {"algorithm", "digest", "size_bytes", "verification_level"}
                or fingerprint["verification_level"] != "content_sha256"
                or fingerprint["algorithm"] != ("sha256" if asset["kind"] == "image_file" else "folder_members_sha256_v1")
                or type(fingerprint["size_bytes"]) is not int or fingerprint["size_bytes"] <= 0
                or not isinstance(fingerprint["digest"], str) or len(fingerprint["digest"]) != 64
                or any(c not in "0123456789abcdef" for c in fingerprint["digest"])):
            raise FrozenSourceError("replay_source_unverified")
        if not asset["members"]:
            raise FrozenSourceError("replay_source_members_missing")
        for member in asset["members"]:
            if set(member) != {"source_frame_ref", "artifact_ref", "sha256", "size_bytes"}:
                raise FrozenSourceError("replay_source_member_fields")
            ref = SourceFrameRef.from_dict(member["source_frame_ref"])
            sha = member["sha256"]
            size = member["size_bytes"]
            if (ref in refs or (ref.asset_id, ref.asset_revision_id) != identity
                    or type(size) is not int or size <= 0
                    or not isinstance(sha, str) or len(sha) != 64
                    or any(c not in "0123456789abcdef" for c in sha)):
                raise FrozenSourceError("replay_source_member_identity")
            suffix = Path(member["artifact_ref"]).suffix.lower()
            if (suffix not in {".png", ".jpg", ".jpeg", ".bmp"}
                    or member["artifact_ref"] != f"source_objects/{sha}{suffix}"):
                raise FrozenSourceError("replay_source_member_path")
            refs.add(ref)
            total += size
    if total > MAX_SOURCE_BYTES:
        raise FrozenSourceError("replay_source_byte_budget")
    if snapshot is not None and (data["input_snapshot_id"] != snapshot.snapshot_id
            or refs != {entry.source_frame_ref for entry in snapshot.entries}):
        raise FrozenSourceError("replay_source_snapshot_mismatch")
    data["catalog_sha256"] = declared
    return data


def verify_source_objects(catalog, store, *, cancellation=None, deadline=None):
    data = validate_source_catalog(catalog)
    for asset in data["assets"]:
        for member in asset["members"]:
            checkpoint(cancellation, deadline)
            raw = store.read_bytes(member["artifact_ref"], max_bytes=member["size_bytes"])
            if len(raw) != member["size_bytes"] or hashlib.sha256(raw).hexdigest() != member["sha256"]:
                raise FrozenSourceError("replay_source_content_mismatch")
    checkpoint(cancellation, deadline)


def freeze_source_catalog(snapshot, specs, store, *, cancellation=None, deadline=None):
    """Verify the original catalog and pin exactly the selected bytes before CV."""
    from screen_selector.capture.domain.source_fingerprint import fingerprint_file, fingerprint_folder_members
    by_asset = {spec.asset_id: spec for spec in specs}
    refs = tuple(dict.fromkeys(entry.source_frame_ref for entry in snapshot.entries))
    if not refs:
        raise ReplaySourceUnsupported("replay_source_empty")
    if not by_asset:
        raise ReplaySourceUnsupported("replay_source_captured_session_unsupported")
    selected = {}
    for ref in refs:
        spec = by_asset.get(ref.asset_id)
        if spec is None or spec.kind not in {"image_file", "image_folder"}:
            raise ReplaySourceUnsupported("replay_source_kind_unsupported")
        if spec.asset_revision_id != ref.asset_revision_id:
            raise FrozenSourceError("replay_source_revision_mismatch")
        if spec.fingerprint_verification_level != "content_sha256":
            raise ReplaySourceUnsupported("replay_source_unverified")
        selected[ref.asset_id] = spec

    def verify(spec):
        checkpoint(cancellation, deadline)
        stopped = lambda: ((cancellation is not None and cancellation.is_cancelled)
                           or (deadline is not None and monotonic() >= deadline))
        actual = (fingerprint_folder_members(spec.resolved_frame_paths, root=spec.path, is_cancelled=stopped)
                  if spec.kind == "image_folder" else fingerprint_file(spec.path, is_cancelled=stopped))
        if (actual.algorithm != spec.fingerprint_algorithm or actual.digest != spec.fingerprint_digest
                or actual.size_bytes != spec.fingerprint_size_bytes):
            raise FrozenSourceError("replay_source_content_mismatch")
        return {"algorithm": actual.algorithm, "digest": actual.digest,
                "size_bytes": actual.size_bytes, "verification_level": actual.verification_level.value}

    assets = []
    total = 0
    for spec in selected.values():
        fingerprint = verify(spec)
        members = []
        for ref in (ref for ref in refs if ref.asset_id == spec.asset_id):
            checkpoint(cancellation, deadline)
            ordinal = ref.source_frame_ordinal
            if ordinal is None or ordinal < 0:
                raise FrozenSourceError("replay_source_ordinal_missing")
            if spec.kind == "image_folder":
                if ordinal >= len(spec.resolved_frame_paths):
                    raise FrozenSourceError("replay_source_ordinal_invalid")
                path = Path(spec.resolved_frame_paths[ordinal])
            else:
                if ordinal != 0:
                    raise FrozenSourceError("replay_source_ordinal_invalid")
                path = Path(spec.path)
            suffix = path.suffix.lower()
            if suffix not in {".png", ".jpg", ".jpeg", ".bmp"}:
                raise ReplaySourceUnsupported("replay_source_encoding_unsupported")
            file_hash = fingerprint_file(
                path, is_cancelled=lambda: ((cancellation is not None and cancellation.is_cancelled)
                                           or (deadline is not None and monotonic() >= deadline)),
            )
            total += file_hash.size_bytes
            if total > MAX_SOURCE_BYTES:
                raise FrozenSourceError("replay_source_byte_budget")
            artifact_ref = f"source_objects/{file_hash.digest}{suffix}"
            if not store.has_artifact(artifact_ref):
                store.write_file(artifact_ref, path, expected_source_digest="sha256:" + file_hash.digest,
                                 max_bytes=MAX_SOURCE_BYTES, producer="capture.frozen_source_catalog")
            members.append({"source_frame_ref": ref.to_dict(), "artifact_ref": artifact_ref,
                            "sha256": file_hash.digest, "size_bytes": file_hash.size_bytes})
        verify(spec)
        assets.append({"asset_id": spec.asset_id, "asset_revision_id": spec.asset_revision_id,
                       "kind": spec.kind, "fingerprint": fingerprint, "members": members})
    catalog = {"schema_version": CATALOG_SCHEMA, "input_snapshot_id": snapshot.snapshot_id,
               "input_order": "effective", "reader_implementation_id": ImageSequenceTemporalFrameReader.implementation_id,
               "color_space": "BGR", "assets": assets}
    catalog["catalog_sha256"] = digest(catalog)
    validate_source_catalog(catalog, snapshot)
    verify_source_objects(catalog, store, cancellation=cancellation, deadline=deadline)
    return catalog


class FrozenSourceFrameResolver:
    def __init__(self, catalog, store):
        self.catalog = validate_source_catalog(catalog)
        self.store = store
        self.members = {SourceFrameRef.from_dict(member["source_frame_ref"]): (asset, member)
                        for asset in self.catalog["assets"] for member in asset["members"]}

    def resolve(self, source_frame_ref):
        try:
            asset, member = self.members[source_frame_ref]
        except KeyError as exc:
            raise FrozenSourceError("replay_source_ref_unknown") from exc
        raw = self.store.read_bytes(member["artifact_ref"], max_bytes=member["size_bytes"])
        if len(raw) != member["size_bytes"] or hashlib.sha256(raw).hexdigest() != member["sha256"]:
            raise FrozenSourceError("replay_source_content_mismatch")
        return ResolvedFrameSource(self.store.resolve_ref(member["artifact_ref"]),
                                   source_frame_ref.asset_revision_id, asset["kind"])


class FrozenImageSequenceTemporalFrameReader(ImageSequenceTemporalFrameReader):
    """Bind the existing decoder to the exact immutable Capture catalog."""

    def __init__(self, catalog, store):
        from project_core.serialization import freeze_json_mapping
        self.source_catalog = freeze_json_mapping(validate_source_catalog(catalog),
                                                  label="frozen reader source catalog",
                                                  max_depth=12, max_nodes=200_000)
        super().__init__(FrozenSourceFrameResolver(catalog, store))

    def open(self, read_spec):
        validate_source_catalog(self.source_catalog, read_spec.input_snapshot)
        super().open(read_spec)


def create_frozen_reader(catalog, store):
    verify_source_objects(catalog, store)
    return FrozenImageSequenceTemporalFrameReader(catalog, store)
