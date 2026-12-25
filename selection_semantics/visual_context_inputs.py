"""Reference-only visual context inputs for semantic selection commands."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from .diagnostics import diagnostic


@dataclass(frozen=True)
class SemanticVisualContextRef:
    visual_ref: str = ""
    summary: dict[str, Any] = field(default_factory=dict)
    diagnostics: tuple[dict[str, Any], ...] = field(default_factory=tuple)

    @property
    def supplemental_text(self) -> str:
        for key in ("text", "description", "summary", "supplemental_text"):
            value = self.summary.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        return ""


def normalize_semantic_visual_context_input(value: object) -> SemanticVisualContextRef:
    """Normalize visual-context input to a ref/summary contract without moving pixels."""

    converter = getattr(value, "to_semantic_visual_context", None)
    if callable(converter):
        converted = converter()
        if converted is value:
            return SemanticVisualContextRef(
                diagnostics=(
                    diagnostic(
                        "selection_semantics.visual_context_invalid",
                        "to_semantic_visual_context() returned the same object.",
                        severity="error",
                    ),
                )
            )
        normalized = normalize_semantic_visual_context_input(converted)
        return SemanticVisualContextRef(
            visual_ref=normalized.visual_ref,
            summary=dict(normalized.summary),
            diagnostics=(
                *_diagnostics_from_payload(converted),
                *normalized.diagnostics,
            ),
        )

    diagnostics: list[dict[str, Any]] = []
    if _looks_like_embedded_bitmap(value):
        diagnostics.append(
            diagnostic(
                "selection_semantics.image_input_deprecated",
                (
                    "Direct bitmap image payloads are not accepted by semantic "
                    "commands. Pass visual_context_ref/selection_snapshot_id/"
                    "source_image_id/artifact_ref and optional text summary instead."
                ),
                severity="error",
            )
        )
        return SemanticVisualContextRef(diagnostics=tuple(diagnostics))

    visual_ref = _visual_ref_from_payload(value)
    summary = _summary_from_payload(value)
    if not visual_ref and not summary:
        diagnostics.append(
            diagnostic(
                "selection_semantics.visual_context_ref_required",
                (
                    "Visual semantic analysis requires visual_context_ref, "
                    "selection_snapshot_id, source_image_id, artifact_ref, "
                    "or a summary."
                ),
                severity="error",
            )
        )
    return SemanticVisualContextRef(
        visual_ref=visual_ref,
        summary=summary,
        diagnostics=tuple(diagnostics),
    )


def _visual_ref_from_payload(value: object) -> str:
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, Mapping):
        for key in (
            "visual_context_ref",
            "visual_ref",
            "selection_snapshot_id",
            "source_image_id",
            "artifact_ref",
        ):
            text = str(value.get(key) or "").strip()
            if text:
                return text
        return ""
    for key in (
        "visual_context_ref",
        "visual_ref",
        "selection_snapshot_id",
        "source_image_id",
        "artifact_ref",
    ):
        text = str(_non_callable_attr(value, key) or "").strip()
        if text:
            return text
    return ""


def _summary_from_payload(value: object) -> dict[str, Any]:
    if isinstance(value, Mapping):
        raw_summary = value.get("visual_summary") or value.get("summary") or {}
        summary = dict(raw_summary) if isinstance(raw_summary, Mapping) else {}
        for key in ("text", "description", "supplemental_text"):
            if key in value and str(value.get(key) or "").strip():
                summary[key] = str(value.get(key) or "").strip()
        return summary
    summary: dict[str, Any] = {}
    raw_summary = (
        _non_callable_attr(value, "visual_summary")
        or _non_callable_attr(value, "summary")
        or {}
    )
    if isinstance(raw_summary, Mapping):
        summary.update(dict(raw_summary))
    for key in ("text", "description", "supplemental_text"):
        text = str(_non_callable_attr(value, key) or "").strip()
        if text:
            summary[key] = text
    return summary


def _looks_like_embedded_bitmap(value: object) -> bool:
    if isinstance(value, (bytes, bytearray, memoryview)):
        return True
    type_name = type(value).__name__
    if type_name in {"QImage", "QPixmap"}:
        return True
    if isinstance(value, Mapping):
        return any(key in value for key in ("image", "qimage", "pixmap", "bytes"))
    return any(
        _non_callable_attr(value, key) is not None
        for key in ("image", "qimage", "pixmap", "bytes")
    )


def _diagnostics_from_payload(value: object) -> tuple[dict[str, Any], ...]:
    if not isinstance(value, Mapping):
        return ()
    diagnostics = value.get("diagnostics")
    if not isinstance(diagnostics, (list, tuple)):
        return ()
    return tuple(dict(item) for item in diagnostics if isinstance(item, Mapping))


def _non_callable_attr(obj: object, name: str) -> object | None:
    value = getattr(obj, name, None)
    if callable(value):
        return None
    return value
