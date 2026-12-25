"""Finite linear-step authoring and exact-source execution authorization.

CV owns parameter definitions, source publication, editor state and execution.
This adapter prepares those owner contracts; it never executes model source.
"""
from __future__ import annotations

from copy import deepcopy
from typing import Mapping

from jsonschema import Draft202012Validator, ValidationError
from PySide6.QtCore import QCoreApplication

from ai_agent.contracts import ActionResult, ActionStatus
from .cv_parameter_schema import _parameter_schema, normalized_parameters

PROTECTED_CODE_PARAMS = frozenset({
    "trusted_code", "source", "source_digest", "source_contract_digest", "revision", "contract",
})
REVIEW_PIPELINE_CODE = "cv.review_pipeline_code"


def execution_runtime(panel):
    """Read the owner-selected exact CV runtime without fallback or execution."""
    from screen_selector.cv.programmable.code_process import CodeExecutionError
    from screen_selector.cv.programmable.runtime_selection import selected_cv_python

    try:
        selected_cv_python(panel=panel)
    except CodeExecutionError as exc:
        return {"available": False, "runtime_id": "cv.runtime", "issue_code": exc.code}
    return {"available": True, "runtime_id": "cv.runtime", "issue_code": ""}


def validate(schema, value):
    try:
        Draft202012Validator(schema).validate(value)
    except ValidationError as exc:
        raise ValueError(exc.message) from exc


def step_patch_schema(definition):
    step_type = definition.type
    properties = {}
    for param in definition.params:
        if step_type == "python_code" and param.name in PROTECTED_CODE_PARAMS:
            continue
        schema = _parameter_schema(param, step_type=step_type)
        if step_type == "python_code":
            from .cv_workflow_schemas import _CODE_SETTINGS
            schema = _CODE_SETTINGS.get(param.name, None)
        if schema is not None:
            properties[param.name] = schema
    result = {"type": "object", "additionalProperties": False, "maxProperties": 32,
              "properties": properties}
    if step_type == "layout_regions":
        from vision.cv_algorithms.layout_regions import layout_rules_definitions
        result["$defs"] = layout_rules_definitions()
    return result


def patch_step_params(step, patch, definitions):
    if not isinstance(patch, Mapping):
        raise ValueError("Step params must be an object.")
    definition = definitions[step.type]
    validate(step_patch_schema(definition), dict(patch))
    if "rules" in patch:
        from vision.cv_algorithms.layout_regions import validate_layout_rules
        validate_layout_rules(patch["rules"])
    params = normalized_parameters(definition.params, definition.default_params,
                                   {**step.params, **deepcopy(dict(patch))})
    if any(params.get(key) != value for key, value in patch.items()):
        raise ValueError("Step parameters require normalization; use the declared parameter values.")
    # Changing execution limits invalidates the previous exact review as well.
    if step.type == "python_code" and params != step.params:
        params["trusted_code"] = False
    return params


def build_step(raw, definitions, resolve_type, *, panel=None, cv_mode="general"):
    from screen_selector.cv.pipeline.models import new_step
    from screen_selector.cv.methods.core.authoring import seed_new_operation_params
    if isinstance(raw, Mapping):
        if set(raw) - {"step_type", "params", "enabled"}:
            raise ValueError("Unsupported linear step fields.")
        token = raw.get("step_type")
        patch = raw.get("params", {})
        enabled = raw.get("enabled", True)
        if type(enabled) is not bool:
            raise ValueError("Step enabled must be boolean.")
    else:
        token, patch, enabled = raw, {}, True
    if not isinstance(token, str) or not token.strip():
        raise ValueError("A linear step requires a step_type.")
    resolved = resolve_type(token.strip(), definitions)
    if not resolved:
        raise ValueError(f"Unknown CV pipeline step: {token!r}")
    params = seed_new_operation_params(panel, resolved, cv_mode=cv_mode, explicit_params=patch)
    step = new_step(resolved, params)
    step.params = patch_step_params(step, patch, definitions)
    step.enabled = enabled
    return step, token.strip()


def find_step(steps, step_id):
    matches = [step for step in steps if step.id == step_id]
    if len(matches) != 1:
        raise ValueError("step_id must identify exactly one current linear step.")
    return matches[0]


def publish_step_code(step, operation, definitions):
    from screen_selector.cv.programmable.contracts import publish_source, resolve_contract
    from .cv_workflow_schemas import cv_workflow_input_schemas
    validate(cv_workflow_input_schemas()["cv.patch_pipeline_spec"], {"operations": [dict(operation)]})
    if set(operation) - {"op", "step_id", "source", "expected_source_revision", "contract", "title", "timeout_seconds", "memory_limit_mb"}:
        raise ValueError("Unsupported code publication fields.")
    if step.type != "python_code":
        raise ValueError("Code can be published only to a python_code step.")
    if type(step.params.get("revision", 0)) is not int or operation["expected_source_revision"] != step.params.get("revision", 0):
        raise ValueError("The published code revision changed; read the current step again.")
    settings = {key: operation[key] for key in ("title", "timeout_seconds", "memory_limit_mb") if key in operation}
    params = patch_step_params(step, settings, definitions)
    if "contract" in operation:
        params["contract"] = deepcopy(operation["contract"])
    resolve_contract(params, "python_code")
    params = publish_source(params, operation["source"])
    params["trusted_code"] = False
    return params


def code_receipt(step):
    return {"step_id": step.id, **{key: deepcopy(step.params.get(key)) for key in
            ("source_digest", "source_contract_digest", "revision", "trusted_code")}}


def describe_steps(current):
    from screen_selector.cv.pipeline.registry import get_step_definitions_from_registry
    definitions = get_step_definitions_from_registry(cv_mode=current.cv_mode)
    result = []
    for step in current.steps[:24]:
        definition = definitions.get(step.type)
        params = deepcopy(step.params)
        # Reads expose publication identity, not arbitrary source text/model paths.
        params = {key: value for key, value in params.items() if key in
                  set(step_patch_schema(definition)["properties"] if definition else ()) |
                  ({"source_digest", "source_contract_digest", "revision", "trusted_code", "contract"}
                   if step.type == "python_code" else set())}
        result.append({"step_id": step.id, "step_type": step.type, "enabled": step.enabled,
                       "params": params, "editable_patch_schema": step_patch_schema(definition) if definition else {}})
    return result


def review_pipeline_code(adapter, request, spec, status):
    from .cv import (_current_pipeline_editor, _serialize_current_pipeline_spec,
                     _apply_pipeline_editor_transition, _preview_token_digest)
    from screen_selector.cv.pipeline.models import deserialize_pipeline_spec
    from screen_selector.cv.programmable.contracts import validate_published_source

    editor, error = _current_pipeline_editor(adapter.cv, spec, adapter_key=adapter.key)
    if error:
        return error

    def prepare():
        try:
            from .cv_workflow_schemas import cv_workflow_input_schemas
            Draft202012Validator(cv_workflow_input_schemas()[REVIEW_PIPELINE_CODE]).validate(dict(request.input_payload))
            before = _serialize_current_pipeline_spec(editor)
            after_spec = deserialize_pipeline_spec(before)
            step = find_step(after_spec.steps, request.input_payload["step_id"])
            if step.type != "python_code":
                raise ValueError("Review requires a python_code step.")
            source = validate_published_source(step.params)
            for key in ("source_digest", "source_contract_digest"):
                if request.input_payload[key] != step.params[key]:
                    raise ValueError("Code publication identity changed; request a new review.")
            step.params["trusted_code"] = True
            from screen_selector.cv.pipeline.models import serialize_pipeline_spec
            return {"adapter_key": "cv", "step_id": step.id, "source": source,
                    "contract": deepcopy(step.params["contract"]), **code_receipt(step),
                    "review_required": "exact_source_authorization",
                    "context_summary": {"step_id": step.id, "step_type": step.type, "code_review": True},
                    "previous_pipeline_spec": before, "patched_pipeline_spec": serialize_pipeline_spec(after_spec),
                    "previous_pipeline_authority_generation": editor.get_pipeline_authority_generation()}, None
        except Exception as exc:
            return None, ActionResult.failed(kind=spec.kind, competence=spec.competence,
                    code="agent.cv.code_review_invalid", message=str(exc))

    payload, error, token = adapter._previews.resolve(request, spec, status, prepare, owner=editor)
    if error:
        return error
    if status is ActionStatus.PREVIEW:
        return ActionResult(status=status, kind=spec.kind, competence=spec.competence,
            message=QCoreApplication.translate("AgentCVCodeReview", "Проверьте исходный код и разрешите локальное исполнение выбранного шага CV."),
            preview_payload=payload, preview_token=token, requires_confirmation=True)
    if not request.confirmed:
        return ActionResult.blocked(kind=spec.kind, competence=spec.competence,
            code="agent.cv.code_review_confirmation_required", message=QCoreApplication.translate(
                "AgentCVCodeReview", "Для исполнения опубликованного кода нужно подтверждение его проверки."))
    try:
        _apply_pipeline_editor_transition(editor, deserialize_pipeline_spec(payload["patched_pipeline_spec"]),
            panel=adapter.cv, previous_payload=payload["previous_pipeline_spec"], silent=False, mutation_operation=spec.kind,
            expected_authority_generation=payload["previous_pipeline_authority_generation"])
        applied = _serialize_current_pipeline_spec(editor)
        verified = find_step(deserialize_pipeline_spec(applied).steps, payload["step_id"])
        validate_published_source(verified.params)
        expected = find_step(deserialize_pipeline_spec(payload["patched_pipeline_spec"]).steps, payload["step_id"])
        if verified.params != expected.params or verified.params["trusted_code"] is not True:
            raise ValueError("Code review postcondition failed.")
    except Exception as exc:
        return ActionResult.failed(kind=spec.kind, competence=spec.competence,
            code="agent.cv.code_review_stale", message=str(exc))
    return ActionResult(status=status, kind=spec.kind, competence=spec.competence,
        message=QCoreApplication.translate("AgentCVCodeReview", "Проверка кода подтверждена для выбранного шага CV."),
        output_payload={**payload, "review_receipt": {**code_receipt(verified), "reviewed": True},
            "applied_preview_token_digest": _preview_token_digest(token),
            "revert_token": {"kind": spec.kind, "adapter_key": "cv", "competence": spec.competence,
                "previous_pipeline_spec": payload["previous_pipeline_spec"], "applied_pipeline_spec": applied,
                "applied_pipeline_authority_generation": editor.get_pipeline_authority_generation()}})
