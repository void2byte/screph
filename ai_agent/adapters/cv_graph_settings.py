"""Validate graph-specific settings through the same contracts used by the editor."""

from collections.abc import Mapping


def graph_settings(node_type, existing, patch, cv_mode):
    from screen_selector.cv.pipeline.method_graph_ui.composition_contracts import (
        composition_defaults, default_definition, validate_composition_params,
    )
    defaults = composition_defaults(node_type)
    if defaults is not None:
        if {"definition", "binding"} & patch.keys():
            raise ValueError("Edit nested definitions through patch_definition.")
        merged = {**defaults, **existing, **patch}
        if "definition" in defaults and merged["definition"] is None:
            merged["definition"] = default_definition(node_type, cv_mode=cv_mode)
        if "arguments" in patch:
            if not isinstance(patch["arguments"], Mapping):
                raise ValueError("Graph arguments require a mapping.")
            merged["arguments"] = {**existing.get("arguments", {}), **patch["arguments"]}
        return validate_composition_params(node_type, merged)
    if node_type.startswith("temporal_"):
        from screen_selector.cv.providers.composition import build_temporal_provider_registry
        from screen_selector.cv.providers.parameters import validate_graph_parameters

        params = {**existing, **patch}
        provider_id = params.get("provider_id")
        if not provider_id:
            raise ValueError(f"{node_type} requires an explicit provider_id.")
        registry = build_temporal_provider_registry(cv_mode)
        try:
            descriptor = registry.descriptor(provider_id)
        except LookupError as exc:
            raise ValueError(str(exc)) from exc
        validate_graph_parameters(descriptor, params)
        return params
    return None


def publish_body(node, operation, graph, normalized):
    from screen_selector.cv.pipeline.method_graph_ui.composition_contracts import (
        revise_definition, validate_composition_params,
    )

    previous = node.params["definition"]
    aliases = {"$" + item["as"]: item["node_id"] for item in normalized if item.get("as")}

    def interface(side):
        entries = operation.get(side, previous[side])
        return [{**entry, "node_id": aliases.get(entry["node_id"], entry["node_id"])} for entry in entries]

    independent = operation.get("independent", False)
    definition = revise_definition(
        graph, inputs=interface("inputs"), outputs=interface("outputs"),
        parameters=interface("parameters"), previous=previous, title=previous["title"],
        independent=independent,
    )
    retained = {entry["key"] for entry in definition["parameters"] if entry in previous["parameters"]}
    values = {key: value for key, value in node.params["arguments"].items() if key in retained}
    params = {**node.params, "definition": definition, "arguments": values}
    if independent:
        params["binding"] = "copy"
    return validate_composition_params(node.node_type, params)
