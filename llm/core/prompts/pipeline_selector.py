"""Prompt and parser for VLM-generated linear CV pipeline drafts."""

from __future__ import annotations

import json
import math
import re
from typing import Any, Mapping, Optional


PIPELINE_DRAFT_JSON_ROLE = "cv_linear_pipeline_draft"
PIPELINE_DRAFT_SCHEMA_VERSION = 1
PIPELINE_DRAFT_MAX_STEPS = 8


PIPELINE_SELECTOR_SYSTEM_PROMPT = """You are a computer-vision processing-chain planner.

You receive an image, image-analysis metrics, the current Screph processing chain,
and an allowlisted catalog of processing operation step types. Return a draft processing chain
as JSON only. Use only step_type values from the catalog. Do not invent operations
or parameters. Prefer short conservative chains. Use preprocessing only when it
clearly helps the downstream operation. Terminal steps such as OCR must be last.

Keep existing CV and machine-learning operations as visible, editable steps;
do not shorten a chain by hiding those operations inside Python. A narrow code
step is appropriate only for an explained gap in the available operations,
subject to the user's restrictions. Creating or adding composite Python that
implements multiple CV/ML stages or wraps existing methods requires an explicit
user request for that code composition. A generic automation request, full
access or approval to execute code is not that request. This also applies to
saved code operations and to splitting a hidden algorithm across Python steps.
If the requested draft cannot be expressed under these constraints, report the
limitation in warnings rather than inventing authorization or code.

This is a draft: the application will validate, preview, and ask the user before
applying it."""


class PipelineSelectorParseError(ValueError):
    """Raised when a VLM pipeline-draft response cannot be trusted."""


def get_pipeline_selector_system_prompt() -> str:
    return PIPELINE_SELECTOR_SYSTEM_PROMPT


def build_pipeline_selector_prompt(
    analysis_dict: Mapping[str, Any],
    catalog: Mapping[str, Any],
    current_spec: Optional[Mapping[str, Any]] = None,
    user_goal: Optional[str] = None,
    runtime_summary: Optional[Mapping[str, Any]] = None,
) -> str:
    parts = [
        "=== User Goal ===",
        str(user_goal or "").strip() or "(none; infer a conservative draft from the image and context)",
        "",
        "=== Image Analysis ===",
        json.dumps(dict(analysis_dict or {}), ensure_ascii=False, indent=2, default=str),
        "",
        "=== Current Processing Chain ===",
        json.dumps(dict(current_spec or {}), ensure_ascii=False, indent=2, default=str),
        "",
        "=== Runtime Summary ===",
        json.dumps(dict(runtime_summary or {}), ensure_ascii=False, indent=2, default=str),
        "",
        "=== Allowed Step Catalog ===",
        json.dumps(dict(catalog or {}), ensure_ascii=False, indent=2, default=str),
        "",
        "Return JSON matching json_role='cv_linear_pipeline_draft' and schema_version=1.",
        "Use edit_mode='replace' for this MVP.",
        "Each step must include type, enabled, params, and explanation.",
        "Use at least 1 and at most 8 steps; prefer 3-6 steps.",
    ]
    return "\n".join(parts)


def pipeline_draft_json_schema(catalog: Mapping[str, Any] | None = None) -> dict[str, Any]:
    step_types = sorted(str(key) for key in (catalog or {}).keys() if str(key).strip())
    step_type_schema: dict[str, Any] = {"type": "string"}
    if step_types:
        step_type_schema["enum"] = step_types
    return {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "json_role",
            "schema_version",
            "edit_mode",
            "confidence",
            "goal_summary",
            "explanation",
            "steps",
            "warnings",
            "alternatives",
        ],
        "properties": {
            "json_role": {"const": PIPELINE_DRAFT_JSON_ROLE},
            "schema_version": {"const": PIPELINE_DRAFT_SCHEMA_VERSION},
            "edit_mode": {"enum": ["replace"]},
            "confidence": {"type": "number", "minimum": 0.0, "maximum": 1.0},
            "goal_summary": {"type": "string", "maxLength": 400},
            "explanation": {"type": "string", "maxLength": 1200},
            "steps": {
                "type": "array",
                "minItems": 1,
                "maxItems": PIPELINE_DRAFT_MAX_STEPS,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["type", "enabled", "params", "explanation"],
                    "properties": {
                        "type": step_type_schema,
                        "enabled": {"type": "boolean"},
                        "params": {"type": "object", "additionalProperties": True},
                        "explanation": {"type": "string", "maxLength": 800},
                    },
                },
            },
            "warnings": {
                "type": "array",
                "items": {"type": "string", "maxLength": 800},
                "maxItems": 12,
            },
            "alternatives": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["title", "confidence", "summary"],
                    "properties": {
                        "title": {"type": "string", "maxLength": 160},
                        "confidence": {"type": "number", "minimum": 0.0, "maximum": 1.0},
                        "summary": {"type": "string", "maxLength": 600},
                    },
                },
                "maxItems": 4,
            },
        },
    }


def pipeline_draft_response_format(catalog: Mapping[str, Any] | None = None) -> dict[str, Any]:
    return {
        "type": "json_schema",
        "json_schema": {
            "name": "cv_linear_pipeline_draft",
            "strict": False,
            "schema": pipeline_draft_json_schema(catalog),
        },
    }


def build_pipeline_selector_response_format(catalog: Mapping[str, Any] | None = None) -> dict[str, Any]:
    return pipeline_draft_response_format(catalog)


def parse_pipeline_selector_response(
    response_text: str,
    *,
    allow_markdown_fallback: bool = True,
) -> dict[str, Any]:
    text = str(response_text or "").strip()
    if not text:
        raise PipelineSelectorParseError("Empty pipeline draft response")
    raw = _extract_json_text(text, allow_markdown_fallback=allow_markdown_fallback)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise PipelineSelectorParseError(f"Invalid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise PipelineSelectorParseError("Pipeline draft response root must be an object")
    return _normalize_pipeline_response(data)


def _extract_json_text(text: str, *, allow_markdown_fallback: bool) -> str:
    stripped = text.strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        return stripped
    if allow_markdown_fallback:
        if stripped.startswith("```json"):
            stripped = stripped[7:]
        elif stripped.startswith("```"):
            stripped = stripped[3:]
        if stripped.endswith("```"):
            stripped = stripped[:-3]
        stripped = stripped.strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            return stripped
        matches = re.findall(r"\{[\s\S]*\}", stripped)
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise PipelineSelectorParseError("Multiple JSON objects in pipeline draft response")
    raise PipelineSelectorParseError("No JSON object in pipeline draft response")


def _normalize_pipeline_response(data: Mapping[str, Any]) -> dict[str, Any]:
    allowed_top = {
        "json_role",
        "schema_version",
        "edit_mode",
        "confidence",
        "goal_summary",
        "explanation",
        "reasoning",
        "steps",
        "warnings",
        "alternatives",
    }
    extra_top = sorted(str(key) for key in data.keys() if str(key) not in allowed_top)
    if extra_top:
        raise PipelineSelectorParseError(f"Unexpected top-level fields: {extra_top}")
    if data.get("json_role") != PIPELINE_DRAFT_JSON_ROLE:
        raise PipelineSelectorParseError("Invalid json_role for pipeline draft")
    if int(data.get("schema_version", 0) or 0) != PIPELINE_DRAFT_SCHEMA_VERSION:
        raise PipelineSelectorParseError("Unsupported pipeline draft schema_version")
    if str(data.get("edit_mode") or "").strip() != "replace":
        raise PipelineSelectorParseError("Unsupported pipeline draft edit_mode")
    steps_raw = data.get("steps")
    if not isinstance(steps_raw, list):
        raise PipelineSelectorParseError("Pipeline draft steps must be an array")
    if not steps_raw:
        raise PipelineSelectorParseError("Pipeline draft has no steps")
    if len(steps_raw) > PIPELINE_DRAFT_MAX_STEPS:
        raise PipelineSelectorParseError("Pipeline draft has too many steps")

    steps: list[dict[str, Any]] = []
    for index, item in enumerate(steps_raw, start=1):
        if not isinstance(item, dict):
            raise PipelineSelectorParseError(f"Pipeline draft step {index} must be an object")
        allowed_step = {"id", "type", "enabled", "params", "explanation", "reason"}
        extra_step = sorted(str(key) for key in item.keys() if str(key) not in allowed_step)
        if extra_step:
            raise PipelineSelectorParseError(
                f"Unexpected fields in step {index}: {extra_step}"
            )
        step_type = str(item.get("type") or "").strip()
        if not step_type:
            raise PipelineSelectorParseError(f"Pipeline draft step {index} has no type")
        params = item.get("params", {})
        if params is None:
            params = {}
        if not isinstance(params, dict):
            raise PipelineSelectorParseError(f"Pipeline draft step {index} params must be an object")
        steps.append(
            {
                "type": step_type,
                "enabled": bool(item.get("enabled", True)),
                "params": dict(params),
                "explanation": _bounded_text(
                    item.get("explanation", item.get("reason", "")),
                    limit=800,
                ),
            }
        )

    return {
        "json_role": PIPELINE_DRAFT_JSON_ROLE,
        "schema_version": PIPELINE_DRAFT_SCHEMA_VERSION,
        "edit_mode": "replace",
        "confidence": _bounded_confidence(data.get("confidence", 0.0)),
        "goal_summary": _bounded_text(data.get("goal_summary", ""), limit=400),
        "explanation": _bounded_text(
            data.get("explanation", data.get("reasoning", "")),
            limit=1200,
        ),
        "steps": steps,
        "warnings": _string_list(data.get("warnings", []), limit=800, max_items=12),
        "alternatives": _alternatives(data.get("alternatives", [])),
    }


def _bounded_confidence(value: Any) -> float:
    try:
        confidence = float(value)
    except Exception as exc:
        raise PipelineSelectorParseError("Pipeline draft confidence must be numeric") from exc
    if not math.isfinite(confidence):
        raise PipelineSelectorParseError("Pipeline draft confidence must be finite")
    return max(0.0, min(1.0, confidence))


def _bounded_text(value: Any, *, limit: int) -> str:
    text = str(value or "").strip()
    if len(text) > int(limit):
        raise PipelineSelectorParseError("Pipeline draft text field is too long")
    return text


def _string_list(value: Any, *, limit: int, max_items: int) -> list[str]:
    if value in (None, ""):
        return []
    if not isinstance(value, list):
        raise PipelineSelectorParseError("Pipeline draft string list field must be an array")
    if len(value) > int(max_items):
        raise PipelineSelectorParseError("Pipeline draft string list has too many items")
    return [_bounded_text(item, limit=limit) for item in value]


def _alternatives(value: Any) -> list[dict[str, Any]]:
    if value in (None, ""):
        return []
    if not isinstance(value, list):
        raise PipelineSelectorParseError("Pipeline draft alternatives must be an array")
    if len(value) > 4:
        raise PipelineSelectorParseError("Pipeline draft has too many alternatives")
    out: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            raise PipelineSelectorParseError("Pipeline draft alternative must be an object")
        extra = sorted(str(key) for key in item.keys() if str(key) not in {"title", "confidence", "summary"})
        if extra:
            raise PipelineSelectorParseError(f"Unexpected alternative fields: {extra}")
        out.append(
            {
                "title": _bounded_text(item.get("title", ""), limit=160),
                "confidence": _bounded_confidence(item.get("confidence", 0.0)),
                "summary": _bounded_text(item.get("summary", ""), limit=600),
            }
        )
    return out


__all__ = [
    "PIPELINE_DRAFT_JSON_ROLE",
    "PIPELINE_DRAFT_MAX_STEPS",
    "PIPELINE_DRAFT_SCHEMA_VERSION",
    "PipelineSelectorParseError",
    "build_pipeline_selector_prompt",
    "build_pipeline_selector_response_format",
    "get_pipeline_selector_system_prompt",
    "parse_pipeline_selector_response",
    "pipeline_draft_json_schema",
    "pipeline_draft_response_format",
]
