"""Bounded catalog descriptions, independent of the currently selected recipe."""

from __future__ import annotations

from dataclasses import asdict
import json
from pathlib import Path

from PySide6.QtCore import QCoreApplication

from ..contracts import ActionResult, ActionStatus
from .cv_parameter_schema import _parameter_schema
from .cv_payloads import canonical_json


MAX_CONTRACT_BYTES = 65536
MAX_PARAMETERS = 128
MAX_PORTS = 64


class _DescriptionBlocked(ValueError):
    pass


def describe_operation(panel, request, spec):
    """Read existing owners; never select, configure, run, or install anything."""
    try:
        category, key = request.input_payload["category"], request.input_payload["key"]
        if category not in {"method", "step", "node"} or not isinstance(key, str) or not 1 <= len(key) <= 96:
            raise _DescriptionBlocked("agent.cv.operation_selector_invalid")
        contract = _contract(panel, category, key)
        encoded = canonical_json(contract)
        if len(encoded.encode("utf-8")) > MAX_CONTRACT_BYTES:
            raise _DescriptionBlocked("agent.cv.operation_contract_too_large")
        # Copy and normalize tuples only after proving the complete contract
        # fits. Never drop a parameter, choice or schema branch to fit a limit.
        return ActionResult(status=ActionStatus.APPLIED, kind=spec.kind, competence=spec.competence,
                            message=spec.title, output_payload=json.loads(encoded))
    except _DescriptionBlocked as error:
        return ActionResult.blocked(kind=spec.kind, competence=spec.competence, code=str(error),
                                    message=QCoreApplication.translate("AgentCVOperationDescription",
                                        "Описание операции недоступно или превышает допустимый размер."))
    except Exception as error:
        return ActionResult.blocked(kind=spec.kind, competence=spec.competence,
                                    code="agent.cv.operation_contract_unavailable",
                                    message=QCoreApplication.translate("AgentCVOperationDescription",
                                        "Не удалось прочитать контракт операции из её каталога."),
                                    details={"reason": type(error).__name__})


def _contract(panel, category, key):
    from screen_selector.cv.settings_access import cv_method_catalog_mode_for_panel
    from screen_selector.cv.methods.core.registry import get_method, get_method_by_step_type
    from screen_selector.cv.pipeline.registry import get_step_definitions_from_registry
    from screen_selector.cv.pipeline.method_graph_ui.catalog import get_graph_node_catalog

    mode = cv_method_catalog_mode_for_panel(panel, context="CVAgent.describe_operation")
    if mode is None:
        raise _DescriptionBlocked("agent.cv.method_catalog_unavailable")
    method = None
    if category == "method":
        from screen_selector.cv.panel.method_catalog import available_single_method_entries
        if key not in {entry[2] for entry in available_single_method_entries(panel)}:
            raise _DescriptionBlocked("agent.cv.operation_unknown")
        method = get_method(key, cv_mode=mode)
        if method is None:
            # Saved operations can appear in the picker without a registered
            # method contract. Do not invent their schema or inspect source.
            raise _DescriptionBlocked("agent.cv.operation_contract_unavailable")
        descriptor = method.get_descriptor()
        definitions = tuple(method.get_params_schema(panel) or ())
        defaults = dict(method.get_default_params(panel) or {})
        source = "methods.core.registry"
        schema_available = True
    elif category == "step":
        definition = get_step_definitions_from_registry(cv_mode=mode).get(key)
        method = get_method_by_step_type(key, cv_mode=mode)
        if definition is None or method is None:
            raise _DescriptionBlocked("agent.cv.operation_unknown")
        descriptor = method.get_descriptor()
        definitions, defaults = tuple(definition.params), dict(definition.default_params)
        source = "pipeline.registry"
        schema_available = True
    else:
        descriptor = get_graph_node_catalog(mode).get(key)
        if descriptor is None:
            raise _DescriptionBlocked("agent.cv.operation_unknown")
        method = get_method_by_step_type(key, cv_mode=mode)
        definition = get_step_definitions_from_registry(cv_mode=mode).get(key) if method is not None else None
        if method is not None and definition is None:
            raise _DescriptionBlocked("agent.cv.operation_contract_unavailable")
        from screen_selector.cv.pipeline.method_graph_ui.control_contracts import control_defaults, control_parameters
        from screen_selector.cv.pipeline.method_graph_ui.composition_contracts import composition_parameters
        definitions = tuple(definition.params) if definition is not None else (
            control_parameters(key) or composition_parameters(key))
        defaults = dict(descriptor.default_params)
        source = "pipeline.method_graph_ui.catalog"
        schema_available = definition is not None or bool(definitions) or control_defaults(key) is not None
    if len(definitions) > MAX_PARAMETERS or len(defaults) > MAX_PARAMETERS:
        raise _DescriptionBlocked("agent.cv.operation_contract_too_large")
    step_type = str(getattr(method, "step_type", "") or "")
    if step_type == "python_code":
        from .cv_pipeline_authoring import PROTECTED_CODE_PARAMS
        from .cv_workflow_schemas import _CODE_SETTINGS
    elif step_type == "ai_request" and category == "node":
        from .cv_workflow_schemas import _AI_GRAPH_SETTINGS
    properties, parameters = {}, []
    names = set()
    for parameter in definitions:
        if not parameter.name or parameter.name in names:
            raise _DescriptionBlocked("agent.cv.operation_contract_unavailable")
        names.add(parameter.name)
        constraint = _parameter_schema(parameter, step_type=step_type or key)
        if step_type == "python_code":
            if parameter.name in PROTECTED_CODE_PARAMS:
                constraint = None
            elif category in {"step", "node"}:
                constraint = _CODE_SETTINGS.get(parameter.name)
        elif step_type == "ai_request" and category == "node":
            constraint = _AI_GRAPH_SETTINGS.get(parameter.name, constraint)
        elif category == "node" and key in {"roi_map", "graph_subgraph", "graph_repeat"} and parameter.name in {"arguments", "stop_condition"}:
            from .cv_workflow_schemas import _GRAPH_PARAMS
            constraint = _GRAPH_PARAMS["properties"][parameter.name]
        if constraint is not None:
            properties[parameter.name] = constraint
        parameters.append({**asdict(parameter), "agent_editable": constraint is not None})
    patch = {"type": "object", "additionalProperties": False, "minProperties": int(bool(properties)),
             "maxProperties": 32, "properties": properties}
    if step_type == "layout_regions":
        from vision.cv_algorithms.layout_regions import layout_rules_definitions
        patch["$defs"] = layout_rules_definitions()
    discovery = getattr(descriptor, "discovery", None)
    result = {
        "schema_version": "cv.operation-description.v1", "cv_mode": mode.value,
        "selector": {"category": category, "key": key}, "definition_source": source,
        "operation": {
            "name": str(getattr(method, "name", "") or key), "step_type": step_type,
            "title": str(getattr(descriptor, "title", "") or getattr(descriptor, "display_name", "") or key),
            "role": _enum_value(getattr(descriptor, "role", "method")),
            "structural": bool(getattr(descriptor, "structural", False)),
            "changes_geometry": bool(descriptor.changes_geometry),
            "spatial_behavior": asdict(descriptor.spatial_behavior),
            "runtime_supported": getattr(descriptor, "runtime_supported", None),
            "runtime_note": str(getattr(descriptor, "runtime_note", "") or ""),
            "discovery": asdict(discovery) if discovery is not None else {},
        },
        "parameter_schema_available": schema_available, "parameters": parameters,
        "defaults": defaults, "editable_patch_schema": patch,
        "inputs": _ports(descriptor.inputs), "outputs": _ports(descriptor.outputs),
        "dependencies": _dependencies(panel, method),
        "limits": {"contract_bytes": MAX_CONTRACT_BYTES, "parameter_count": MAX_PARAMETERS,
                   "ports_per_direction": MAX_PORTS, "truncated": False},
    }
    if category == "node" and key.startswith("temporal_"):
        from screen_selector.cv.providers.composition import build_temporal_provider_registry
        from screen_selector.cv.providers.parameters import graph_parameter_contract

        providers = []
        for provider in build_temporal_provider_registry(mode).descriptors():
            outputs = dict(provider.capability.graph_outputs).get(key)
            if outputs:
                providers.append({
                    "provider_id": provider.provider_id,
                    "available": provider.available,
                    "outputs": list(outputs),
                    "required_seed_kinds": [seed.value for seed in provider.capability.required_seed_kinds],
                    "parameter_schema": graph_parameter_contract(provider),
                })
        if providers:
            result["providers"] = providers
            result["parameter_schema_available"] = True
            result["editable_patch_schema"] = {
                "anyOf": [dict(row["parameter_schema"], minProperties=1) for row in providers],
            }
    if step_type == "python_code":
        from screen_selector.cv.programmable.contracts import python_code_authoring_contract
        result["authoring_contract"] = python_code_authoring_contract(defaults)
    return result


def _enum_value(value):
    return str(getattr(value, "value", value))


def _ports(ports):
    if len(ports) > MAX_PORTS:
        raise _DescriptionBlocked("agent.cv.operation_contract_too_large")
    return [{"key": port.key, "kind": _enum_value(port.kind), "label": port.label,
             "optional": bool(port.optional), "multi_input": bool(getattr(port, "multi_input", False)),
             "description": port.description} for port in ports]


def _dependencies(panel, method):
    # Registration, graph compatibility and local asset presence each answer
    # different questions. None proves complete operation runtime readiness.
    result = {"operation_readiness": "unknown", "scope": "unassessed", "checks": [],
              "reason": "no_operation_readiness_provider"}
    if method is None or method.step_type != "omniparser":
        return result
    result.update(scope="local_model_assets", reason="passive_asset_probe_unavailable")
    try:
        from capability_registry.contracts import ProbeClass, ProbeRequest
        from capability_registry.providers.cv_assets import CVAssetsPassiveIOProvider, OMNIPARSER_CAPABILITY_ID
        from utils.app_paths import get_runtime_file
        from vision.model_settings_access import OmniParserRuntimeSettings

        settings = OmniParserRuntimeSettings.load(getattr(panel, "settings_manager", None),
                                                 report_missing_backend=False)
        # This provider describes the default store. Do not launder a ready
        # default-store snapshot into readiness of a different selected store.
        if Path(settings.models_dir).expanduser().resolve() != Path(get_runtime_file("ml_models", "omniparser")).resolve():
            result["reason"] = "selected_model_store_not_covered"
            return result
        provider = CVAssetsPassiveIOProvider()
        snapshots = tuple(provider.probe(ProbeRequest(probe_class=ProbeClass.PASSIVE_IO)))
        snapshot = next((item for item in snapshots if item.capability_id == OMNIPARSER_CAPABILITY_ID), None)
        if snapshot is None:
            return result
        result.update(reason="assets_only_not_inference_or_runtime_readiness", checks=[snapshot.to_dict()],
                      unassessed_required_capabilities=list(provider.definitions()[0].required_capability_ids))
    except Exception as error:
        result["reason"] = "passive_asset_probe_unavailable"
        result["probe_error"] = type(error).__name__
    return result
