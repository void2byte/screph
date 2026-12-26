from __future__ import annotations

from collections import Counter
from typing import Dict, List, Optional, Set

from ...app_mode import AppMode, parse_app_mode
from ..models import (
    PipelineSpec,
    StepSpec,
    new_step,
    pipeline_spec_semantic_digest,
)
from ..registry import merge_params_with_defaults
from .catalog import (
    build_graph_node,
    get_graph_node_catalog,
    get_graph_node_descriptor,
    graph_spec_cv_mode,
)
from .compiler import (
    compile_graph_spec,
    compiled_graph_linear_projection_digest,
)
from .conversion import (
    ConversionCategory,
    ConversionDiagnostic,
    ConversionReport,
    ConversionTarget,
    dominant_conversion_category,
)
from .models import (
    GraphNodeRole,
    GraphOutputBinding,
    GraphSpec,
    new_graph_edge,
)


GraphToPipelineConversion = ConversionReport


def _find_output_port_key(node, kind: str) -> Optional[str]:
    for port in (node.outputs or ()):
        if str(port.kind or "") == str(kind or ""):
            return port.key
    return None


def _find_input_port_key(node, kind: str) -> Optional[str]:
    for port in (node.inputs or ()):
        if str(port.kind or "") == str(kind or ""):
            return port.key
    return None


def pipeline_spec_to_graph_spec(spec: PipelineSpec) -> GraphSpec:
    cv_mode = parse_app_mode(getattr(spec, "cv_mode", AppMode.GENERAL))
    graph = GraphSpec(
        version=1,
        metadata={"origin": "pipeline_spec"},
        cv_mode=cv_mode,
        execution_family="frame",
        output_binding=GraphOutputBinding(
            result_node_id="graph-result-output",
        ),
    )
    source_image = build_graph_node(
        "source_image",
        node_id="graph-source-image",
        position=(40.0, 80.0),
        cv_mode=cv_mode,
    )
    source_prompt = build_graph_node(
        "source_point_prompt",
        node_id="graph-source-point-prompt",
        position=(40.0, 240.0),
        cv_mode=cv_mode,
    )
    sink = build_graph_node(
        "result_output",
        node_id="graph-result-output",
        position=(980.0, 80.0),
        cv_mode=cv_mode,
    )
    graph.nodes.extend([source_image, source_prompt])

    latest_provider_by_kind: Dict[str, str] = {
        "image": source_image.id,
        "point_prompt": source_prompt.id,
    }
    current_image_mask_provider_id = ""
    node_by_id = {
        source_image.id: source_image,
        source_prompt.id: source_prompt,
    }
    adapter_index = 0

    x = 260.0
    y = 80.0
    for step in (spec.steps or []):
        if not isinstance(step, StepSpec):
            continue
        node = build_graph_node(
            step.type,
            node_id=str(step.id or ""),
            enabled=bool(getattr(step, "enabled", True)),
            params=merge_params_with_defaults(
                step.type,
                dict(step.params or {}),
                cv_mode=cv_mode,
            ),
            position=(x, y),
            metadata={
                "origin": "pipeline_step",
                "step_id": str(step.id or ""),
            },
            cv_mode=cv_mode,
        )
        graph.nodes.append(node)
        node_by_id[node.id] = node

        # A disabled linear step is a no-op. Keep it visible in the imported
        # graph, but do not route data through a node that graph runtime
        # intentionally excludes from execution.
        if not bool(getattr(step, "enabled", True)):
            node.metadata = {
                **dict(node.metadata or {}),
                "linear_import_bypassed": True,
            }
            x += 220.0
            if x > 900.0:
                x = 260.0
                y += 170.0
            continue

        # A linear frame supplies one value per kind. Keep unambiguous
        # bindings when a Python draft needs explicit graph connections.
        programmable = node.node_type in {"python_code", "ai_request"}
        input_counts = Counter(port.kind for port in node.inputs)
        output_counts = Counter(port.kind for port in node.outputs)
        for input_port in (node.inputs or ()):
            input_kind = str(input_port.kind or "")
            if input_port.multi_input or (programmable and input_counts[input_kind] > 1):
                continue
            if str(node.node_type or "") == "extract_contours":
                active_contours_input = (
                    "mask" if latest_provider_by_kind.get("mask") else "image"
                )
                if input_kind != active_contours_input:
                    continue
            # Optional graph inputs must stay explicit. In particular, wiring
            # source_point_prompt automatically turns an ordinary linear SAM
            # step into a graph that refuses to run without a click prompt.
            if input_port.optional and not programmable and node.node_type != "extract_contours":
                continue
            source_node_id = latest_provider_by_kind.get(input_kind)
            if not source_node_id:
                continue
            if (
                input_kind == "image"
                and not programmable
                and node.node_type != "apply_mask_to_image"
            ):
                mask_provider_id = latest_provider_by_kind.get("mask", "")
                if mask_provider_id and current_image_mask_provider_id != mask_provider_id:
                    image_source_node = node_by_id.get(source_node_id)
                    mask_source_node = node_by_id.get(mask_provider_id)
                    if image_source_node is not None and mask_source_node is not None:
                        adapter_index += 1
                        adapter = build_graph_node(
                            "apply_mask_to_image",
                            node_id=f"{node.id}__apply_mask_{adapter_index}",
                            enabled=bool(getattr(step, "enabled", True)),
                            position=(max(120.0, x - 110.0), y + 96.0),
                            cv_mode=cv_mode,
                            metadata={
                                "origin": "linear_import_adapter",
                                "target_step_id": str(step.id or ""),
                                "mask_provider_id": mask_provider_id,
                            },
                        )
                        image_out = _find_output_port_key(image_source_node, "image")
                        mask_out = _find_output_port_key(mask_source_node, "mask")
                        adapter_image_in = _find_input_port_key(adapter, "image")
                        adapter_mask_in = _find_input_port_key(adapter, "mask")
                        adapter_image_out = _find_output_port_key(adapter, "image")
                        if (
                            image_out
                            and mask_out
                            and adapter_image_in
                            and adapter_mask_in
                            and adapter_image_out
                        ):
                            graph.nodes.append(adapter)
                            node_by_id[adapter.id] = adapter
                            graph.edges.append(
                                new_graph_edge(
                                    source_node_id=image_source_node.id,
                                    source_port_key=image_out,
                                    target_node_id=adapter.id,
                                    target_port_key=adapter_image_in,
                                )
                            )
                            graph.edges.append(
                                new_graph_edge(
                                    source_node_id=mask_source_node.id,
                                    source_port_key=mask_out,
                                    target_node_id=adapter.id,
                                    target_port_key=adapter_mask_in,
                                )
                            )
                            latest_provider_by_kind["image"] = adapter.id
                            # The adapter is the graph equivalent of the
                            # linear ``apply_mask_to_image`` step.  Returning
                            # a new image invalidates derived payloads that
                            # were produced before that image boundary; keep
                            # the provider map aligned with CVFrame.apply_result.
                            for derived_kind in (
                                "mask",
                                "contours",
                                "detections",
                                "elements",
                                "values",
                                "text",
                            ):
                                latest_provider_by_kind.pop(derived_kind, None)
                            latest_provider_by_kind["preview"] = adapter.id
                            current_image_mask_provider_id = mask_provider_id
                            source_node_id = adapter.id

            source_node = node_by_id.get(source_node_id)
            if source_node is None:
                continue
            source_port_key = _find_output_port_key(source_node, input_kind)
            if not source_port_key:
                continue
            graph.edges.append(
                new_graph_edge(
                    source_node_id=source_node_id,
                    source_port_key=source_port_key,
                    target_node_id=node.id,
                    target_port_key=input_port.key,
                )
            )

        output_kinds = set()
        for output_port in (node.outputs or ()):
            output_kind = str(output_port.kind or "")
            if not output_kind:
                continue
            output_kinds.add(output_kind)
            if output_counts[output_kind] > 1:
                latest_provider_by_kind.pop(output_kind, None)
            else:
                latest_provider_by_kind[output_kind] = node.id

        if "image" in output_kinds:
            current_image_mask_provider_id = ""
            for derived_kind in ("mask", "contours", "detections", "elements", "values", "text"):
                if derived_kind not in output_kinds:
                    latest_provider_by_kind.pop(derived_kind, None)

        x += 220.0
        if x > 900.0:
            x = 260.0
            y += 170.0

    # Result Output is a required runtime boundary even for image-only
    # preprocessing pipelines. Export every final visible payload explicitly;
    # graph runtime must never guess a result from the last executed node.
    for kind in ("image", "mask", "contours", "detections", "elements", "values", "text", "preview"):
        source_node_id = latest_provider_by_kind.get(kind)
        source_node = node_by_id.get(source_node_id or "")
        if source_node is None or source_node.id.startswith("graph-source-"):
            continue
        source_port_key = _find_output_port_key(source_node, kind)
        target_port_key = _find_input_port_key(sink, kind)
        if not source_port_key or not target_port_key:
            continue
        graph.edges.append(
            new_graph_edge(
                source_node_id=source_node.id,
                source_port_key=source_port_key,
                target_node_id=sink.id,
                target_port_key=target_port_key,
            )
        )
    graph.nodes.append(sink)
    return graph


def _conversion_context(spec: GraphSpec, plan) -> dict:
    return {
        "source_spec_id": str(spec.spec_id or ""),
        "source_semantic_digest": str(plan.authoring_semantic_digest or ""),
        "compiled_plan_digest": str(plan.plan_digest or ""),
    }


def _plan_conversion_diagnostics(plan) -> list[ConversionDiagnostic]:
    diagnostics = list(plan.linear_export_diagnostics or ())
    typed_messages = {item.message for item in diagnostics}
    if not plan.compatible:
        for message in tuple(plan.issues or ()):
            normalized = str(message or "").strip()
            if not normalized or normalized in typed_messages:
                continue
            diagnostics.append(
                ConversionDiagnostic(
                    code="graph_to_linear_source_invalid",
                    message=normalized,
                    category=ConversionCategory.UNSUPPORTED,
                    target=ConversionTarget.GRAPH,
                    recommended_action=(
                        "Repair graph validation errors before conversion."
                    ),
                )
            )
    for message in tuple(plan.warnings or ()):
        normalized = str(message or "").strip()
        if not normalized or normalized in typed_messages:
            continue
        diagnostics.append(
                ConversionDiagnostic(
                    code="graph_to_linear_compile_warning",
                    message=normalized,
                    category=ConversionCategory.LOSSLESS,
                    severity="warning",
                    target=ConversionTarget.GRAPH,
                    recommended_action=(
                        "Review the warning before applying the conversion."
                    ),
                )
            )
    return diagnostics


def _lowering_diagnostics(
    spec: GraphSpec,
    plan,
    *,
    parity_proven: bool,
) -> list[ConversionDiagnostic]:
    diagnostics: list[ConversionDiagnostic] = []
    disabled_method_ids = tuple(
        sorted(
            str(node.id or "")
            for node in (spec.nodes or ())
            if not bool(getattr(node, "enabled", True))
            and str(getattr(node.role, "value", node.role) or "")
            == GraphNodeRole.METHOD.value
        )
    )
    if disabled_method_ids:
        diagnostics.append(
            ConversionDiagnostic(
                code="graph_to_linear_disabled_methods_omitted",
                message=(
                    "Disabled graph method nodes are omitted from PipelineSpec: "
                    + ", ".join(disabled_method_ids)
                    + "."
                ),
                category=ConversionCategory.LOWERED,
                severity="warning",
                target=ConversionTarget.NODE,
                node_ids=disabled_method_ids,
                recommended_action=(
                    "Confirm that losing disabled authoring steps is acceptable."
                ),
            )
        )

    comment_frames = tuple(
        dict(spec.metadata or {}).get("comment_frames", ()) or ()
    )
    if comment_frames:
        diagnostics.append(
            ConversionDiagnostic(
                code="graph_to_linear_comment_frames_omitted",
                message=(
                    f"{len(comment_frames)} graph comment/group frame(s) "
                    "cannot be stored in PipelineSpec."
                ),
                category=ConversionCategory.LOWERED,
                severity="warning",
                target=ConversionTarget.GRAPH,
                field_path="metadata.comment_frames",
                recommended_action=(
                    "Keep the graph draft if its authoring layout is needed."
                ),
                details={"comment_frame_count": len(comment_frames)},
            )
        )

    compiled_nodes = {node.node_id: node for node in plan.nodes}
    latest_provider_by_kind: Dict[str, str] = {}
    for node_id in plan.ordered_method_node_ids:
        node = compiled_nodes.get(node_id)
        if node is None:
            continue
        output_kinds = {
            str(port.kind or "").strip()
            for port in node.outputs
            if str(port.kind or "").strip()
        }
        for kind in output_kinds:
            latest_provider_by_kind[kind] = node_id
        if "image" in output_kinds:
            for derived_kind in (
                "mask",
                "contours",
                "detections",
                "elements",
                "values",
                "text",
            ):
                if derived_kind not in output_kinds:
                    latest_provider_by_kind.pop(derived_kind, None)

    result_node = compiled_nodes.get(plan.output_binding.result_node_id)
    result_input_kinds = {
        str(port.key or "").strip(): str(port.kind or "").strip()
        for port in (result_node.inputs if result_node is not None else ())
    }
    bound_result_kinds = {
        result_input_kinds.get(str(edge.target_port_key or "").strip(), "")
        for edge in plan.edges
        if edge.target_node_id == plan.output_binding.result_node_id
    }
    visible_derived_kinds = {
        "mask",
        "contours",
        "detections",
        "elements",
        "values",
        "text",
        "preview",
    }
    omitted_result_kinds = tuple(
        sorted(
            kind
            for kind, provider_id in latest_provider_by_kind.items()
            if kind in visible_derived_kinds
            and provider_id in plan.ordered_method_node_ids
            and kind not in bound_result_kinds
        )
    )
    if omitted_result_kinds:
        providers = {
            kind: latest_provider_by_kind[kind]
            for kind in omitted_result_kinds
        }
        diagnostics.append(
            ConversionDiagnostic(
                code="graph_to_linear_result_filter_lowered",
                message=(
                    "PipelineSpec cannot preserve the graph result filter; "
                    "the linear result may additionally expose: "
                    + ", ".join(omitted_result_kinds)
                    + "."
                ),
                category=ConversionCategory.LOWERED,
                severity="warning",
                target=ConversionTarget.NODE,
                node_ids=(
                    plan.output_binding.result_node_id,
                    *tuple(sorted(set(providers.values()))),
                ),
                recommended_action=(
                    "Review the additional linear payloads before applying."
                ),
                details={
                    "omitted_result_kinds": omitted_result_kinds,
                    "provider_by_kind": providers,
                },
            )
        )

    if not parity_proven:
        diagnostics.append(
            ConversionDiagnostic(
                code="graph_to_linear_lossless_proof_pending",
                message=(
                    "Plan-digest equivalence has not yet been proven for this "
                    "conversion; it remains classified as lowered."
                ),
                category=ConversionCategory.LOWERED,
                severity="note",
                target=ConversionTarget.GRAPH,
                recommended_action=(
                    "Review the conversion report before replacing the "
                    "linear draft."
                ),
            )
        )
    return diagnostics


def graph_spec_to_pipeline_spec(spec: GraphSpec) -> GraphToPipelineConversion:
    cv_mode = graph_spec_cv_mode(spec)
    plan = compile_graph_spec(spec)
    diagnostics = _plan_conversion_diagnostics(plan)
    context = _conversion_context(spec, plan)

    if not plan.compatible:
        return ConversionReport(
            category=ConversionCategory.UNSUPPORTED,
            diagnostics=tuple(diagnostics),
            source_valid=False,
            recommended_action="Repair the graph before conversion.",
            **context,
        )
    if not plan.linear_pipeline_exportable:
        category = dominant_conversion_category(
            diagnostics,
            default=ConversionCategory.UNSUPPORTED,
        )
        return ConversionReport(
            category=category,
            diagnostics=tuple(diagnostics),
            recommended_action=(
                "Keep using the graph or resolve the reported blockers."
            ),
            **context,
        )

    nodes_by_id = {node.id: node for node in (spec.nodes or [])}
    steps: List[StepSpec] = []
    for node_id in plan.ordered_method_node_ids:
        node = nodes_by_id.get(node_id)
        if node is None:
            continue
        descriptor = get_graph_node_descriptor(node.node_type, cv_mode=cv_mode)
        if descriptor is None or bool(getattr(descriptor, "structural", False)):
            diagnostics.append(
                ConversionDiagnostic(
                    code="graph_to_linear_method_unsupported",
                    message=(
                        f'Unsupported graph node in linear export: '
                        f'"{node.node_type}".'
                    ),
                    category=ConversionCategory.UNSUPPORTED,
                    target=ConversionTarget.NODE,
                    node_ids=(node.id,),
                    recommended_action=(
                        "Remove this node or keep using the graph runtime."
                    ),
                )
            )
            return ConversionReport(
                category=ConversionCategory.UNSUPPORTED,
                diagnostics=tuple(diagnostics),
                recommended_action=(
                    "Keep using the graph or remove unsupported nodes."
                ),
                **context,
            )
        steps.append(
            new_step(
                node.node_type,
                merge_params_with_defaults(
                    node.node_type,
                    dict(node.params or {}),
                    cv_mode=cv_mode,
                ),
            )
        )
        steps[-1].id = node.id
        steps[-1].enabled = bool(getattr(node, "enabled", True))

    pipeline_spec = PipelineSpec(cv_mode=cv_mode, steps=steps)
    source_projection_digest = compiled_graph_linear_projection_digest(plan)
    roundtrip_projection_digest = ""
    parity_proven = False
    roundtrip_error = ""
    try:
        roundtrip_graph = pipeline_spec_to_graph_spec(pipeline_spec)
        roundtrip_plan = compile_graph_spec(roundtrip_graph)
        if roundtrip_plan.compatible:
            roundtrip_projection_digest = (
                compiled_graph_linear_projection_digest(roundtrip_plan)
            )
            parity_proven = (
                source_projection_digest == roundtrip_projection_digest
            )
        else:
            roundtrip_error = "; ".join(
                str(item or "").strip()
                for item in tuple(roundtrip_plan.issues or ())
                if str(item or "").strip()
            )
    except Exception as exc:
        roundtrip_error = str(exc)

    diagnostics.extend(
        _lowering_diagnostics(
            spec,
            plan,
            parity_proven=parity_proven,
        )
    )
    known_lowering_codes = {
        "graph_to_linear_disabled_methods_omitted",
        "graph_to_linear_comment_frames_omitted",
        "graph_to_linear_result_filter_lowered",
    }
    if not parity_proven and not any(
        item.code in known_lowering_codes
        for item in diagnostics
    ):
        diagnostics.append(
            ConversionDiagnostic(
                code="graph_to_linear_projection_parity_mismatch",
                message=(
                    "The generated linear projection does not have the same "
                    "normalized execution graph as the source graph."
                    + (
                        f" Round-trip compile reported: {roundtrip_error}"
                        if roundtrip_error
                        else ""
                    )
                ),
                category=ConversionCategory.LOSSY,
                target=ConversionTarget.GRAPH,
                recommended_action=(
                    "Keep the graph runtime or resolve the projection "
                    "parity difference before export."
                ),
                details={
                    "source_projection_digest": source_projection_digest,
                    "roundtrip_projection_digest": roundtrip_projection_digest,
                    "roundtrip_error": roundtrip_error,
                },
            )
        )
    category = dominant_conversion_category(
        diagnostics,
        default=(
            ConversionCategory.LOSSLESS
            if parity_proven
            else ConversionCategory.LOWERED
        ),
    )
    report_spec = (
        pipeline_spec
        if category
        in {ConversionCategory.LOSSLESS, ConversionCategory.LOWERED}
        else None
    )
    return ConversionReport(
        category=category,
        spec=report_spec,
        diagnostics=tuple(diagnostics),
        recommended_action=(
            "Review the conversion report and confirm before replacing "
            "the linear draft."
        ),
        target_semantic_digest=pipeline_spec_semantic_digest(pipeline_spec),
        source_projection_digest=source_projection_digest,
        roundtrip_projection_digest=roundtrip_projection_digest,
        parity_proven=parity_proven,
        **context,
    )


def get_available_graph_node_types(cv_mode: AppMode | str = AppMode.GENERAL) -> Set[str]:
    return set(get_graph_node_catalog(cv_mode).keys())
