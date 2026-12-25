"""Inference-only LLM execution for programmable CV AI requests."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Callable, Mapping

from llm.core.contracts import LLMInvokeRequest
from llm.core.router import LLMRuntimeRouter
from llm.core.profiles import LLMProfileService

from .llm_attachments import AttachmentError, create_image_attachments
from .model_route import PreparedModelRoute

_MAX_PROMPT_BYTES = 48 * 1024
_MAX_TEXT_BYTES = 16 * 1024
_MAX_ITEMS_PER_PORT = 256
_ALLOWED_KINDS = frozenset({"image", "mask", "contours", "detections", "elements", "text"})
_GEOMETRY_KINDS = frozenset({"contours", "detections", "elements"})
_RECORD_GEOMETRY_FIELDS = (
    "geometry", "bbox", "box", "xyxy", "xywh", "bounds", "points", "contour", "center",
)
_RECORD_SEMANTIC_FIELDS = (
    "label", "class_name", "class_id", "score", "confidence", "text",
    "type", "role", "element_type", "name", "title", "description",
)


class AIRequestError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class AIRequestResult:
    outputs: dict[str, object]
    metrics: Mapping[str, object]


def execute_ai_request(
    instruction: str,
    inputs: Mapping[str, object],
    contract,
    *,
    route: PreparedModelRoute,
    metadata: Mapping[str, object] | None = None,
    timeout_seconds: float = 60,
    cancel_requested: Callable[[], bool] | None = None,
    invoke: Callable[[LLMInvokeRequest], object] | None = None,
) -> AIRequestResult:
    """Ask one selected model for strict decisions; it cannot run tools or code."""
    _check_cancel(cancel_requested)
    if not isinstance(inputs, Mapping):
        raise AIRequestError("invalid_input", "AI request inputs must be a mapping")
    timeout = _bounded_timeout(timeout_seconds)
    context, snapshots, attachments = _prepare_context(inputs, contract, metadata, route)
    try:
        prompt = _json_bytes(
            {
                "instruction": _bounded_text(instruction, 4096),
                "inputs": context,
                "response_contract": _response_contract(contract),
            },
            maximum=_MAX_PROMPT_BYTES,
        )
        request = LLMInvokeRequest(
            profile_id=route.profile_id,
            model_id=route.model_id,
            feature=route.role,
            expected_profile=route.profile,
            system_prompt=(
                "You are an inference-only CV AI request. Return exactly one JSON object. "
                "Do not call tools, write code, access files, or invent geometry."
            ),
            user_prompt=prompt,
            response_format=_ai_request_response_format(route, contract),
            timeout_seconds=timeout,
            retry_count=0,
            image_paths=tuple(str(path) for path in attachments.paths),
            cancel_requested=cancel_requested,
            allow_tool_calls_passthrough=False,
        )
        response = _invoke(request, route, invoke)
        _check_cancel(cancel_requested)
        error_code = str(getattr(response, "error_code", "") or "")
        if error_code:
            raise AIRequestError(error_code, "The selected model did not complete the AI request")
        raw = str(getattr(response, "text", "") or "")
        payload = _parse_response(raw)
        outputs = _validate_outputs(payload, contract, snapshots)
    finally:
        attachments.cleanup()
    usage = getattr(response, "usage", None)
    metrics = MappingProxyType(
        {
            "profile_id": str(getattr(response, "profile_id", route.profile_id) or route.profile_id),
            "model_id": str(getattr(response, "model", route.model_id) or route.model_id),
            "latency_ms": _bounded_int(getattr(response, "latency_ms", 0), 0, 3_600_000),
            "prompt_tokens": _bounded_int(getattr(usage, "prompt_tokens", 0), 0, 10_000_000),
            "completion_tokens": _bounded_int(getattr(usage, "completion_tokens", 0), 0, 10_000_000),
        }
    )
    return AIRequestResult(outputs=outputs, metrics=metrics)


def _invoke(request: LLMInvokeRequest, route: PreparedModelRoute, invoke):
    if invoke is not None:
        return invoke(request)
    service = route._profile_service
    if not isinstance(service, LLMProfileService):
        raise AIRequestError("router_required", "AI request route has no owned profile service")
    return LLMRuntimeRouter(service).invoke(request)


def _prepare_context(inputs: Mapping[str, object], contract, metadata, route: PreparedModelRoute):
    ports = _ports(contract, "inputs")
    allowed = {str(getattr(port, "key", "")): str(getattr(port, "kind", "")) for port in ports}
    context: dict[str, object] = {}
    snapshots: dict[str, dict[str, object]] = {}
    for port in ports:
        key = str(getattr(port, "key", ""))
        if key not in inputs and not bool(getattr(port, "optional", False)):
            raise AIRequestError("missing_input", f"AI request input is required: {key}")
    image_ports = [port for port in ports if str(getattr(port, "kind", "")) in {"image", "mask"} and str(getattr(port, "key", "")) in inputs]
    if image_ports and not route.accepts_images:
        raise AIRequestError("vision_not_supported", "The selected model has no positive image-input capability")
    for key, value in inputs.items():
        key = str(key)
        kind = allowed.get(key)
        if kind not in _ALLOWED_KINDS:
            raise AIRequestError("unknown_input", f"Input port is not declared: {key}")
        if kind == "image":
            context[key] = {"kind": "image", "attachment": True}
        elif kind in _GEOMETRY_KINDS:
            rows, snapshot = _geometry_rows(value, kind)
            context[key] = {"kind": kind, "items": rows}
            snapshots[key] = snapshot
        elif kind == "text":
            context[key] = {"kind": "text", "value": _text_value(value)}
        elif kind == "mask":
            context[key] = {"kind": "mask", "attachment": True}
    safe_metadata = _safe_metadata(metadata)
    try:
        attachments = create_image_attachments(inputs, ports)
    except AttachmentError as exc:
        raise AIRequestError("invalid_image", str(exc)) from exc
    for key, index in attachments.port_indexes.items():
        payload = context.get(key)
        if isinstance(payload, dict):
            payload["attachment_index"] = int(index)
            payload["attachment_format"] = "png"
    return {"ports": context, "metadata": safe_metadata}, snapshots, attachments


def _response_contract(contract) -> dict[str, object]:
    outputs = []
    for port in _ports(contract, "outputs"):
        key, kind = str(getattr(port, "key", "")), str(getattr(port, "kind", ""))
        if not key or kind not in _ALLOWED_KINDS:
            raise AIRequestError("invalid_contract", "Invalid AI request output contract")
        outputs.append({"key": key, "kind": kind, "optional": bool(getattr(port, "optional", False))})
    return {
        "status": ["selected", "none", "insufficient_input", "refusal"],
        "outputs": outputs,
        "selection": "Geometry output values must be {selected_ids: [incoming stable ids]}",
    }


def _ai_request_response_format(route: PreparedModelRoute, contract) -> dict[str, object]:
    if route.profile.kind != "chatgpt":
        return {"type": "json_object"}
    properties: dict[str, object] = {}
    required: list[str] = []
    for port in _ports(contract, "outputs"):
        key = str(getattr(port, "key", ""))
        kind = str(getattr(port, "kind", ""))
        if not key:
            raise AIRequestError("invalid_contract", "Invalid AI request output contract")
        if kind == "text":
            properties[key] = {"type": "string", "maxLength": _MAX_TEXT_BYTES}
        elif kind in _GEOMETRY_KINDS:
            properties[key] = {
                "type": "object",
                "additionalProperties": False,
                "required": ["selected_ids"],
                "properties": {
                    "selected_ids": {
                        "type": "array",
                        "maxItems": _MAX_ITEMS_PER_PORT,
                        "items": {"type": "string"},
                    }
                },
            }
        else:
            raise AIRequestError(
                "unsupported_output",
                f"AI request output kind requires an explicit adapter: {kind}",
            )
        required.append(key)
    return {
        "type": "json_schema",
        "json_schema": {
            "name": "programmable_cv_ai_method",
            "strict": True,
            "schema": {
                "type": "object",
                "additionalProperties": False,
                "required": ["status", "outputs"],
                "properties": {
                    "status": {
                        "type": "string",
                        "enum": ["selected", "none", "insufficient_input", "refusal"],
                    },
                    "outputs": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": required,
                        "properties": properties,
                    },
                },
            },
        },
    }


def _parse_response(raw: str) -> dict[str, object]:
    if len(raw.encode("utf-8", errors="ignore")) > _MAX_PROMPT_BYTES:
        raise AIRequestError("response_too_large", "Model response exceeds the operation limit")
    try:
        value = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise AIRequestError("invalid_json", "Model response is not valid JSON") from exc
    if not isinstance(value, dict):
        raise AIRequestError("invalid_response", "Model response must be an object")
    status = value.get("status")
    if status in {"insufficient_input", "refusal"}:
        raise AIRequestError(str(status), "The model could not produce a CV result")
    if status not in {"selected", "none"}:
        raise AIRequestError("invalid_status", "Model response has an invalid status")
    if not isinstance(value.get("outputs"), dict):
        raise AIRequestError("invalid_response", "Model response needs an outputs object")
    return value


def _validate_outputs(payload: dict[str, object], contract, snapshots: Mapping[str, dict[str, object]]) -> dict[str, object]:
    raw_outputs = payload["outputs"]
    assert isinstance(raw_outputs, dict)
    declared = {str(getattr(port, "key", "")): port for port in _ports(contract, "outputs")}
    if set(raw_outputs) - set(declared):
        raise AIRequestError("unknown_output", "The model returned an undeclared output")
    result: dict[str, object] = {}
    for key, port in declared.items():
        optional = bool(getattr(port, "optional", False))
        kind = str(getattr(port, "kind", ""))
        if key not in raw_outputs:
            if optional:
                continue
            raise AIRequestError("missing_output", f"The model omitted required output: {key}")
        value = raw_outputs[key]
        if payload.get("status") == "none" and kind == "text" and value != "":
            raise AIRequestError("invalid_none", "A none response must return an empty text output")
        if payload.get("status") == "none" and kind in _GEOMETRY_KINDS:
            if not isinstance(value, Mapping) or value.get("selected_ids") != []:
                raise AIRequestError("invalid_none", "A none response must not select geometry")
        if kind in _GEOMETRY_KINDS:
            result[key] = _select_original(value, kind, snapshots)
        elif kind == "text":
            result[key] = _bounded_text(value, _MAX_TEXT_BYTES)
        else:
            raise AIRequestError("unsupported_output", f"AI request output kind requires an explicit adapter: {kind}")
    return result


def _select_original(value: object, kind: str, snapshots: Mapping[str, dict[str, object]]) -> list[object]:
    if not isinstance(value, Mapping) or set(value) != {"selected_ids"}:
        raise AIRequestError("invalid_selection", "Geometry output must contain only selected_ids")
    ids = value.get("selected_ids")
    if not isinstance(ids, list) or len(ids) > _MAX_ITEMS_PER_PORT:
        raise AIRequestError("invalid_selection", "selected_ids must be a bounded list")
    candidates: dict[str, object] = {}
    for snapshot in snapshots.values():
        if snapshot.get("kind") == kind:
            candidates.update(snapshot["items"])
    selected: list[object] = []
    seen: set[str] = set()
    for raw_id in ids:
        item_id = str(raw_id)
        if not item_id or item_id in seen or item_id not in candidates:
            raise AIRequestError("invalid_selection", "The model selected an unknown or duplicate stable id")
        seen.add(item_id)
        selected.append(candidates[item_id])
    return selected


def _geometry_rows(value: object, kind: str) -> tuple[list[dict[str, object]], dict[str, object]]:
    if not isinstance(value, (list, tuple)) or len(value) > _MAX_ITEMS_PER_PORT:
        # ndarray and other sequence-like CV payloads are accepted without
        # converting the original items, so selection can return them exactly.
        if not (hasattr(value, "__len__") and hasattr(value, "__iter__")):
            raise AIRequestError("invalid_geometry", f"{kind} must be a bounded sequence")
        if len(value) > _MAX_ITEMS_PER_PORT:  # type: ignore[arg-type]
            raise AIRequestError("invalid_geometry", f"{kind} must be a bounded sequence")
    rows: list[dict[str, object]] = []
    snapshot: dict[str, object] = {"kind": kind, "items": {}}
    items = snapshot["items"]
    assert isinstance(items, dict)
    for index, item in enumerate(value):  # type: ignore[arg-type]
        original = item
        if not isinstance(item, Mapping):
            item = {"geometry": _finite_geometry(item)}
        item_id = str(item.get("id") or index)
        if not item_id or item_id in items:
            raise AIRequestError("invalid_geometry", "Incoming geometry ids must be unique")
        items[item_id] = original
        if kind in {"detections", "elements"}:
            rows.append(_record_prompt_item(item, item_id, kind))
        else:
            rows.append({"id": item_id, "geometry": _finite_geometry(item.get("geometry", item.get("points", item.get("bbox", {}))))})
    return rows, snapshot


def _record_prompt_item(item: Mapping[str, object], item_id: str, kind: str) -> dict[str, object]:
    geometry: dict[str, object] = {}
    for key in _RECORD_GEOMETRY_FIELDS:
        if key in item:
            geometry[key] = _finite_geometry(item[key])
    for fields, name in (
        (("x", "y", "w", "h"), "xywh"),
        (("x", "y", "width", "height"), "xywh"),
        (("left", "top", "right", "bottom"), "xyxy"),
    ):
        if all(key in item for key in fields):
            geometry[name] = {key: _finite_geometry(item[key]) for key in fields}
    if not geometry:
        raise AIRequestError(
            "invalid_geometry",
            f"{kind} record needs a recognized bounded geometry field",
        )
    semantic = {
        key: _semantic_value(item[key])
        for key in _RECORD_SEMANTIC_FIELDS
        if key in item
    }
    result: dict[str, object] = {"id": item_id, "geometry": geometry}
    if semantic:
        result["semantic"] = semantic
    return result


def _semantic_value(value: object) -> object:
    if isinstance(value, str):
        return _bounded_text(value, 512)
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and math.isfinite(float(value)):
        return value
    raise AIRequestError("invalid_geometry", "Geometry semantic fields must be finite scalars or short text")


def _finite_geometry(value: object) -> object:
    if hasattr(value, "tolist"):
        value = value.tolist()
    if isinstance(value, bool) or value is None:
        raise AIRequestError("invalid_geometry", "Geometry must contain finite numeric values")
    if isinstance(value, (int, float)):
        if not math.isfinite(float(value)):
            raise AIRequestError("invalid_geometry", "Geometry must contain finite numeric values")
        return value
    if isinstance(value, (list, tuple)):
        if len(value) > _MAX_ITEMS_PER_PORT:
            raise AIRequestError("invalid_geometry", "Geometry is too large")
        return [_finite_geometry(item) for item in value]
    if isinstance(value, Mapping):
        if len(value) > 32:
            raise AIRequestError("invalid_geometry", "Geometry object is too large")
        return {str(key): _finite_geometry(item) for key, item in value.items()}
    raise AIRequestError("invalid_geometry", "Geometry has an unsupported representation")


def _text_value(value: object) -> str:
    if isinstance(value, str):
        return _bounded_text(value, _MAX_TEXT_BYTES)
    if isinstance(value, Mapping) and isinstance(value.get("text"), str):
        return _bounded_text(value["text"], _MAX_TEXT_BYTES)
    raise AIRequestError("invalid_text", "Text input must be a string or a known OCR text object")


def _safe_metadata(metadata: Mapping[str, object] | None) -> dict[str, object]:
    if metadata is None:
        return {}
    if not isinstance(metadata, Mapping):
        raise AIRequestError("invalid_metadata", "Metadata must be a mapping")
    allowed = {"image_dimensions", "coordinate_mapping", "source_identity"}
    unknown = set(metadata) - allowed
    if unknown:
        raise AIRequestError("invalid_metadata", "Metadata contains fields outside the CV allowlist")
    return {str(key): _finite_geometry(value) if key != "source_identity" else _bounded_text(value, 512) for key, value in metadata.items()}


def _ports(contract, attribute: str) -> tuple[object, ...]:
    ports = getattr(contract, attribute, ())
    if not isinstance(ports, tuple):
        ports = tuple(ports) if isinstance(ports, (list, tuple)) else ()
    return ports


def _bounded_text(value: object, maximum: int) -> str:
    if not isinstance(value, str):
        raise AIRequestError("invalid_text", "Expected a text value")
    encoded = value.encode("utf-8")
    if len(encoded) > maximum:
        raise AIRequestError("text_too_large", "Text exceeds the programmable operation limit")
    return value


def _json_bytes(value: object, *, maximum: int) -> str:
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    if len(text.encode("utf-8")) > maximum:
        raise AIRequestError("context_too_large", "AI request context exceeds the limit")
    return text


def _bounded_timeout(value: object) -> float:
    try:
        timeout = float(value)
    except (TypeError, ValueError) as exc:
        raise AIRequestError("invalid_timeout", "Timeout must be a finite number") from exc
    if not math.isfinite(timeout) or not 0 < timeout <= 300:
        raise AIRequestError("invalid_timeout", "Timeout must be between 0 and 300 seconds")
    return timeout


def _bounded_int(value: object, lower: int, upper: int) -> int:
    try:
        return max(lower, min(upper, int(value or 0)))
    except (TypeError, ValueError):
        return lower


def _check_cancel(callback) -> None:
    if callback is not None and callback():
        raise AIRequestError("cancelled", "AI request execution was cancelled")


__all__ = ["AIRequestError", "AIRequestResult", "execute_ai_request"]
