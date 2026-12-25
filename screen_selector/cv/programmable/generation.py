"""Structured source generation for programmable CV Python code operations."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Callable

from llm.core.contracts import LLMInvokeRequest

from .contracts import ContractError, validate_source
from .llm_execution import AIRequestError, _bounded_text, _check_cancel, _invoke
from .model_route import PreparedModelRoute

_MAX_SOURCE_BYTES = 64 * 1024


@dataclass(frozen=True)
class GeneratedCode:
    source: str
    summary: str


def generate_code(
    instruction: str,
    contract,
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
    prompt = json.dumps(
        {
            "instruction": _bounded_text(instruction, 4096),
            "existing_source": _bounded_text(source, _MAX_SOURCE_BYTES) if source else "",
            "contract": _contract_payload(contract),
            "requirements": [
                "Return JSON object with exactly source and summary.",
            "source defines def process(inputs): and returns a dict keyed only by declared output ports.",
                "Use only numpy/cv2 supplied by the managed runtime.",
                "Do not read files, use network, invoke tools, or assume implicit inputs.",
                "Image inputs are uint8 BGR HWC; mask inputs are uint8 HW.",
                "Contours are lists or numpy arrays shaped Nx1x2; detection and element inputs are JSON records; text is str.",
                "Use the exact declared port keys. Geometry outputs are current working pixel space inherited from the connected input; do not rescale or change the coordinate frame. Preserve raster dimensions.",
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
    generated = _bounded_text(payload["source"], _MAX_SOURCE_BYTES)
    summary = _bounded_text(payload["summary"], 4096)
    try:
        validate_source(generated)
    except ContractError as exc:
        raise AIRequestError("invalid_source", "Generated source does not meet the Python code operation contract") from exc
    return GeneratedCode(source=generated, summary=summary)


def _contract_payload(contract) -> dict:
    serializer = getattr(contract, "to_dict", None)
    if not callable(serializer):
        raise AIRequestError("invalid_contract", "Python code generation requires a serializable operation contract")
    payload = serializer()
    if not isinstance(payload, dict):
        raise AIRequestError("invalid_contract", "Python code generation contract is invalid")
    return payload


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
                    "source": {"type": "string", "maxLength": _MAX_SOURCE_BYTES},
                    "summary": {"type": "string", "maxLength": 4096},
                },
            },
        },
    }


__all__ = ["GeneratedCode", "generate_code"]
