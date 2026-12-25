from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from typing import Any, Mapping

from ..domain.task_card import UavTaskCard
from .presets import UavPresetDefinition, list_uav_presets


UAV_PRESET_SELECTION_SCHEMA = "uav-preset-selection.v1"

_INTENT_TERMS = {
    "detect_objects_in_frame": (
        "detect",
        "find",
        "object",
        "vehicle",
        "person",
        "building",
        "найт",
        "обнаруж",
        "объект",
        "машин",
        "человек",
        "здани",
    ),
    "segment_aoi_in_frame": (
        "segment",
        "region",
        "area",
        "aoi",
        "boundary",
        "сегмент",
        "област",
        "зон",
        "контур",
        "границ",
    ),
    "detect_change_region_pair": (
        "change",
        "difference",
        "compare",
        "changed",
        "измен",
        "разниц",
        "сравн",
    ),
}


@dataclass(frozen=True)
class UavPresetSelection:
    selected_preset_id: str
    confidence: str
    query_hash: str
    query_source: str
    matched_terms: tuple[str, ...]
    candidates: tuple[dict[str, Any], ...]
    state: str = "selected"
    schema_version: str = UAV_PRESET_SELECTION_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "state": self.state,
            "selected_preset_id": self.selected_preset_id,
            "confidence": self.confidence,
            "query_hash": self.query_hash,
            "query_source": self.query_source,
            "matched_terms": list(self.matched_terms),
            "candidates": [dict(item) for item in self.candidates],
        }


class UavPresetSelectionError(ValueError):
    def __init__(
        self,
        message: str,
        *,
        code: str,
        selection: Mapping[str, Any] | None = None,
    ) -> None:
        self.code = str(code or "preset_selection_failed")
        self.selection = dict(selection or {})
        super().__init__(str(message or "UAV preset selection failed."))


def recommend_uav_preset(
    task_card: UavTaskCard,
    *,
    query: str = "",
    query_source: str = "",
) -> UavPresetSelection:
    if not isinstance(task_card, UavTaskCard):
        raise TypeError("UAV preset recommendation requires UavTaskCard.")
    explicit_query = str(query or "").strip()
    resolved_source = str(query_source or "").strip() or (
        "preset_query" if explicit_query else "task_card"
    )
    combined_query = " ".join(
        item
        for item in (
            explicit_query or task_card.goal,
            " ".join(task_card.constraints),
        )
        if item
    ).casefold()
    query_hash = _query_hash(combined_query)
    scored = [
        _score(definition, query=combined_query)
        for definition in list_uav_presets()
        if not definition.has_side_effects
        and task_card.target_type in definition.target_type_ids
    ]
    scored.sort(key=lambda item: (-int(item["score"]), str(item["preset_id"])))
    if not scored:
        raise UavPresetSelectionError(
            "No safe UAV preset supports the requested target type.",
            code="preset_selection_unavailable",
            selection={
                "schema_version": UAV_PRESET_SELECTION_SCHEMA,
                "state": "unavailable",
                "target_type": task_card.target_type,
                "query_hash": query_hash,
                "query_source": resolved_source,
                "candidates": [],
            },
        )
    top_score = int(scored[0]["score"])
    tied = [item for item in scored if int(item["score"]) == top_score]
    if len(tied) > 1:
        raise UavPresetSelectionError(
            "UAV preset selection is ambiguous; choose a candidate explicitly.",
            code="preset_selection_ambiguous",
            selection={
                "schema_version": UAV_PRESET_SELECTION_SCHEMA,
                "state": "ambiguous",
                "target_type": task_card.target_type,
                "query_hash": query_hash,
                "query_source": resolved_source,
                "candidates": scored,
            },
        )
    matched_terms = tuple(str(item) for item in scored[0]["matched_terms"])
    return UavPresetSelection(
        selected_preset_id=str(scored[0]["preset_id"]),
        confidence="high" if matched_terms or len(scored) == 1 else "medium",
        query_hash=query_hash,
        query_source=resolved_source,
        matched_terms=matched_terms,
        candidates=tuple(scored),
    )


def _score(definition: UavPresetDefinition, *, query: str) -> dict[str, Any]:
    matched_terms = tuple(
        term for term in _INTENT_TERMS.get(definition.preset_id, ()) if term in query
    )
    return {
        "preset_id": definition.preset_id,
        "display_name": definition.display_name,
        "score": 100 + len(matched_terms) * 10,
        "matched_terms": list(matched_terms),
        "reasons": [
            "target_type_compatible",
            *(f"intent_term:{term}" for term in matched_terms),
        ],
        "required_inputs": list(definition.required_inputs),
    }


def _query_hash(query: str) -> str:
    encoded = json.dumps(
        {"query": str(query or "")},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"
