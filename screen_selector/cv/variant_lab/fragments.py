"""Project-owned copies of existing clipboard templates with explicit ports."""

from __future__ import annotations

import json
import uuid
from dataclasses import asdict

from .contracts import digest

FRAGMENT_SCHEMA = "screph.cv_variant_fragment.v1"


def capture_fragment(workspace, case) -> dict:
    if case.runtime_kind == "linear":
        step = workspace.linear_editor._get_selected_step()
        if step is None:
            raise ValueError("Select a pipeline step.")
        from ..pipeline.compiler import compile_pipeline_spec
        plan = compile_pipeline_spec(case.linear_spec())
        op = next((item for item in plan.operations if item.operation_id == step.id), None)
        if op is None:
            raise ValueError("The selected step has no compiled contract.")
        package = {"steps": [asdict(step)]}
        ports = [{"direction": "input", "node_id": step.id, "port": key, "kind": key} for key in op.required_inputs]
        ports += [{"direction": "output", "node_id": step.id, "port": key, "kind": key} for key in op.outputs]
        mode = case.linear_spec().cv_mode.value
        title = step.type
    else:
        from ..pipeline.method_graph_ui.clipboard import build_selection_clipboard_package, serialize_clipboard_package
        graph = case.graph_spec()
        selected = set(workspace.graph_host.graph_view.get_selected_node_ids())
        nodes = [n for n in graph.nodes if n.id in selected]
        if not nodes or any(str(getattr(n.role, "value", n.role)) in {"source", "sink"} for n in nodes):
            raise ValueError("Select internal nodes; source/result bindings must stay outside the fragment.")
        package = serialize_clipboard_package(build_selection_clipboard_package(graph, node_ids=selected))
        ports = []
        for node in nodes:
            for port in node.inputs:
                connected = [e for e in graph.edges if e.enabled and e.target_node_id == node.id and e.target_port_key == port.key]
                if any(e.source_node_id not in selected for e in connected) or (not connected and not port.optional):
                    ports.append({"direction": "input", "node_id": node.id, "port": port.key, "kind": port.kind})
            for port in node.outputs:
                if any(e.enabled and e.source_node_id == node.id and e.source_port_key == port.key and e.target_node_id not in selected for e in graph.edges):
                    ports.append({"direction": "output", "node_id": node.id, "port": port.key, "kind": port.kind})
        mode = graph.cv_mode.value
        title = ", ".join(node.title for node in nodes)
    content = {"schema_version": FRAGMENT_SCHEMA, "fragment_id": uuid.uuid4().hex,
               "title": title, "runtime_kind": case.runtime_kind, "cv_mode": mode,
               "execution_family": "frame", "package": package, "boundary_ports": ports,
               "origin": {"case_id": case.case_id, "case_digest": case.spec_digest}}
    return {**content, "content_digest": digest(content)}


def validate_fragment(fragment: dict) -> None:
    expected = {"schema_version", "fragment_id", "title", "runtime_kind", "cv_mode", "execution_family",
                "package", "boundary_ports", "origin", "content_digest"}
    if not isinstance(fragment, dict) or set(fragment) != expected:
        raise ValueError("Invalid fragment fields.")
    if fragment["schema_version"] != FRAGMENT_SCHEMA or fragment["execution_family"] != "frame":
        raise ValueError("Unsupported fragment schema/family.")
    if digest({key: value for key, value in fragment.items() if key != "content_digest"}) != fragment["content_digest"]:
        raise ValueError("Fragment integrity check failed.")


def prepare_linear_fragment(spec, fragment):
    from ..pipeline.models import StepSpec
    from ..pipeline.mutation_service import clone_pipeline_spec
    from ..pipeline.compiler import compile_pipeline_spec
    validate_fragment(fragment)
    if fragment["runtime_kind"] != "linear" or fragment["cv_mode"] != spec.cv_mode.value:
        raise ValueError("Fragment mode does not match this pipeline.")
    candidate = clone_pipeline_spec(spec)
    for raw in fragment["package"]["steps"]:
        params = json.loads(json.dumps(raw["params"]))
        candidate.steps.append(StepSpec(id=uuid.uuid4().hex, type=raw["type"], enabled=raw["enabled"], params=params))
    compiled = compile_pipeline_spec(candidate)
    if not compiled.compatible:
        raise ValueError("Fragment input/output contract is incompatible with the insertion point: " + compiled.issue_message)
    return candidate


def prepare_graph_fragment(spec, fragment, choose_binding):
    """The caller explicitly chooses every external edge before any mutation."""
    from ..pipeline.method_graph_ui.clipboard import deserialize_clipboard_package, paste_clipboard_package
    from ..pipeline.method_graph_ui.mutation_service import clone_graph_spec
    from ..pipeline.method_graph_ui.models import new_graph_edge
    from ..pipeline.method_graph_ui.compiler import compile_graph_spec
    validate_fragment(fragment)
    if fragment["runtime_kind"] != "graph" or fragment["cv_mode"] != spec.cv_mode.value:
        raise ValueError("Fragment mode does not match this graph.")
    package = deserialize_clipboard_package(fragment["package"])
    if package is None or any(str(getattr(n.role, "value", n.role)) in {"source", "sink"} for n in package.nodes):
        raise ValueError("Fragment must contain internal nodes only.")
    candidate = clone_graph_spec(spec)
    pasted = paste_clipboard_package(candidate, package)
    if not pasted.ok:
        raise ValueError(pasted.message)
    mapping = {old.id: new.id for old, new in zip(package.nodes, pasted.nodes, strict=True)}
    original_ids = {n.id for n in spec.nodes}
    for boundary in fragment["boundary_ports"]:
        direction, kind = boundary["direction"], boundary["kind"]
        choices = []
        for node in candidate.nodes:
            if node.id not in original_ids:
                continue
            for port in node.outputs if direction == "input" else node.inputs:
                if port.kind == kind:
                    choices.append((node.id, port.key, f"{node.title} · {port.key}"))
        if not choices:
            raise ValueError(f"No compatible binding for {boundary['port']} ({kind}).")
        selected = choose_binding(boundary, tuple(choices))
        if selected is None:
            raise ValueError("Fragment insertion cancelled; graph unchanged.")
        if tuple(selected) not in {(node, port) for node, port, _label in choices}:
            raise ValueError("Invalid fragment boundary binding.")
        external_node, external_port = selected
        if direction == "input":
            source, source_port, target, target_port = external_node, external_port, mapping[boundary["node_id"]], boundary["port"]
        else:
            source, source_port, target, target_port = mapping[boundary["node_id"]], boundary["port"], external_node, external_port
            candidate.edges = [edge for edge in candidate.edges if not (edge.target_node_id == target and edge.target_port_key == target_port)]
        candidate.edges.append(new_graph_edge(source, source_port, target, target_port))
    compiled = compile_graph_spec(candidate)
    if not compiled.compatible:
        raise ValueError("Fragment connections are not executable: " + "; ".join(compiled.issues))
    return candidate


def insert_fragment(workspace, fragment):
    from PySide6.QtCore import QCoreApplication
    from PySide6.QtWidgets import QInputDialog
    if fragment["runtime_kind"] == "linear":
        from ..pipeline.models import pipeline_spec_semantic_digest
        spec = workspace.get_spec()
        candidate = prepare_linear_fragment(spec, fragment)
        workspace.apply_spec_transition(candidate, expected_spec_id=spec.spec_id, expected_revision=spec.revision,
                                         expected_semantic_digest=pipeline_spec_semantic_digest(spec),
                                         expected_authority_generation=workspace.get_pipeline_authority_generation(),
                                         mutation_origin="variant_lab", mutation_operation="insert_fragment")
        return
    host = workspace.graph_host
    base, expectation = host._capture_graph_mutation_base()
    def choose(boundary, choices):
        labels = [label for _node, _port, label in choices]
        title = QCoreApplication.translate("VariantLabWidget", "Внешний порт фрагмента: {port} ({kind})").format(port=boundary["port"], kind=boundary["kind"])
        text, ok = QInputDialog.getItem(workspace, QCoreApplication.translate("VariantLabWidget", "Привязка фрагмента"), title, labels, 0, False)
        return choices[labels.index(text)][:2] if ok else None
    candidate = prepare_graph_fragment(base, fragment, choose)
    from ..pipeline.method_graph_ui.mutation_service import GraphIdentityPolicy
    prepared = host._commit_graph_candidate(candidate, base_spec=base, message=QCoreApplication.translate("VariantLabWidget", "Вставить фрагмент"),
                                             origin="variant_lab", operation="insert_fragment",
                                             identity_policy=GraphIdentityPolicy.PRESERVE,
                                             expectation=expectation, record_history=True)
    if prepared.changed:
        host.refresh_view()
        host.changed.emit()
