"""Visual context summaries passed to selection semantics without pixels."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping


@dataclass(frozen=True)
class SelectionVisionContext:
    visual_context_ref: str = ""
    source_image_id: str = ""
    artifact_ref: str = ""
    selection_snapshot_id: str = ""
    image_hash: str = ""
    ocr_text: str = ""
    detected_labels: tuple[str, ...] = ()
    bbox_descriptions: tuple[dict[str, Any], ...] = ()
    summary: dict[str, Any] = field(default_factory=dict)
    diagnostics: tuple[dict[str, Any], ...] = ()

    @property
    def primary_ref(self) -> str:
        for value in (
            self.visual_context_ref,
            self.artifact_ref,
            self.selection_snapshot_id,
            self.source_image_id,
        ):
            text = str(value or "").strip()
            if text:
                return text
        return ""

    def summary_payload(self) -> dict[str, Any]:
        payload = dict(self.summary or {})
        if self.ocr_text:
            payload.setdefault("text", self.ocr_text)
            payload["ocr_text"] = self.ocr_text
        if self.detected_labels:
            payload["detected_labels"] = list(self.detected_labels)
        if self.bbox_descriptions:
            payload["bbox_descriptions"] = [
                dict(item) for item in self.bbox_descriptions
            ]
        if self.image_hash:
            payload["image_hash"] = self.image_hash
        payload["visual_context_source"] = "selection_vision_context"
        return payload

    def to_semantic_visual_context(self) -> dict[str, Any]:
        return {
            "visual_context_ref": self.primary_ref,
            "source_image_id": self.source_image_id,
            "artifact_ref": self.artifact_ref,
            "selection_snapshot_id": self.selection_snapshot_id,
            "visual_summary": self.summary_payload(),
            "diagnostics": [dict(item) for item in self.diagnostics],
        }


def build_selection_vision_context(value: object) -> SelectionVisionContext:
    if isinstance(value, SelectionVisionContext):
        return value
    if _looks_like_embedded_bitmap(value):
        return SelectionVisionContext(
            diagnostics=(
                _diagnostic(
                    "selection_vision_context.embedded_bitmap_rejected",
                    (
                        "Selection vision context accepts refs and summaries, "
                        "not embedded bitmap payloads."
                    ),
                ),
            )
        )
    payload = _payload_from_object(value)
    return SelectionVisionContext(
        visual_context_ref=_first_text(payload, "visual_context_ref", "visual_ref"),
        source_image_id=_first_text(payload, "source_image_id"),
        artifact_ref=_first_text(payload, "artifact_ref"),
        selection_snapshot_id=_first_text(payload, "selection_snapshot_id"),
        image_hash=_first_text(payload, "image_hash", "hash"),
        ocr_text=_first_text(payload, "ocr_text", "text", "supplemental_text"),
        detected_labels=tuple(
            str(item or "").strip()
            for item in _list_value(payload.get("detected_labels") or payload.get("labels"))
            if str(item or "").strip()
        ),
        bbox_descriptions=tuple(
            dict(item)
            for item in _list_value(
                payload.get("bbox_descriptions") or payload.get("boxes")
            )
            if isinstance(item, Mapping)
        ),
        summary=_summary_payload(payload),
    )


def _payload_from_object(value: object) -> dict[str, Any]:
    if isinstance(value, Path):
        return {"artifact_ref": str(value)}
    if isinstance(value, str):
        return {"visual_context_ref": value}
    if isinstance(value, Mapping):
        return dict(value)
    result: dict[str, Any] = {}
    for key in (
        "visual_context_ref",
        "visual_ref",
        "source_image_id",
        "artifact_ref",
        "selection_snapshot_id",
        "image_hash",
        "hash",
        "ocr_text",
        "text",
        "supplemental_text",
        "detected_labels",
        "labels",
        "bbox_descriptions",
        "boxes",
        "visual_summary",
        "summary",
    ):
        value_item = _non_callable_attr(value, key)
        if value_item is not None:
            result[key] = value_item
    return result


def _summary_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    raw_summary = payload.get("visual_summary") or payload.get("summary") or {}
    summary = dict(raw_summary) if isinstance(raw_summary, Mapping) else {}
    for key in ("text", "description", "supplemental_text"):
        text = str(payload.get(key) or "").strip()
        if text:
            summary[key] = text
    return summary


def _first_text(payload: Mapping[str, Any], *keys: str) -> str:
    for key in keys:
        text = str(payload.get(key) or "").strip()
        if text:
            return text
    return ""


def _list_value(value: object) -> list[object]:
    if isinstance(value, (list, tuple)):
        return list(value)
    return []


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


def _non_callable_attr(obj: object, name: str) -> object | None:
    value = getattr(obj, name, None)
    if callable(value):
        return None
    return value


def _diagnostic(code: str, message: str) -> dict[str, Any]:
    return {
        "code": code,
        "severity": "error",
        "message": message,
    }
