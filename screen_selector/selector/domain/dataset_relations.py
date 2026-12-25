"""Durable dataset identity and a relation to its future active model.

Element endpoints remain Canvas anchors. Dataset-model endpoints carry their
own identity snapshot and never project element parent/children ownership.
"""

from collections.abc import Mapping
from copy import deepcopy

from screen_selector.selector.domain.models import EdgeEndpoint

DATASET_BINDING_FORMAT = "screph.canvas-dataset-binding.v1"
DATASET_MODEL_RELATION_FORMAT = "screph.dataset-model-relation.v1"
DATASET_BINDING_KEY = "learning_dataset"
DATASET_MODEL_RELATION_KEY = "dataset_model"
DATASET_TASK_REFS = frozenset(
    {
        "classification.single_label.v1",
        "detection.axis_aligned_boxes.v1",
        "segmentation.instance_masks.v1",
    }
)


def validate_dataset_binding(value: object) -> dict:
    if not isinstance(value, Mapping) or set(value) != {
        "format",
        "dataset_id",
        "task_ref",
        "name",
    }:
        raise ValueError("Dataset binding requires an exact identity and name")
    if value["format"] != DATASET_BINDING_FORMAT:
        raise ValueError("Unsupported Canvas dataset binding format")
    if (
        not isinstance(value["task_ref"], str)
        or value["task_ref"] not in DATASET_TASK_REFS
    ):
        raise ValueError("Unsupported Canvas dataset task")
    for key in ("dataset_id", "name"):
        if not isinstance(value[key], str) or not value[key].strip():
            raise ValueError(f"Dataset binding {key} must be nonempty text")
    return dict(value)


def dataset_binding(element: object) -> dict | None:
    properties = getattr(element, "properties", {})
    if not isinstance(properties, Mapping) or DATASET_BINDING_KEY not in properties:
        return None
    return validate_dataset_binding(properties[DATASET_BINDING_KEY])


def _endpoint_kind(endpoint: EdgeEndpoint) -> str:
    return str(getattr(endpoint.kind, "value", endpoint.kind))


def dataset_model_properties(source, target, elements: Mapping) -> dict:
    endpoints = {}
    for role, endpoint in (("source", source), ("target", target)):
        if _endpoint_kind(endpoint) != "element":
            continue
        binding = dataset_binding(elements.get(endpoint.id))
        if binding is not None:
            endpoints[role] = binding
    if not endpoints:
        raise ValueError("Dataset-model relation needs an imported dataset area")
    return {
        DATASET_MODEL_RELATION_KEY: {
            "format": DATASET_MODEL_RELATION_FORMAT,
            "model_selection": "active_for_dataset",
            "endpoints": endpoints,
        }
    }


def canonical_dataset_model_endpoints(
    source: EdgeEndpoint,
    target: EdgeEndpoint,
    properties: Mapping,
    elements: Mapping,
) -> tuple[EdgeEndpoint, EdgeEndpoint, dict]:
    """Replace bound Canvas endpoints with durable dataset endpoints.

    Canvas anchors are optional presentation metadata.  This is deliberately
    pure so callers can preflight a relation before mutating the graph.
    """
    result = deepcopy(dict(properties or {}))
    relation = result.get(DATASET_MODEL_RELATION_KEY)
    if not isinstance(relation, Mapping):
        relation = {}
    relation = dict(relation)
    bindings = dict(relation.get("endpoints") or {})
    anchors = dict(relation.get("canvas_anchors") or {})
    endpoints = {"source": source, "target": target}
    for role, endpoint in tuple(endpoints.items()):
        # Metadata selects the logical roles.  An imported Canvas element is
        # still an ordinary physical endpoint unless its role was declared.
        if role not in bindings:
            continue
        binding = validate_dataset_binding(bindings[role])
        bindings[role] = binding
        if _endpoint_kind(endpoint) == "element":
            actual_binding = dataset_binding(elements.get(endpoint.id))
            if actual_binding != binding:
                raise ValueError(
                    "Dataset-model endpoint binding does not match its Canvas anchor"
                )
            anchors[role] = {"kind": "element", "id": endpoint.id}
            endpoints[role] = EdgeEndpoint.dataset_model(binding["dataset_id"])
        anchor = anchors.get(role)
        if isinstance(anchor, Mapping) and anchor.get("kind") == "element":
            anchor_id = str(anchor.get("id") or "").strip()
            if anchor_id in elements and dataset_binding(elements[anchor_id]) != binding:
                raise ValueError(
                    "Dataset-model Canvas anchor does not match its endpoint binding"
                )
    relation.update({
        "format": DATASET_MODEL_RELATION_FORMAT,
        "model_selection": "active_for_dataset",
        "endpoints": bindings,
    })
    if anchors:
        relation["canvas_anchors"] = anchors
    else:
        relation.pop("canvas_anchors", None)
    result[DATASET_MODEL_RELATION_KEY] = relation
    return endpoints["source"], endpoints["target"], result


def logical_binding(edge, role: str) -> dict | None:
    relation = getattr(edge, "properties", {}).get(DATASET_MODEL_RELATION_KEY, {})
    value = relation.get("endpoints", {}).get(role) if isinstance(relation, Mapping) else None
    return deepcopy(dict(value)) if isinstance(value, Mapping) else None


def visual_endpoint(edge, role: str, elements: Mapping, features: Mapping | None = None):
    """Return the currently available visual anchor for a logical endpoint."""
    if role not in {"source", "target"}:
        raise ValueError("Edge endpoint role must be source or target")
    endpoint = getattr(edge, role)
    kind = _endpoint_kind(endpoint)
    if kind == "element" and endpoint.id in elements:
        return endpoint
    if kind == "feature" and endpoint.id in (features or {}):
        return endpoint
    relation = getattr(edge, "properties", {}).get(DATASET_MODEL_RELATION_KEY, {})
    anchor = relation.get("canvas_anchors", {}).get(role) if isinstance(relation, Mapping) else None
    if isinstance(anchor, Mapping) and anchor.get("kind") == "element" and str(anchor.get("id") or "") in elements:
        candidate = dataset_binding(elements[str(anchor["id"])])
        if candidate == logical_binding(edge, role):
            return EdgeEndpoint.element(anchor["id"])
    binding = logical_binding(edge, role)
    if binding:
        expected_id = binding["dataset_id"]
        for element in elements.values():
            candidate = dataset_binding(element)
            if candidate == binding and candidate["dataset_id"] == expected_id:
                return EdgeEndpoint.element(element.id)
    return None


def validate_dataset_model_properties(
    edge_type, source, target, properties: Mapping
) -> None:
    is_model = str(getattr(edge_type, "value", edge_type)) == "dataset_model"
    value = properties.get(DATASET_MODEL_RELATION_KEY)
    if not is_model:
        if DATASET_MODEL_RELATION_KEY in properties:
            raise ValueError("Dataset-model binding requires a dataset_model relation")
        return
    if not isinstance(value, Mapping) or set(value) - {
        "format",
        "model_selection",
        "endpoints",
        "canvas_anchors",
    } or not {"format", "model_selection", "endpoints"}.issubset(value):
        raise ValueError("Dataset-model relation has no valid binding")
    if (
        value["format"] != DATASET_MODEL_RELATION_FORMAT
        or value["model_selection"] != "active_for_dataset"
    ):
        raise ValueError("Unsupported dataset-model relation contract")
    endpoints = value["endpoints"]
    if (
        not isinstance(endpoints, Mapping)
        or not endpoints
        or set(endpoints) - {"source", "target"}
    ):
        raise ValueError("Invalid dataset-model endpoint roles")
    for role, binding in endpoints.items():
        endpoint = source if role == "source" else target
        if _endpoint_kind(endpoint) != "dataset_model":
            raise ValueError("Dataset-model endpoint requires a dataset_model endpoint")
        validate_dataset_binding(binding)
        if endpoint.id != binding["dataset_id"]:
            raise ValueError("Dataset-model endpoint id must equal dataset binding identity")
    for role, endpoint in (("source", source), ("target", target)):
        if _endpoint_kind(endpoint) == "dataset_model" and role not in endpoints:
            raise ValueError("Every dataset_model endpoint requires a dataset binding")
    anchors = value.get("canvas_anchors", {})
    if not isinstance(anchors, Mapping) or set(anchors) - {"source", "target"}:
        raise ValueError("Invalid dataset-model Canvas anchor roles")
    for role, anchor in anchors.items():
        if role not in endpoints:
            raise ValueError("Dataset-model Canvas anchors require a logical endpoint")
        if not isinstance(anchor, Mapping) or set(anchor) != {"kind", "id"} or anchor["kind"] != "element" or not str(anchor["id"] or "").strip():
            raise ValueError("Dataset-model Canvas anchors require an element identity")


def project_dataset_model_relation(value: Mapping) -> dict:
    """Expose logical endpoints explicitly to code agents, keeping Canvas anchors."""
    result = deepcopy(dict(value))
    if value.get("edge_type") != "dataset_model":
        return result
    relation = value["properties"][DATASET_MODEL_RELATION_KEY]
    anchors = relation.get("canvas_anchors", {})
    if anchors:
        result["canvas_anchors"] = deepcopy(dict(anchors))
    for role, binding in relation["endpoints"].items():
        result[role] = {
            "kind": "dataset_model",
            "id": binding["dataset_id"],
            "dataset_id": binding["dataset_id"],
            "task_ref": binding["task_ref"],
            "name": binding["name"],
            "model_selection": "active_for_dataset",
        }
    return result
