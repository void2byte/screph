"""Allowlisted owner metadata; no UI text, pixels, arbitrary properties or I/O."""

from __future__ import annotations

import hashlib
import re
from uuid import uuid4

from screen_selector.selector.domain.canvas_image_history import image_display_key
from screen_selector.selector.domain.selection_area import is_selection_area
from ui_common.context_picker.contracts import TargetRef, canonical_bytes


SPACES = frozenset({
    "screenshot_raw_px", "canvas_logical_px", "screen_physical_px",
    "screen_logical_px", "window_logical_px", "window_client_logical_px",
})
_SAFE_OWNER_ID = re.compile(r"[A-Za-z0-9_-]{1,256}")
_SESSION = uuid4().hex


def geometry_for(value, kind):
    if kind == "element":
        return value.geometry_v1
    if kind == "feature" and value.geometry is not None:
        return value.geometry.geometry_v1
    return None


def owner_value(controller, subject):
    stores = {"element": controller.elements_map, "feature": controller.features_map,
              "edge": controller.edges_map}
    kind = subject.kind.value
    value = stores.get(kind, {}).get(subject.id)
    if value is None:
        raise ValueError("The selected owner object is unavailable")
    return value


def owner_ref(controller, subject, value):
    kind = subject.kind.value
    return object_ref(controller, kind, value.uuid_val if kind == "element" else value.id)


def object_ref(controller, kind, native_id):
    if type(native_id) is not str or not _SAFE_OWNER_ID.fullmatch(native_id):
        raise ValueError("The selected object has no safe bounded owner identity")
    return _domain_ref(controller, kind, native_id, "")


def place_ref(controller, image, box):
    """A point or an area ``(x, y, width, height)`` in the pixels of an image, named by its frame or ``image_id``."""
    return _domain_ref(controller, "place", image, box)


def _domain_ref(controller, kind, native_id, detail):
    project_id = str(getattr(controller.data_manager, "current_project_id", "") or "")
    if not _SAFE_OWNER_ID.fullmatch(project_id):
        raise ValueError("The selected object has no safe bounded owner identity")
    # Numeric display IDs and geometry revisions are not whole-object identity.
    # Same canonical native tuple as navigation ObjectRef, without requiring
    # the optional Code implementation in Selector/Community composition.
    key = canonical_bytes([project_id, kind, native_id, detail]).decode("utf-8")
    return TargetRef("domain", "selector", key, project_id=project_id)


def image_id(source):
    """Identity of an image outside the timeline, without its file name."""
    key = image_display_key(source)
    # The number of a pixel buffer may belong to another image after a restart.
    return _fingerprint(f"{_SESSION}:{key}" if key.startswith("image:") else key)


def _fingerprint(value):
    # Existing strings only: do not compute a source image hash or read a file.
    return hashlib.sha256(value.encode("utf-8")).hexdigest() if isinstance(value, str) and value else ""


def context_payload(controller, view, geometry):
    source = getattr(controller, "image_source", None)
    context = getattr(controller, "image_context", None)
    source_identity = (
        getattr(source, "source_ref", "")
        or getattr(context, "source_image_sha256", "")
        or getattr(context, "source_screenshot_id", "")
        or getattr(context, "source_image_ref", "")
    )
    result = {
        "coordinate_space": getattr(geometry, "coordinate_space", "unknown"),
        "geometry_source_fingerprint": _fingerprint(getattr(geometry, "source_revision", "")),
        "source_fingerprint": _fingerprint(source_identity),
        "frame_fingerprint": _fingerprint(getattr(source, "frame_ref", "")),
        "presentation_fingerprint": _fingerprint(canonical_bytes([
            getattr(view, "pane_id", ""), getattr(view, "presentation_id", ""),
        ]).decode("utf-8")) if getattr(view, "pane_id", "") or getattr(view, "presentation_id", "") else "",
    }
    if result["coordinate_space"] not in SPACES:
        result["coordinate_space"] = "unknown"
    result["identity_status"] = "opaque" if any(
        value for key, value in result.items() if key.endswith("_fingerprint")
    ) else "unknown"
    return result


def metadata(controller, view, subject, value, source):
    kind = subject.kind.value
    geometry = geometry_for(value, kind)
    shape = None
    if geometry is not None:
        bounds = geometry.bounds
        shape = {
            "kind": geometry.kind.value,
            "bounds": {"x": bounds.left, "y": bounds.top,
                       "width": bounds.width, "height": bounds.height},
            "point_count": len(geometry.points), "closed": geometry.closed,
            "geometry_revision": geometry.geometry_revision,
        }
    relation = None
    if kind == "edge":
        relation = {"kind": value.edge_type.value,
                    "source_kind": value.source.kind.value,
                    "target_kind": value.target.kind.value}
    entity_kind = ("selection_area" if kind == "element" and is_selection_area(value)
                   else "relation" if kind == "edge" else kind)
    payload = {
        "schema": "selector-feedback.v1", "source": source,
        "object_kind": kind, "entity_kind": entity_kind,
        "revision_status": "unknown", "geometry": shape, "relation": relation,
        "selection": {"active": subject == controller.selection_subject,
                      "in_set": subject in controller.selection_set},
        "context": context_payload(controller, view, geometry),
    }
    return canonical_bytes(payload).decode("utf-8")


def freshness(controller, view, subject, value):
    """Local guard only; source paths/whole domain objects never leave this adapter."""
    geometry = geometry_for(value, subject.kind.value)
    frame = getattr(view, "presentation_frame", None)
    return (
        owner_ref(controller, subject, value),
        getattr(controller, "_project_generation", None),
        getattr(controller, "_source_revision", None),
        getattr(controller, "_context_revision", None),
        id(view), id(frame), getattr(geometry, "content_hash", ""),
        canonical_bytes(context_payload(controller, view, geometry)),
        ((value.source.ref, value.target.ref, value.edge_type.value)
         if subject.kind.value == "edge" else None),
    )
