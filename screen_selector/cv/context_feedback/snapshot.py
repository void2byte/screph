"""Bounded projection from committed authoring state; never copies parameters."""


def authoring_metadata(spec, kind, identifier, direction, port_key, source):
    objects = (spec.edges if kind == "edge" else spec.nodes) if hasattr(spec, "nodes") else spec.steps
    if len(objects) > 8192:
        raise ValueError("The CV authoring context exceeds the bounded lookup limit")
    item = next((entry for entry in objects if entry.id == identifier), None)
    if item is None:
        raise ValueError("The CV authoring entity was removed")
    port = connection = None
    if kind == "port":
        ports = item.inputs if direction == "input" else item.outputs
        if len(ports) > 256:
            raise ValueError("The CV port context exceeds the bounded lookup limit")
        declared = next((entry for entry in ports if entry.key == port_key), None)
        if declared is None:
            raise ValueError("The CV port has no declared owner identity")
        port = {"key": declared.key, "direction": direction, "optional": declared.optional}
    elif kind == "edge":
        connection = {name: getattr(item, name) for name in (
            "source_node_id", "source_port_key", "target_node_id", "target_port_key")}
    return {"schema": "cv-authoring-feedback.v1", "source": source,
            "spec_id": spec.spec_id, "spec_kind": spec.spec_kind.value,
            "semantic_revision": spec.revision.semantic, "layout_revision": spec.revision.layout,
            "entity_kind": kind, "entity_id": item.id, "enabled": item.enabled,
            "port": port, "connection": connection}
