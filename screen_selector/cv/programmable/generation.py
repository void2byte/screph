"""Structured source generation for programmable CV Python code operations."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Callable

from llm.core.contracts import LLMInvokeRequest

from .contracts import (
    ContractError, MAX_SOURCE_BYTES, OperationContract, publish_source, python_code_authoring_contract,
)
from .llm_execution import AIRequestError, _bounded_text, _check_cancel, _invoke
from .model_route import PreparedModelRoute


@dataclass(frozen=True)
class GeneratedCode:
    source: str
    summary: str


def generate_code(
    instruction: str,
    contract: OperationContract,
    *,
    source: str = "",
    route: PreparedModelRoute,
    cancel_requested: Callable[[], bool] | None = None,
    invoke: Callable[[LLMInvokeRequest], object] | None = None,
) -> GeneratedCode:
    """Generate one reviewable function; execution remains the Python code operation owner's job."""
    if route.role != "codegen":
        raise AIRequestError("invalid_route", "Python code generation requires a codegen model route")
    _check_cancel(cancel_requested)
    params = {"contract": contract.to_dict()}
    guidance = python_code_authoring_contract(params)
    prompt = json.dumps(
        {
            "instruction": _bounded_text(instruction, 4096),
            "existing_source": _bounded_text(source, MAX_SOURCE_BYTES) if source else "",
            "contract": params["contract"],
            "port_rules": guidance["port_rules"],
            "coordinates": guidance["coordinates"],
            "payloads": guidance["payloads"],
            "requirements": [
                "Return JSON object with exactly source and summary.",
                "Define def process(inputs). Use the existing ports unless the task calls for a different interface. "
                "To change the interface, declare INPUTS and/or OUTPUTS at module level.",
                "Import dependencies explicitly. Prefer numpy and cv2 unless the task calls for other installed libraries.",
                "Do not read files, use network, invoke tools, or assume implicit inputs.",
            ],
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )
    request = LLMInvokeRequest(
        profile_id=route.profile_id,
        model_id=route.model_id,
        feature="codegen",
        expected_profile=route.profile,
        system_prompt="You produce constrained programmable CV source as strict JSON only. You have no tools or workspace.",
        user_prompt=prompt,
        response_format=_generation_response_format(route),
        timeout_seconds=60,
        retry_count=0,
        cancel_requested=cancel_requested,
        allow_tool_calls_passthrough=False,
    )
    response = _invoke(request, route, invoke)
    _check_cancel(cancel_requested)
    error_code = str(getattr(response, "error_code", "") or "").strip()
    if error_code:
        raise AIRequestError(
            error_code,
            "The selected model did not complete the Python code generation request",
        )
    try:
        payload = json.loads(str(getattr(response, "text", "") or ""))
    except ValueError as exc:
        raise AIRequestError("invalid_json", "Python code generator response is not valid JSON") from exc
    if not isinstance(payload, dict) or set(payload) != {"source", "summary"}:
        raise AIRequestError("invalid_response", "Python code generator response must contain source and summary only")
    generated = _bounded_text(payload["source"], MAX_SOURCE_BYTES)
    summary = _bounded_text(payload["summary"], 4096)
    try:
        publish_source(params, generated)
    except ContractError as exc:
        raise AIRequestError("invalid_source", "Generated source does not meet the Python code operation contract") from exc
    return GeneratedCode(source=generated, summary=summary)


def _generation_response_format(route: PreparedModelRoute) -> dict[str, object]:
    if route.profile.kind != "chatgpt":
        return {"type": "json_object"}
    return {
        "type": "json_schema",
        "json_schema": {
            "name": "programmable_cv_code_method",
            "strict": True,
            "schema": {
                "type": "object",
                "additionalProperties": False,
                "required": ["source", "summary"],
                "properties": {
                    "source": {"type": "string", "maxLength": MAX_SOURCE_BYTES},
                    "summary": {"type": "string", "maxLength": 4096},
                },
            },
        },
    }


__all__ = ["GeneratedCode", "generate_code"]
