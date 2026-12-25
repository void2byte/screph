"""Portable, content-addressed reference images owned by the project store.

Only finite image-reference parameters use this URI. Encoded bytes are frozen
before worker dispatch; algorithms receive decoded pixels, never model paths.
"""
from __future__ import annotations

import hashlib
import re
import struct

from project_core.paths import resolve_artifact_ref, resolve_project_artifact_root
from project_core.storage import ArtifactStore, AtomicStoreSourceChangedError
from project_core.storage_import import ImmutableImport


PREFIX = "screph-cv-reference:"
# Per reference: bounded read and decode (a small PNG may claim huge pixels).
# The project's inventory as a whole has no count or size limit: its files are
# the project's own data, processed one at a time, and refusing Save over them
# loses unsaved work.
MAX_BYTES = 16 * 1024 * 1024
MAX_PIXELS = 2048 * 2048
PIXELS_KEY = "_screph_reference_images"
METHOD_PARAMETERS = {
    "Template-Match": "template_path",
    "Feature-Match": "reference_path",
    "Before-After-Diff": "reference_path",
    "Align-To-Reference": "reference_path",
}


def reference_digest(uri):
    if not isinstance(uri, str) or not re.fullmatch(PREFIX + "[a-f0-9]{64}", uri):
        raise ValueError("cv.reference_uri_invalid")
    return uri[len(PREFIX):]


def artifact_ref(uri):
    return "cv/reference_images/" + reference_digest(uri) + ".png"


def reference_uris(params):
    return tuple(sorted({value for key, value in params.items()
        if key in {"template_path", "reference_path"} and isinstance(value, str) and value.startswith(PREFIX)}))


def project_store(project_dir, artifact_root):
    if not project_dir or not artifact_root:
        raise ValueError("cv.reference_saved_project_required")
    return ArtifactStore(resolve_project_artifact_root(project_dir, artifact_root, require_exists=True))


def store_for_canvas(canvas):
    if not canvas.current_project_file_path:
        raise ValueError("cv.reference_saved_project_required")
    manager = canvas.data_manager
    return project_store(manager.current_project_dir, manager.current_artifact_root_rel)


def validate_reference_bytes(uri, data):
    if not isinstance(data, bytes) or not data or len(data) > MAX_BYTES:
        raise ValueError("cv.reference_size_invalid")
    if hashlib.sha256(data).hexdigest() != reference_digest(uri):
        raise ValueError("cv.reference_content_changed")


def freeze_references(params, store):
    result = []
    for uri in reference_uris(params):
        data = store.read_bytes(artifact_ref(uri), max_bytes=MAX_BYTES)
        validate_reference_bytes(uri, data)
        result.append((uri, data))
    return tuple(result)


def freeze_panel_references(panel, params):
    if not reference_uris(params):
        return ()
    canvas = panel.mw.canvas_controller
    return freeze_references(params, store_for_canvas(canvas))


def with_reference_pixels(params, frozen):
    """Decode verified reference PNGs, preserving transparency for templates."""
    import cv2
    import numpy as np

    images = {}
    template_uri = params.get(METHOD_PARAMETERS["Template-Match"])
    for uri, data in frozen:
        validate_reference_bytes(uri, data)
        # Only the owner-produced PNG format is admitted. Header inspection
        # bounds decompression without requiring Qt in an exported program.
        if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
            raise ValueError("cv.reference_encoding_invalid")
        width, height = struct.unpack(">II", data[16:24])
        if not width or not height or width * height > MAX_PIXELS:
            raise ValueError("cv.reference_dimensions_invalid")
        flags = cv2.IMREAD_UNCHANGED if uri == template_uri else cv2.IMREAD_COLOR
        image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), flags)
        if image is None or image.size == 0:
            raise ValueError("cv.reference_decode_failed")
        if image.dtype == np.uint16:
            image = (image >> 8).astype(np.uint8)
        if image.ndim == 2:
            image = cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
        elif image.shape[2] == 4 and np.all(image[:, :, 3] == 255):
            image = cv2.cvtColor(image, cv2.COLOR_BGRA2BGR)
        image.setflags(write=False)
        images[uri] = image
    if set(reference_uris(params)) != set(images):
        raise ValueError("cv.reference_snapshot_incomplete")
    return {**params, PIXELS_KEY: images} if images else dict(params)


def preserve_binding_references(binding, *, source_project_dir, source_artifact_root_rel,
                                destination_store, write_report, retained=frozenset()):
    """Retain the images of one binding; ``retained`` is this save's inventory result."""
    if not isinstance(binding, dict):
        return
    uris = [uri for uri in reference_uris(binding.get("params") or {}) if uri not in retained]
    if not uris:
        return
    source = project_store(source_project_dir, source_artifact_root_rel)
    for uri in uris:
        data = _reference_data(source, uri)
        if destination_store.has_artifact(artifact_ref(uri)):
            validate_reference_bytes(uri, destination_store.read_bytes(artifact_ref(uri), max_bytes=MAX_BYTES))
            continue
        record = destination_store.write_bytes(artifact_ref(uri), data, media_type="image/png",
            file_ext="png", producer="cv.reference.preserve")
        write_report.add_artifact("cv_reference_image", record, role="cv_reference_image")


def preserve_reference_inventory(*, source_project_dir, source_artifact_root_rel,
                                 destination_store, write_report, check_current=None):
    """Retain published reference drafts across artifact-generation rotation.

    Reference publication belongs to this project asset namespace even
    before a Canvas binding refers to it. Save must not discard that draft's
    only image while its editor still owns the portable URI.

    Returns the URIs whose exact bytes the destination now holds. Images are
    copied by one bulk import: hundreds of small files written one by one
    re-established the store context for each and took most of a large Save.
    """
    if not source_project_dir or not source_artifact_root_rel:
        return frozenset()
    root = resolve_project_artifact_root(source_project_dir, source_artifact_root_rel)
    if not root.is_dir():
        return frozenset()
    directory = resolve_artifact_ref(root, "cv/reference_images")
    if not directory.is_dir():
        return frozenset()
    uris = []
    for entry in sorted(directory.iterdir()):
        if not re.fullmatch("[a-f0-9]{64}\\.png", entry.name):
            raise ValueError("cv.reference_inventory_invalid")
        if not 0 < entry.stat().st_size <= MAX_BYTES:
            raise ValueError("cv.reference_size_invalid")
        uris.append(PREFIX + entry.stem)
    target = resolve_artifact_ref(destination_store.root_dir, "cv/reference_images")
    present = {entry.name for entry in target.iterdir()} if target.is_dir() else set()
    items = []
    for uri in uris:
        ref = artifact_ref(uri)
        if ref.rpartition("/")[2] in present:
            validate_reference_bytes(uri, destination_store.read_bytes(ref, max_bytes=MAX_BYTES))
            continue
        # The file name declares the digest; the import proves it for the copy.
        items.append(ImmutableImport(ref, ref, "sha256:" + reference_digest(uri),
                                     media_type="image/png", file_ext="png"))
    try:
        records = destination_store.import_files(
            root, items, producer="cv.reference.preserve", check_current=check_current)
    except AtomicStoreSourceChangedError as exc:
        raise ValueError("cv.reference_content_changed") from exc
    for item in items:
        write_report.add_artifact("cv_reference_image", records[item.artifact_ref], role="cv_reference_image")
    return frozenset(uris)


def project_reference_resources(payload, project_dir):
    """Capture mandatory reference assets for immutable Code handoff."""
    uris = set()
    for element in payload.get("gui_elements") or ():
        binding = (element.get("properties") or {}).get("cv_compute_binding")
        if isinstance(binding, dict):
            uris.update(reference_uris(binding.get("params") or {}))
    if not uris:
        return ()
    artifact_root = str(payload.get("artifact_root") or "")
    store = project_store(str(project_dir), artifact_root)
    return tuple((uri, artifact_root + "/" + artifact_ref(uri), _reference_data(store, uri))
                 for uri in sorted(uris))


def _reference_data(store, uri):
    data = store.read_bytes(artifact_ref(uri), max_bytes=MAX_BYTES)
    validate_reference_bytes(uri, data)
    return data
