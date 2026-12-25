"""Canvas objects for agents: the lookup by a reference and pixel-free rows."""

from copy import deepcopy

from screen_selector.selector.application.authoring.frame_scope import parse_source_frame_ref
from screen_selector.selector.domain.selection_subject import SelectionSubjectKind


# A row carries this much of the human-written description.
DESCRIPTION_LIMIT = 1000
_STORES = {"element": "elements_cache", "feature": "features_cache",
           "edge": "edges_map", "group": "markup_groups_map"}

INSPECT_OBJECTS_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "object_kind": {"type": "string", "enum": ["all", "element", "feature", "edge"]},
        "offset": {"type": "integer", "minimum": 0},
        "expected_revision": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
    },
}


class ElementCommandError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def object_key(kind, item) -> str:
    """The identity that outlives the open project's numbering.

    An element also has a short number, unique in the open project only. A
    feature, a relation and a group have one permanent ID, used as both.
    """
    return str(item.uuid_val if kind == "element" else item.id)


def object_item(canvas, kind, identity):
    """The object with this short number, or None."""
    return getattr(canvas, _STORES[kind]).get(identity)


def object_numbers(canvas, kind) -> dict[str, list[str]]:
    """Short numbers of all objects of a kind by their permanent key.

    A key belongs to one object; a project assembled by hand may repeat it.
    """
    numbers = {}
    for identity, item in getattr(canvas, _STORES[kind]).items():
        numbers.setdefault(object_key(kind, item), []).append(identity)
    return numbers


def resolve_objects(canvas, kind, references) -> tuple[str, ...]:
    """Short numbers of the objects named by their short number or permanent key.

    The only lookup of a Canvas object by a reference from outside. The match
    is exact: a deleted object, a key of another project or a name is refused.
    """
    items = getattr(canvas, _STORES[kind])
    keys = None
    found, missing = [], []
    for reference in references:
        if reference in items:
            found.append(reference)
            continue
        if keys is None:
            keys = object_numbers(canvas, kind)
        named = keys.get(reference, ())
        if len(named) > 1:
            raise ElementCommandError(
                "ambiguous_subject",
                f"Several objects ({kind}) carry the key {reference}: numbers {', '.join(named[:10])}. "
                "Name one of them by its number.")
        (found if named else missing).append(named[0] if named else str(reference)[:160])
    if missing:
        raise ElementCommandError(
            "missing_subject",
            f"The open project has no {kind} {', '.join(missing[:10])}: it was deleted or belongs to "
            "another project. Read the objects again; use their id or key, not a name.")
    return tuple(found)


def resolve_object(canvas, kind, reference) -> str:
    return resolve_objects(canvas, kind, (reference,))[0]


def resolve_references(canvas, references) -> list[dict]:
    """``{"object_kind", "id"}`` references with the short number in place of a key."""
    named = {}
    for kind in {row["object_kind"] for row in references}:
        ids = [row["id"] for row in references if row["object_kind"] == kind]
        named[kind] = iter(resolve_objects(canvas, kind, ids))
    return [{**row, "id": next(named[row["object_kind"]])} for row in references]


def capture_manager(canvas):
    """The frame owner of the Capture attached to this Selector, or None."""
    widget = getattr(getattr(canvas, "main_window_logic", None), "screen_capture_widget", None)
    model = getattr(widget, "model", None) or getattr(getattr(widget, "controller", None), "model", None)
    return getattr(model, "frame_manager", None)


def frame_places(canvas, addresses) -> dict[str, dict]:
    """Clip and frame number of each authored frame address, in one pass over the clips.

    ``frame_index`` counts from zero, as in ``capture.seek_frame``. A frame
    placed several times reports the placement under the playhead, else the
    first one, and all its numbers; a frame outside the timeline keeps only
    its address.
    """
    refs = {ref: address for address in set(addresses)
            if (ref := parse_source_frame_ref(address)) is not None}
    manager = capture_manager(canvas) if refs else None
    placed = {}
    if manager is not None:
        for row in manager.timeline_mapping_service().project_source_refs(refs):
            placed.setdefault(refs[row.source_frame_ref], []).append((row.timeline_frame_index, row.clip_id))
    result = {}
    for address in addresses:
        places = sorted(placed.get(address, ()))
        index, clip = next((place for place in places if place[0] == manager.current_frame),
                           places[0] if places else (None, None))
        result[address] = {"frame_ref": address, "clip_id": clip, "frame_index": index}
        if len(places) > 1:
            result[address]["frame_indices"] = [place[0] for place in places[:50]]
    return result


def object_facts(canvas, objects) -> list[dict]:
    """Key, description and authored frame of each ``(kind, item)``."""
    addresses = [str((getattr(item, "properties", None) or {}).get("geometry_source_frame_ref") or "")
                 if kind != "edge" else "" for kind, item in objects]
    places = frame_places(canvas, [address for address in addresses if address])
    facts = []
    for (kind, item), address in zip(objects, addresses):
        text = str((item.description if kind == "edge" else item.description_human) or "")
        row = {"key": object_key(kind, item), "description": text[:DESCRIPTION_LIMIT]}
        if len(text) > DESCRIPTION_LIMIT:
            row["description_truncated"] = True
        if kind != "edge":
            row["placed_frame"] = places.get(address)  # agent redaction drops a key named "frame"
        facts.append(row)
    return facts


def object_rows(canvas, objects) -> list[dict]:
    """Structural metadata of ``(kind, id)`` objects; no images or artifact paths."""
    sources = {
        "element": (canvas.elements_cache, canvas.hidden_element_ids),
        "feature": (canvas.features_cache, canvas.hidden_feature_ids),
        "edge": (canvas.edges_map, canvas.hidden_edge_ids),
    }
    facts = object_facts(canvas, [(kind, sources[kind][0][identity]) for kind, identity in objects])
    rows = []
    for (kind, identity), fact in zip(objects, facts):
        items, hidden = sources[kind]
        item = items[identity]
        row = {
            "object_kind": kind, "id": identity, **fact,
            "visible": identity not in hidden,
            "locked": (SelectionSubjectKind(kind), identity) in canvas.locked_canvas_objects,
        }
        if kind == "edge":
            row.update(edge_type=item.edge_type.value,
                       source={"kind": item.source.kind.value, "id": item.source.id},
                       target={"kind": item.target.kind.value, "id": item.target.id})
        else:
            geometry = item.geometry_v1 if kind == "element" else (
                item.geometry.geometry_v1 if item.geometry is not None else None
            )
            row.update(name=item.name, geometry=None if geometry is None else {
                "type": geometry.kind.value, "bbox": geometry.bounds.to_bbox_payload(),
                "coordinate_space": geometry.coordinate_space,
                "source_revision": geometry.source_revision,
                "geometry_revision": geometry.geometry_revision,
            })
            if kind == "element":
                row.update(element_type=item.element_type.value, parent_id=item.parent_id or "")
            else:
                row["feature_kind"] = item.kind.value
                row["point"] = (
                    {"x": item.point.x, "y": item.point.y,
                     "coordinate_space": getattr(item.point.space, "value", str(item.point.space))}
                    if item.point is not None else None
                )
                row["target_point"] = (
                    {"x": item.target_point.x, "y": item.target_point.y,
                     "coordinate_space": getattr(item.target_point.space, "value", str(item.target_point.space))}
                    if item.target_point is not None else None
                )
                row["owner_element_id"] = item.owner_element_id or ""
        rows.append(row)
    return rows


def feature_data(feature) -> dict:
    """What was measured of a feature: color, statistics and the grid of its cells; no artifact paths."""
    color, summary, grid = (dict(value or {}) for value in (feature.color, feature.summary, feature.grid))
    return {
        "color": {k: deepcopy(color[k]) for k in ("rgb", "hex", "hsv") if k in color},
        "summary": {k: deepcopy(summary[k]) for k in ("area_px", "mean_rgb", "dominant_hex", "sample_count")
                    if k in summary},
        "grid": {"rows": grid.get("rows"), "cols": grid.get("cols"),
                 "cells": [{k: deepcopy(cell[k]) for k in ("row", "col", "center", "rgb", "hex") if k in cell}
                           for cell in (grid.get("cells") or [])[:100] if isinstance(cell, dict)]} if grid else {},
        "has_pattern_asset": bool(feature.asset_ref),
    }


def object_page(canvas, *, object_kind, offset, limit, revision):
    sources = {"element": canvas.elements_cache, "feature": canvas.features_cache, "edge": canvas.edges_map}
    keys = [(kind, identity) for kind, items in sources.items()
            if object_kind in {"all", kind} for identity in sorted(items)]
    rows = object_rows(canvas, keys[offset:offset + limit])
    end = offset + len(rows)
    return {
        "revision": revision, "object_kind": object_kind,
        "counts": {kind: len(items) for kind, items in sources.items()},
        "total_count": len(keys), "offset": offset, "displayed_count": len(rows),
        "objects": rows, "next_offset": end if end < len(keys) else None,
        "units": "source_image_pixels",
    }
