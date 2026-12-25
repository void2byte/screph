"""Strict JSON snapshots, bounded value projection and shared CV action failures."""

from __future__ import annotations

import logging
from ai_agent.contracts import ActionResult
from ai_agent.contracts import ActionSpec
from typing import Any
from typing import Mapping
import json

logger = logging.getLogger(__name__)


def canonical_json(payload: object) -> str:
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _failed(
    spec: ActionSpec,
    code: str,
    message: str,
    details: Mapping[str, Any] | None = None,
) -> ActionResult:
    return ActionResult.failed(
        kind=spec.kind,
        competence=spec.competence,
        code=code,
        message=message,
        details=details,
    )


def _combo_snapshot(
    combo: object,
    warnings: list[str],
    label: str,
) -> tuple[Any, str]:
    if combo is None:
        return "", ""
    data = _call_noarg(combo, "currentData", warnings, f"{label}.currentData")
    text = _call_noarg(combo, "currentText", warnings, f"{label}.currentText")
    return data, _safe_text(text)


def _call_noarg(
    subject: object,
    method_name: str,
    warnings: list[str],
    label: str,
) -> Any:
    if subject is None:
        return None
    method = getattr(subject, method_name, None)
    if not callable(method):
        return None
    try:
        return method()
    except Exception:
        logger.exception("agent.cv.snapshot_failed section=%s", label)
        warnings.append(f"{label}: failed")
        return None


def _compact_mapping(value: object, *, max_items: int = 24) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        return {}
    out: dict[str, Any] = {}
    for index, (key, item) in enumerate(value.items()):
        if index >= max_items:
            out["_truncated"] = len(value) - max_items
            break
        out[str(key)] = _compact_value(item)
    return out


def _compact_value(value: object) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Mapping):
        return _compact_mapping(value, max_items=12)
    if isinstance(value, (list, tuple, set)):
        items = list(value)
        return [_compact_value(item) for item in items[:12]]
    return _safe_text(value)


def _shape_for(value: object) -> list[int]:
    raw_shape = getattr(value, "shape", None)
    if not isinstance(raw_shape, tuple):
        return []
    shape: list[int] = []
    for item in raw_shape[:4]:
        try:
            shape.append(int(item))
        except Exception:
            return []
    return shape


def _rect_payload(rect: object, warnings: list[str]) -> dict[str, int]:
    if rect is None:
        return {}
    payload: dict[str, int] = {}
    for key, method_name in (
        ("x", "x"),
        ("y", "y"),
        ("width", "width"),
        ("height", "height"),
    ):
        method = getattr(rect, method_name, None)
        if callable(method):
            try:
                payload[key] = int(method())
            except Exception:
                logger.exception("agent.cv.rect_snapshot_failed field=%s", key)
                warnings.append(f"roi_rect.{key}: failed")
    return payload


def _safe_len(value: object, warnings: list[str], label: str) -> int:
    if value is None:
        return 0
    try:
        return len(value)  # type: ignore[arg-type]
    except Exception:
        logger.exception("agent.cv.len_snapshot_failed field=%s", label)
        warnings.append(f"{label}: failed")
        return 0


def _safe_text(value: object) -> str:
    return str(value or "").strip()


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}
