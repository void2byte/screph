"""Typed authoring identity relocation; no textual/global ID replacement."""
from __future__ import annotations

from copy import deepcopy

from screen_selector.cv.deferred_binding import validate_binding, binding_recipe_hash
from screen_selector.selector.application.authoring.cv_state import validate_lifecycle
from screen_selector.selector.domain.graph import GraphManager
from screen_selector.selector.persistence.serializers import (
    screen_element_from_dict, edge_from_dict,
    image_primitive_feature_from_dict, markup_group_from_dict,
)
from .contracts import ProjectMergeError, stable_id
from .materials import relocate_materials


def allocate_maps(origins, project_id):
    next_id = 1
    # Reserve actual graph containers first: root, category, origin snapshot.
    groups = {"root": str(next_id)}
    next_id += 1
    for branch in dict.fromkeys(o.input.branch for o in origins):
        groups["branch:" + branch] = str(next_id)
        next_id += 1
    for origin in origins:
        groups["origin:" + origin.namespace] = str(next_id)
        next_id += 1
        maps = {kind: {} for kind in ("element", "element_uuid", "feature", "edge", "group", "match", "image")}
        for element in origin.payload.get("gui_elements", []):
            identity = str(element["uuid_val"])
            if identity in maps["element_uuid"]:
                raise ProjectMergeError(f"Duplicate UUID inside source document: {origin.input.path}:{identity}")
            destination_uuid = stable_id(origin.namespace, "element", identity)
            maps["element_uuid"][identity] = destination_uuid
            for alias in {str(element["id"]), identity}:
                if alias in maps["element"] and maps["element"][alias] != str(next_id):
                    raise ProjectMergeError(f"Ambiguous element identity: {origin.input.path}:{alias}")
                maps["element"][alias] = str(next_id)
            next_id += 1
        for section, kind in (("image_features", "feature"), ("edges", "edge"),
                              ("markup_groups", "group"), ("feature_matches", "match"), ("source_images", "image")):
            for item in origin.payload.get(section, []):
                old = str(item["id"])
                if old in maps[kind]:
                    raise ProjectMergeError(f"Duplicate {kind} identity: {origin.input.path}:{old}")
                prefix = {"feature": "feat_", "image": "image_"}.get(kind, "")
                maps[kind][old] = prefix + stable_id(origin.namespace, kind, old).replace("-", "")
        origin.id_maps = maps
    return groups, next_id


def reference(origin, kind, value):
    if value is None or value == "":
        return value
    try:
        return origin.id_maps[kind][str(value)]
    except KeyError as exc:
        raise ProjectMergeError(f"Unresolved {kind} reference: {origin.input.path}:{value}") from exc


def subject_frame(origin, item, available_frames=()):
    properties = item.get("properties", {})
    ref = properties.get("geometry_source_ref") or item.get("source", {}).get("source_image_ref")
    digest = (properties.get("geometry_source_sha256") or
              item.get("geometry", {}).get("source", {}).get("revision") or "").removeprefix("sha256:")
    candidates = [f for f in origin.source_frames if ref in (f["source_ref"], f["binding_ref"], f["source_id"])] if ref else []
    if not candidates and digest:
        candidates = [f for f in origin.source_frames if digest in (f["file_sha256"], f["preview_sha256"])]
    if not candidates and digest:
        candidates = [f for f in available_frames if digest in (f["file_sha256"], f["preview_sha256"])]
        if candidates:
            issue = {"severity": "info", "code": "cross_origin_source_resolved",
                "origin": str(origin.input.path), "subject_id": str(item["id"]),
                "source_sha256": digest, "destination_frame_ref": candidates[0]["frame_ref"]}
            if issue not in origin.issues:
                origin.issues.append(issue)
    if not candidates:
        raise ProjectMergeError(f"Authored source cannot be resolved: {origin.input.path}:{item.get('id')}:{ref}:{digest}")
    if len(candidates) > 1:
        if len({(f["file_sha256"], f["preview_sha256"]) for f in candidates}) > 1:
            raise ProjectMergeError(f"Ambiguous authored source: {origin.input.path}:{item.get('id')}")
        primary = [f for f in candidates if f["is_primary"]]
        if len(primary) == 1:
            return primary[0]
    return candidates[0]


def source_properties(frame):
    return {"geometry_source_ref": frame["binding_ref"],
            "geometry_source_frame_ref": frame["frame_ref"],
            "geometry_source_revision": frame["preview_sha256"],
            "geometry_source_sha256": frame["preview_sha256"]}


def bind_subject(item, frame, origin, project_path):
    props = item.setdefault("properties", {})
    old = deepcopy(props)
    props.update(source_properties(frame))
    if item.get("geometry"):
        item["geometry"]["source"]["revision"] = frame["preview_sha256"]
    props["project_import"] = {
        "origin_project_id": origin.payload["project_info"]["project_id"],
        "origin_document_sha256": origin.digest, "origin_subject_id": str(item["id"]),
        "origin_source_ref": old.get("geometry_source_ref", ""),
        "origin_frame_ref": old.get("geometry_source_frame_ref", ""),
        "origin_source_sha256": old.get("geometry_source_sha256", ""),
        "source_file_sha256": frame["file_sha256"],
    }
    binding = props.get("cv_compute_binding")
    if binding is not None:
        binding = validate_binding(binding)
        if binding["presentation_id"] or binding["presentation_recipe_hash"]:
            raise ProjectMergeError("Derived-presentation bindings require their own material import")
        old_binding = deepcopy(binding)
        binding.update(source_ref=frame["binding_ref"], source_sha256="sha256:" + frame["preview_sha256"])
        props["cv_compute_binding"] = validate_binding(binding)
        lifecycle = props.get("cv_compute_lifecycle")
        if lifecycle is not None:
            lifecycle = validate_lifecycle(lifecycle)
            # Old result provenance is kept intact in the import receipt; the
            # new document must not claim that this changed intent ran already.
            props["project_import"]["origin_cv_lifecycle"] = deepcopy(lifecycle)
            props["project_import"]["origin_cv_binding"] = old_binding
            context = dict(lifecycle["intent"]["selection_context"],
                project_ref=str(project_path), source_ref=frame["binding_ref"], frame_ref=frame["frame_ref"],
                source_revision=1, timeline_id=frame["timeline_id"],
                timeline_revision=1, frame_index=frame["timeline_frame_index"])
            lifecycle.update(state="stale", result_saved=False, result_applied=False, result=None,
                             message="Imported into a new document; recompute for this source binding.")
            lifecycle["intent"] = {"binding_recipe_hash": binding_recipe_hash(binding),
                "source_identity": frame["preview_sha256"], "selection_context": context}
            props["cv_compute_lifecycle"] = validate_lifecycle(lifecycle)


def remap_feature_refs(item, origin):
    result = deepcopy(item)
    feature_fields = {"feature_id", "base_feature_id", "compare_feature_id", "anchor_feature_id"}
    element_fields = {"owner_element_id", "element_id", "selection_area_id"}
    def walk(value):
        if isinstance(value, list):
            return [walk(child) for child in value]
        if not isinstance(value, dict):
            return value
        answer = {}
        for key, child in value.items():
            if key in {"agent_region", "cv_metadata", "project_import", "cv_compute_lifecycle"}:
                answer[key] = child
            elif key in feature_fields and isinstance(child, str):
                answer[key] = reference(origin, "feature", child)
            elif key in element_fields and isinstance(child, str):
                answer[key] = reference(origin, "element", child)
            else:
                answer[key] = walk(child)
        return answer
    return walk(result)


def build_domain(plan, artifact_root):
    groups, next_display = allocate_maps(plan.origins, plan.project_id)
    graph = GraphManager()
    elements, features, edges, markup_groups, matches = [], [], [], [], []
    hidden = {"element": [], "feature": [], "edge": []}
    locked = []
    hierarchy_pairs = set()
    available_frames = tuple(f for o in plan.origins for f in o.source_frames)

    def add_container(identity, name, frame, parent=None):
        size = {"w": frame["width"], "h": frame["height"]}
        data = {"id": identity, "uuid_val": stable_id(plan.project_id, "container", name + identity),
            "name": name, "display_id": identity, "element_type": "container",
            "description_human": "Imported visual context. Child objects retain their own source frames.",
            "parent_id": parent, "children_ids": [], "image_series": [],
            "bounding_box": {"x1": 0, "y1": 0, "width": size["w"], "height": size["h"]},
            "geometry": {"schema_version": "screph.geometry.v1", "type": "rect", "space": "screenshot_raw_px",
                "units": "px", "origin": "top_left", "bbox": {"x": 0, "y": 0, **size}, "closed": True,
                "geometry_revision": 0, "source": {"revision": frame["preview_sha256"], "size_px": size}},
            "properties": source_properties(frame)}
        graph.add_element(screen_element_from_dict(data))
        elements.append(data)
        if parent:
            hierarchy_pairs.add((parent, identity))

    first = next(f for f in plan.origins[0].source_frames if f["is_primary"])
    add_container(groups["root"], plan.project_name, first)
    for branch in dict.fromkeys(o.input.branch for o in plan.origins):
        representative = next(o for o in plan.origins if o.input.branch == branch)
        frame = next(f for f in representative.source_frames if f["is_primary"])
        add_container(groups["branch:" + branch], branch, frame, groups["root"])
    for origin in plan.origins:
        parent = groups["origin:" + origin.namespace]
        representative = next(f for f in origin.source_frames if f["is_primary"])
        add_container(parent, origin.input.label or origin.input.path.stem, representative,
                      groups["branch:" + origin.input.branch])
        for raw in origin.payload.get("gui_elements", []):
            data = relocate_materials(raw, origin, artifact_root)
            frame = subject_frame(origin, raw, available_frames)
            bind_subject(data, frame, origin, plan.destination)
            data["id"] = reference(origin, "element", raw["id"])
            data["display_id"] = data["id"]
            data["uuid_val"] = origin.id_maps["element_uuid"][raw["uuid_val"]]
            data["parent_id"] = reference(origin, "element", raw.get("parent_id")) or parent
            data["children_ids"] = [reference(origin, "element", child) for child in raw.get("children_ids", [])]
            data = remap_feature_refs(data, origin)
            if "cv_compute_lifecycle" in data["properties"]:
                data["properties"]["cv_compute_lifecycle"]["intent"]["selection_context"]["element_id"] = data["id"]
            graph.add_element(screen_element_from_dict(data))
            elements.append(data)
            hierarchy_pairs.add((data["parent_id"], data["id"]))
            for child in data["children_ids"]:
                hierarchy_pairs.add((data["id"], child))
        for raw in origin.payload.get("image_features", []):
            data = relocate_materials(raw, origin, artifact_root)
            if data.get("source", {}).get("source_image_id"):
                data["source"]["source_image_id"] = reference(origin, "image", data["source"]["source_image_id"])
            if raw.get("geometry"):
                bind_subject(data, subject_frame(origin, raw, available_frames), origin, plan.destination)
            data = remap_feature_refs(data, origin)
            data["id"] = reference(origin, "feature", raw["id"])
            data["display_id"] = str(next_display)
            next_display += 1
            image_primitive_feature_from_dict(data)
            features.append(data)
        for raw in origin.payload.get("edges", []):
            data = deepcopy(raw)
            data["id"] = reference(origin, "edge", raw["id"])
            for endpoint in ("source", "target"):
                data[endpoint]["id"] = reference(origin, data[endpoint]["kind"], raw[endpoint]["id"])
            if not graph.add_edge_object(edge_from_dict(data)):
                raise ProjectMergeError(f"Edge rejected by graph owner: {origin.input.path}:{raw['id']}")
            edges.append(data)
            if data["edge_type"] == "hierarchy":
                hierarchy_pairs.add((data["source"]["id"], data["target"]["id"]))
        for raw in origin.payload.get("markup_groups", []):
            data = deepcopy(raw)
            data["id"] = reference(origin, "group", raw["id"])
            for member in data["members"]:
                member["target_ref"] = reference(origin, member["target_kind"], member["target_ref"])
            markup_group_from_dict(data)
            markup_groups.append(data)
        for raw in origin.payload.get("feature_matches", []):
            data = remap_feature_refs(relocate_materials(raw, origin, artifact_root), origin)
            data["id"] = reference(origin, "match", raw["id"])
            matches.append(data)
        state = origin.payload["canvas_object_state"]
        for kind, values in state.get("hidden_ids", {}).items():
            hidden[kind].extend(reference(origin, kind, value) for value in values)
        for raw in state.get("locked_objects", []):
            data = deepcopy(raw)
            data["id"] = reference(origin, data["kind"], data["id"])
            locked.append(data)
    existing = {(e["source"]["id"], e["target"]["id"]) for e in edges if e["edge_type"] == "hierarchy"}
    by_id = {e["id"]: e for e in elements}
    parents = {}
    for parent, child in sorted(hierarchy_pairs, key=lambda pair: (int(pair[0]), int(pair[1]))):
        if child in parents and parents[child] != parent:
            raise ProjectMergeError(f"Conflicting imported hierarchy for {child}")
        parents[child] = parent
        if child not in by_id[parent]["children_ids"]:
            by_id[parent]["children_ids"].append(child)
        by_id[child]["parent_id"] = parent
        if (parent, child) not in existing:
            data = {"id": stable_id(plan.project_id, "hierarchy", f"{parent}:{child}"),
                "source": {"kind": "element", "id": parent}, "target": {"kind": "element", "id": child},
                "edge_type": "hierarchy", "description": "", "properties": {}}
            if not graph.add_edge_object(edge_from_dict(data)):
                raise ProjectMergeError(f"Hierarchy rejected: {parent}:{child}")
            edges.append(data)
    import networkx as nx
    if not nx.is_directed_acyclic_graph(graph.graph):
        raise ProjectMergeError("Imported hierarchy contains a cycle")
    return {"gui_elements": elements, "image_features": features, "edges": edges,
            "markup_groups": markup_groups, "feature_matches": matches,
            "canvas_object_state": {"hidden_ids": hidden, "locked_objects": locked}}, groups
