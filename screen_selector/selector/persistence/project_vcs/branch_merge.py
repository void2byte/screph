"""Merge two branches of one Selector project: canonical document and timeline state.

The merge is explicit: an agent runs it at a point it chooses, reads the report,
opens the result in Screph and commits it. Identity, not position, pairs items:
elements by ``uuid_val``, other collections by ``id``, clips by ``clip_id``.
Changes to different items, or to different fields of one item, are combined.
Everything else is a conflict and the merge writes nothing until the caller
picks a side for that subject.

Elements created on both branches may share a numeric ID. Elements new in
"theirs" then receive new IDs, and every typed element reference of that
branch is moved with them before merging. Element names are not changed;
programs find elements by name, so a name created twice is reported.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field

from .source_usage import merge_source_images
from .three_way import MISSING, Conflict, MergeContext, merge_keyed, merge_ordered_set, merge_value


class BranchMergeError(ValueError):
    """The branches cannot be merged by identity (different projects, formats)."""


COLLECTIONS = (
    ("gui_elements", "uuid_val", lambda e: f"element {e['id']}"),
    ("edges", "id", lambda e: f"edge {e['id']}"),
    ("source_images", "id", lambda e: f"source_image {e['id']}"),
    ("image_features", "id", lambda e: f"feature {e['id']}"),
    ("markup_groups", "id", lambda e: f"group {e['id']}"),
    ("feature_matches", "id", lambda e: f"feature_match {e['id']}"),
)
SPECIAL = {name for name, *_ in COLLECTIONS} | {"canvas_object_state"}
# Canvas and capture state of the session that saved last, write reports and
# timestamps. When both branches changed them, ours stays (Save refreshes them).
VOLATILE = ("project_info.annotation_timestamp", "project_info.annotator_version", "metadata",
            "capture_context", "context", "coordinate_contract", "timeline_selection",
            "canvas_layer_state", "save_profile", "cv_delivery")
# Keys whose value is an element ID by contract (typed fields, not free text).
ELEMENT_REF_KEYS = frozenset({"element_id", "owner_element_id", "selection_area_id",
                              "branch_element_id", "last_roi_element_id"})
PROVENANCE_KEYS = frozenset({"project_import"})


@dataclass
class BranchMergeOutcome:
    payload: dict
    timeline: dict | None
    conflicts: list
    report: dict = field(default_factory=dict)

    @property
    def ok(self):
        return not self.conflicts


def merge_project_branches(base: dict, ours: dict, theirs: dict, *, timelines=(None, None, None),
                           resolutions: dict | None = None) -> BranchMergeOutcome:
    """Three-way merge; ``resolutions`` maps a subject ("element 1173") to "ours"/"theirs"."""
    resolutions = dict(resolutions or {})
    _check_same_project(base, ours, theirs)
    source_documents = base, ours, theirs
    theirs = deepcopy(theirs)
    base_tl, ours_tl, theirs_tl = (deepcopy(t) if t is not None else None for t in timelines)
    remap = _element_id_remap(base, ours, theirs)
    if remap:
        _remap_elements(theirs, remap)
        if theirs_tl is not None:
            _walk_element_refs(theirs_tl, remap)

    conflicts: list[Conflict] = []
    report = {"added": {}, "changed": {}, "deleted": {}, "renumbered": remap, "kept_ours": [], "warnings": []}
    result = {}
    for key in list(ours) + [k for k in theirs if k not in ours]:
        if key in SPECIAL:
            continue
        subject = f"field {key}"
        choice = resolutions.pop(subject, None)
        if choice in ("ours", "theirs"):
            value = (ours if choice == "ours" else theirs).get(key, MISSING)
        else:
            context = MergeContext(subject)
            value = merge_value(base.get(key, MISSING), ours.get(key, MISSING), theirs.get(key, MISSING),
                                key, context)
            for conflict in context.conflicts:  # the merged value holds ours at a conflicting leaf
                if any(conflict.path == p or conflict.path.startswith(p + ".") for p in VOLATILE):
                    report["kept_ours"].append(conflict.path)
                else:
                    conflicts.append(conflict)
        if value is not MISSING:
            result[key] = value
    for name, identity, label in COLLECTIONS:
        if name == "source_images":
            merged = merge_source_images(*source_documents, result["gui_elements"], conflicts, resolutions)
        else:
            merged = merge_keyed(base.get(name, []), ours.get(name, []), theirs.get(name, []),
                                 key=lambda item, identity=identity: str(item[identity]), label=label,
                                 conflicts=conflicts, resolutions=resolutions,
                                 scalar_sets=frozenset({"children_ids"}) if name == "gui_elements" else frozenset())
        result[name] = merged.items
        by_key = {str(item[identity]): item for item in merged.items}
        for kind in ("added", "changed"):
            names = [_describe(by_key[k]) for k in getattr(merged, kind) if k in by_key]
            if names:
                report[kind][name] = names
        if merged.deleted:
            base_items = {str(item[identity]): item for item in base.get(name, [])}
            report["deleted"][name] = [_describe(base_items[k]) for k in merged.deleted]
    result["canvas_object_state"] = _merge_canvas_state(
        base.get("canvas_object_state", {}), ours.get("canvas_object_state", {}),
        theirs.get("canvas_object_state", {}), conflicts, resolutions)
    result = {key: result[key] for key in list(ours) + [k for k in theirs if k not in ours] if key in result}

    timeline = None
    if ours_tl is not None or theirs_tl is not None:
        timeline = merge_timeline_states(base_tl, ours_tl, theirs_tl, conflicts, resolutions, report)
    for subject in resolutions:
        conflicts.append(Conflict(subject, "", "unknown_resolution"))
    if not conflicts:
        conflicts.extend(_integrity_conflicts(result))
        report["warnings"].extend(_name_warnings(ours, theirs, result))
    report["conflicts"] = [c.as_dict() for c in conflicts]
    return BranchMergeOutcome(result, timeline, conflicts, report)


def _check_same_project(base, ours, theirs):
    def project_id(doc):
        return str((doc.get("project_info") or {}).get("project_id") or "")
    ids = {project_id(doc) for doc in (base, ours, theirs)}
    if len(ids) != 1 or not next(iter(ids)):
        raise BranchMergeError(f"Branches belong to different Screph projects: {sorted(ids)}")
    for field_name in ("json_role", "schema_version", "artifact_root"):
        values = {str(doc.get(field_name)) for doc in (base, ours, theirs)}
        if len(values) != 1:
            raise BranchMergeError(
                f"{field_name} differs between branches {sorted(values)}; open each branch in the "
                "current Screph, Save, commit, and merge again")


def _describe(item):
    name = item.get("name")
    return f"{item.get('id')} {name}" if name else str(item.get("id"))


# --- element identity -------------------------------------------------------
def _element_id_remap(base, ours, theirs):
    base_uuids = {e["uuid_val"] for e in base.get("gui_elements", [])}
    ours_uuids = {e["uuid_val"] for e in ours.get("gui_elements", [])}
    theirs_elements = theirs.get("gui_elements", [])
    new = [e for e in theirs_elements if e["uuid_val"] not in base_uuids and e["uuid_val"] not in ours_uuids]
    new_uuids = {e["uuid_val"] for e in new}
    taken = {str(e["id"]) for e in ours.get("gui_elements", [])}
    taken |= {str(e["id"]) for e in theirs_elements if e["uuid_val"] not in new_uuids}
    numbers = [int(i) for doc in (base, ours, theirs) for i in (str(e["id"]) for e in doc.get("gui_elements", []))
               if i.isdigit()]
    next_id = max(numbers, default=0) + 1
    remap = {}
    for element in new:
        old = str(element["id"])
        if old in taken:
            remap[old] = str(next_id)
            next_id += 1
        taken.add(remap.get(old, old))
    return remap


def _remap_elements(doc, remap):
    def move(value):
        return remap.get(str(value), value) if value not in (None, "") else value
    for element in doc.get("gui_elements", []):
        old = str(element["id"])
        element["id"] = move(element["id"])
        if str(element.get("display_id")) == old:
            element["display_id"] = element["id"]
        element["parent_id"] = move(element.get("parent_id"))
        element["children_ids"] = [move(child) for child in element.get("children_ids", [])]
    for edge in doc.get("edges", []):
        for end in ("source", "target"):
            if edge[end].get("kind") == "element":
                edge[end]["id"] = move(edge[end]["id"])
    for group in doc.get("markup_groups", []):
        for member in group.get("members", []):
            if member.get("target_kind") == "element":
                member["target_ref"] = move(member["target_ref"])
    state = doc.get("canvas_object_state") or {}
    hidden = state.get("hidden_ids") or {}
    if "element" in hidden:
        hidden["element"] = [move(value) for value in hidden["element"]]
    for locked in state.get("locked_objects", []):
        if locked.get("kind") == "element":
            locked["id"] = move(locked["id"])
    _walk_element_refs(doc, remap)


def _walk_element_refs(value, remap):
    if isinstance(value, list):
        for child in value:
            _walk_element_refs(child, remap)
    elif isinstance(value, dict):
        for key, child in value.items():
            if key in PROVENANCE_KEYS:
                continue
            if key in ELEMENT_REF_KEYS and isinstance(child, str):
                value[key] = remap.get(child, child)
            else:
                _walk_element_refs(child, remap)


# --- canvas state -------------------------------------------------------------
def _merge_canvas_state(base, ours, theirs, conflicts, resolutions):
    result = dict(ours)
    hidden = {}
    base_h, ours_h, theirs_h = (s.get("hidden_ids") or {} for s in (base, ours, theirs))
    for kind in list(ours_h) + [k for k in theirs_h if k not in ours_h]:
        hidden[kind] = merge_ordered_set(base_h.get(kind, []), ours_h.get(kind, []), theirs_h.get(kind, []))
    result["hidden_ids"] = hidden
    locked = merge_keyed(base.get("locked_objects", []), ours.get("locked_objects", []),
                         theirs.get("locked_objects", []), key=lambda i: f"{i.get('kind')}:{i.get('id')}",
                         label=lambda i: f"locked {i.get('kind')}:{i.get('id')}",
                         conflicts=conflicts, resolutions=resolutions)
    result["locked_objects"] = locked.items
    for key in theirs:
        if key not in result:
            result[key] = theirs[key]
    return result


# --- timeline -----------------------------------------------------------------
def merge_timeline_states(base, ours, theirs, conflicts, resolutions, report):
    if ours is None or theirs is None:
        return deepcopy(ours if ours is not None else theirs)
    base = base or {"sources": [], "clips": [], "clip_groups": []}
    for state in (base, ours, theirs):
        if state.get("kind") == "recorded":
            raise BranchMergeError("Recorded timelines are merged by the Capture owner only; not supported here")
    if base.get("timeline_id") and len({s.get("timeline_id") for s in (base, ours, theirs)}) != 1:
        raise BranchMergeError("Timeline IDs differ between branches")
    for state in (base, ours, theirs):  # carry each clip's source identity through the merge
        sources = state.get("sources", [])
        for clip in state.get("clips", []):
            index = clip.get("source_index")
            if isinstance(index, int) and 0 <= index < len(sources):
                clip["source_index"] = ("source", sources[index].get("clip_id"))
    merged = {}
    for name, identity, scalar_sets in (("sources", "clip_id", ()), ("clips", "clip_id", ()),
                                        ("clip_groups", "group_id", ("member_clip_ids",))):
        result = merge_keyed(base.get(name, []), ours.get(name, []), theirs.get(name, []),
                             key=lambda item, identity=identity: str(item[identity]),
                             label=lambda item, name=name, identity=identity: f"timeline {name} {item[identity]}",
                             conflicts=conflicts, resolutions=resolutions, scalar_sets=frozenset(scalar_sets))
        merged[name] = result.items
        if result.added:
            report["added"]["timeline_" + name] = len(result.added)
        if result.deleted:
            report["deleted"]["timeline_" + name] = len(result.deleted)
    state = deepcopy(ours)
    state.update(merged)
    layout_timeline(state, conflicts)
    state["current_frame"] = min(int(ours.get("current_frame") or 0), max(0, state["frame_count"] - 1))
    # The revision names a clip layout: keep a branch's revision when its layout won,
    # a new one when clips of both branches were combined.
    for side in (ours, theirs):
        if [c["clip_id"] for c in side.get("clips", [])] == [c["clip_id"] for c in state["clips"]]:
            state["timeline_revision"] = side.get("timeline_revision")
            break
    else:
        state["timeline_revision"] = max(int(ours.get("timeline_revision") or 0),
                                         int(theirs.get("timeline_revision") or 0)) + 1
    return state


def layout_timeline(state, conflicts=None):
    """Recompute source indexes and the frame range of each clip in list order."""
    index = {source.get("clip_id"): position for position, source in enumerate(state.get("sources", []))}
    cursor = 0
    for clip in state.get("clips", []):
        marker = clip.get("source_index")
        if isinstance(marker, tuple):
            if marker[1] not in index:
                if conflicts is not None:
                    conflicts.append(Conflict(f"timeline clips {clip.get('clip_id')}", "source_index",
                                              "missing_source"))
                continue
            clip["source_index"] = index[marker[1]]
        count = int(clip.get("frame_count") or 0)
        clip["start_frame"], clip["end_frame"] = cursor, cursor + count - 1
        cursor += count
    state["frame_count"] = cursor
    return state


# --- result checks ---------------------------------------------------------------
def _integrity_conflicts(doc):
    found = []
    elements = doc.get("gui_elements", [])
    ids = [str(e["id"]) for e in elements]
    by_id = {str(e["id"]): e for e in elements}
    features = {str(f["id"]) for f in doc.get("image_features", [])}

    def broken(subject, detail):
        found.append(Conflict(subject, detail, "integrity"))
    for duplicate in sorted({i for i in ids if ids.count(i) > 1}):
        broken(f"element {duplicate}", "duplicate element id")
    for element in elements:
        subject = f"element {element['id']}"
        parent = element.get("parent_id")
        if parent not in (None, ""):
            if str(parent) not in by_id:
                broken(subject, f"parent {parent} does not exist")
            elif str(element["id"]) not in [str(c) for c in by_id[str(parent)].get("children_ids", [])]:
                broken(subject, f"parent {parent} does not list it as a child")
        for child in element.get("children_ids", []):
            if str(child) not in by_id:
                broken(subject, f"child {child} does not exist")
            elif str(by_id[str(child)].get("parent_id")) != str(element["id"]):
                broken(subject, f"child {child} has another parent")
    targets = {"element": set(by_id), "feature": features}
    for edge in doc.get("edges", []):
        for end in ("source", "target"):
            kind, value = edge[end].get("kind"), str(edge[end].get("id"))
            if kind in targets and value not in targets[kind]:
                broken(f"edge {edge['id']}", f"{end} {kind} {value} does not exist")
    for group in doc.get("markup_groups", []):
        for member in group.get("members", []):
            kind = member.get("target_kind")
            if kind in targets and str(member.get("target_ref")) not in targets[kind]:
                broken(f"group {group['id']}", f"member {kind} {member.get('target_ref')} does not exist")
    return found


def _name_warnings(ours, theirs, result):
    def counts(doc):
        answer = {}
        for element in doc.get("gui_elements", []):
            if element.get("name"):
                answer[element["name"]] = answer.get(element["name"], 0) + 1
        return answer
    before = (counts(ours), counts(theirs))
    return [f"element name {name!r} now used {count} times"
            for name, count in counts(result).items()
            if count > 1 and all(side.get(name, 0) <= 1 for side in before)]
