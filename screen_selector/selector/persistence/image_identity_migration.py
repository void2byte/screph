"""One-way migration of stored PNG identities to pixel identities (ADR-050).

A project written before ADR-050 identifies the images of Capture frames by the
SHA-256 of their maximum-compression PNG. The migration maps every such value to
the pixel identity of the same image. A value is mapped only when the project
itself proves which image it identifies:

* a ``source_images`` row declares ``preview_image_sha256`` for a material whose
  file SHA-256 is checked before decoding (the declaration was verified when it
  was written);
* an authored object stores the value together with ``geometry_source_frame_ref``
  and the PNG identity of that timeline frame, recomputed here the way earlier
  versions computed it, equals the value.

Unproved values stay unchanged and are reported: they did not match their frame
before the migration either. File SHA-256 values of materials are never
rewritten. Import receipts, origin evidence and save reports keep what they
recorded. This is the only place that still encodes PNG identities.
"""

from __future__ import annotations

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import hashlib
import os
from pathlib import Path
import re
from time import perf_counter
from typing import Any

from .source_material_identity import (
    IMAGE_IDENTITY_SCHEME, SourceMaterialIdentityError, decode_source_material, image_identity,
    read_verified_source_material,
)

# Fields that carry the identity of a Canvas image in authored state.
_IDENTITY_KEYS = frozenset({
    "geometry_source_sha256", "geometry_source_revision", "source_sha256", "source_identity",
    "from_source_sha256", "source_image_sha256", "source_image_hash", "preview_image_sha256",
    "canonical_source_sha256",
})
# ``revision`` is an identity only as ``geometry.source.revision``.
_REVISION_PARENTS = frozenset({"source"})
# Historical evidence keeps the values it recorded.
_SKIPPED_SUBTREES = frozenset({"project_import", "import_origins", "metadata"})
_HEX = re.compile(r"(?:sha256:)?([0-9a-f]{64})")
_UNMAPPED_LIMIT = 50


@dataclass
class ImageIdentityMigrationReport:
    mapped_values: int = 0
    replaced_fields: int = 0
    decoded_images: int = 0
    png_encodes: int = 0
    file_sha_values_kept: int = 0
    unmapped: list[dict[str, Any]] = field(default_factory=list)
    unmapped_count: int = 0
    elapsed_ms: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {"scheme": IMAGE_IDENTITY_SCHEME, "mapped_values": self.mapped_values,
                "replaced_fields": self.replaced_fields, "decoded_images": self.decoded_images,
                "png_encodes": self.png_encodes, "file_sha_values_kept": self.file_sha_values_kept,
                "unmapped_count": self.unmapped_count,
                "unmapped": list(self.unmapped), "elapsed_ms": round(self.elapsed_ms, 1)}


def needs_image_identity_migration(payload: dict) -> bool:
    return payload.get("image_identity_scheme") != IMAGE_IDENTITY_SCHEME


def _hex(value) -> str:
    match = _HEX.fullmatch(str(value or ""))
    return match.group(1) if match else ""


def _legacy_png_identities(image):
    """PNG identities earlier versions gave this decoded frame, most common first."""
    from PySide6.QtGui import QImage

    from .project_cv_store import qimage_to_png_bytes

    # Later versions of Capture normalized to RGBA8888 before hashing; earlier
    # ones hashed what QPixmap returned (RGB32 or premultiplied ARGB32).
    for fmt in (QImage.Format.Format_RGBA8888, QImage.Format.Format_ARGB32_Premultiplied,
                QImage.Format.Format_RGB32):
        yield hashlib.sha256(qimage_to_png_bytes(image.convertToFormat(fmt))).hexdigest()


def _frame_files(timeline_state) -> dict[str, Path]:
    """Frame refs of single-image timeline clips and the files that hold them."""
    files = {}
    for clip in getattr(timeline_state, "clips", ()) or ():
        if (str(clip.get("source_kind") or "") != "image_file"
                or int(clip.get("frame_count") or 0) != 1):
            continue
        asset, revision = str(clip.get("asset_id") or ""), str(clip.get("asset_revision_id") or "")
        ordinal = int(clip.get("source_start_frame") or 0)
        path = str(clip.get("source_path") or "")
        if asset and revision and path:
            files[f"{asset}@{revision}:{ordinal}"] = Path(path)
    return files


def _collect(payload, file_shas, report):
    """Old values and the images that are said to have them.

    A value equal to a material's file SHA is kept: after a save at maximum
    compression one value can be both, and a file SHA must keep its meaning.
    Such values are reported, never silently skipped.
    """
    claims = defaultdict(set)
    kept = set()
    for row in payload.get("source_images", []) or []:
        old = _hex(row.get("preview_image_sha256"))
        path, sha = str(row.get("path") or ""), _hex(row.get("sha256"))
        if old and old not in file_shas and path and sha:
            claims[("material", path, sha)].add(old)
    for section in ("gui_elements", "image_features"):
        for item in payload.get(section, []) or []:
            properties = item.get("properties") or {}
            frame_ref = str(properties.get("geometry_source_frame_ref") or "")
            if not frame_ref:
                continue
            for value in (properties.get("geometry_source_sha256"),
                          properties.get("geometry_source_revision")):
                old = _hex(value)
                if old and old not in file_shas:
                    claims[("frame", frame_ref)].add(old)
                elif old:
                    kept.add((old, frame_ref))
    report.file_sha_values_kept = len({old for old, _frame in kept})
    return claims


def _prove(source, olds, project_dir: Path, frame_files: dict[str, Path]):
    """New identity of ``source`` and the old values it proves; never raises."""
    try:
        if source[0] == "material":
            path = Path(source[1])
            path = path if path.is_absolute() else project_dir / path
            image = decode_source_material(read_verified_source_material(path, file_sha256=source[2]))
            return image_identity(image), set(olds), 0, ""
        path = frame_files.get(source[1])
        if path is None:
            return None, set(), 0, "frame_not_in_timeline"
        image = decode_source_material(Path(path).read_bytes())
        identity, proved, encodes, waiting = image_identity(image), set(), 0, set(olds)
        for legacy in _legacy_png_identities(image):
            encodes += 1
            if legacy in waiting:
                proved.add(legacy)
                waiting.discard(legacy)
            if not waiting:
                break
        return identity, proved, encodes, ""
    except (OSError, SourceMaterialIdentityError) as exc:
        return None, set(), 0, type(exc).__name__


def _rewrite(node, mapping, report, parent=""):
    if isinstance(node, dict):
        for key, value in node.items():
            if key in _SKIPPED_SUBTREES:
                continue
            if isinstance(value, str) and (
                key in _IDENTITY_KEYS or (key == "revision" and parent in _REVISION_PARENTS)
            ):
                old = _hex(value)
                if old in mapping:
                    node[key] = value.replace(old, mapping[old])
                    report.replaced_fields += 1
            else:
                _rewrite(value, mapping, report, key)
    elif isinstance(node, list):
        for value in node:
            _rewrite(value, mapping, report, parent)


def migrate_project_image_identities(payload: dict, *, project_dir, timeline_state=None,
                                     workers: int | None = None) -> ImageIdentityMigrationReport | None:
    """Rewrite proved PNG identities in ``payload`` in place.

    Returns ``None`` for a project already on the scheme. ``workers`` threads
    decode and encode frames (PNG encoding releases the GIL).
    """
    if not needs_image_identity_migration(payload):
        return None
    started = perf_counter()
    report = ImageIdentityMigrationReport()
    project_dir = Path(project_dir)
    file_shas = {_hex(row.get("sha256")) for row in payload.get("source_images", []) or []}
    file_shas.discard("")
    claims = _collect(payload, file_shas, report)
    frame_files = _frame_files(timeline_state)
    count = workers or max(1, min(6, (os.cpu_count() or 2) - 2))
    proofs, failures = defaultdict(set), {}
    with ThreadPoolExecutor(max_workers=count, thread_name_prefix="image-identity-migration") as pool:
        sources = sorted(claims)
        results = pool.map(lambda source: _prove(source, claims[source], project_dir, frame_files),
                           sources)
        for source, (identity, proved, encodes, error) in zip(sources, results):
            report.png_encodes += encodes
            if identity is None:
                failures[source] = error
                continue
            report.decoded_images += 1
            for old in proved:
                proofs[old].add(identity)
    mapping = {}
    for old in sorted({old for olds in claims.values() for old in olds}):
        found = proofs.get(old, set())
        if len(found) == 1:
            mapping[old] = next(iter(found))
            continue
        report.unmapped_count += 1
        if len(report.unmapped) < _UNMAPPED_LIMIT:
            claimants = sorted(source for source, olds in claims.items() if old in olds)
            report.unmapped.append({
                "value": old, "reason": "conflict" if found else "not_proved",
                "sources": [list(source)[:2] for source in claimants[:3]],
                "errors": sorted({failures[s] for s in claimants if s in failures}),
            })
    report.mapped_values = len(mapping)
    _rewrite(payload, mapping, report)
    for row in payload.get("source_images", []) or []:
        row.pop("preview_image_metadata", None)
    payload["image_identity_scheme"] = IMAGE_IDENTITY_SCHEME
    report.elapsed_ms = (perf_counter() - started) * 1000
    return report
