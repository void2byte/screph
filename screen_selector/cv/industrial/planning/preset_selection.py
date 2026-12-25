from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from typing import Any, Mapping

from ..domain.task_card import IndustrialTaskCard
from .presets import IndustrialPresetDefinition, list_industrial_presets


INDUSTRIAL_PRESET_SELECTION_SCHEMA = "industrial-preset-selection.v1"

_INTENT_TERMS: dict[str, tuple[str, ...]] = {
    "measure_single_part": (
        "measure",
        "measurement",
        "dimension",
        "size",
        "gap",
        "distance",
        "tolerance",
        "измер",
        "размер",
        "зазор",
        "расстояни",
        "допуск",
    ),
    "count_parts": (
        "count",
        "number of",
        "quantity",
        "how many",
        "components",
        "parts",
        "посчит",
        "сколько",
        "количеств",
        "детал",
        "компонент",
    ),
    "reference_check": (
        "defect",
        "anomaly",
        "difference",
        "compare",
        "reference",
        "scratch",
        "дефект",
        "аномал",
        "сравн",
        "эталон",
        "отлич",
        "царап",
    ),
    "registered_reference_check": (
        "registered reference",
        "ecc",
        "aligned reference",
        "registration",
        "эталон с выравниванием",
    ),
}


@dataclass(frozen=True)
class IndustrialPresetSelection:
    selected_preset_id: str
    confidence: str
    query_hash: str
    query_source: str
    matched_terms: tuple[str, ...]
    candidates: tuple[dict[str, Any], ...]
    state: str = "selected"
    schema_version: str = INDUSTRIAL_PRESET_SELECTION_SCHEMA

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


class IndustrialPresetSelectionError(ValueError):
    def __init__(
        self,
        message: str,
        *,
        code: str,
        selection: Mapping[str, Any] | None = None,
    ) -> None:
        self.code = str(code or "preset_selection_failed")
        self.selection = dict(selection or {})
        super().__init__(str(message or "Industrial preset selection failed."))


def recommend_industrial_preset(
    task_card: IndustrialTaskCard,
    *,
    query: str = "",
    query_source: str = "",
    preset_options: Mapping[str, Any] | None = None,
) -> IndustrialPresetSelection:
    if not isinstance(task_card, IndustrialTaskCard):
        raise TypeError("Preset recommendation requires IndustrialTaskCard.")
    explicit_query = str(query or "").strip()
    resolved_query_source = str(query_source or "").strip()
    if not resolved_query_source:
        resolved_query_source = "preset_query" if explicit_query else "task_card"
    combined_query = " ".join(
        item
        for item in (
            explicit_query or task_card.goal,
            " ".join(task_card.constraints),
        )
        if item
    ).casefold()
    query_hash = _stable_query_hash(combined_query)
    options = dict(preset_options or {})
    scored = [
        _score_definition(
            definition,
            task_card=task_card,
            query=combined_query,
            options=options,
        )
        for definition in list_industrial_presets()
        if not definition.has_side_effects
        and task_card.target_type in definition.target_type_ids
    ]
    scored.sort(
        key=lambda item: (-int(item["score"]), str(item["preset_id"]))
    )
    if not scored:
        raise IndustrialPresetSelectionError(
            "No safe Industrial preset supports the task target type.",
            code="preset_selection_unavailable",
            selection={
                "schema_version": INDUSTRIAL_PRESET_SELECTION_SCHEMA,
                "state": "unavailable",
                "query_hash": query_hash,
                "query_source": resolved_query_source,
                "target_type": task_card.target_type,
                "candidates": [],
            },
        )
    top_score = int(scored[0]["score"])
    tied = [item for item in scored if int(item["score"]) == top_score]
    matched_terms = tuple(str(item) for item in scored[0]["matched_terms"])
    if len(tied) > 1:
        raise IndustrialPresetSelectionError(
            "Industrial preset selection is ambiguous; choose one of the candidates.",
            code="preset_selection_ambiguous",
            selection={
                "schema_version": INDUSTRIAL_PRESET_SELECTION_SCHEMA,
                "state": "ambiguous",
                "query_hash": query_hash,
                "query_source": resolved_query_source,
                "target_type": task_card.target_type,
                "candidates": scored,
            },
        )
    confidence = "high" if matched_terms or len(scored) == 1 else "medium"
    return IndustrialPresetSelection(
        selected_preset_id=str(scored[0]["preset_id"]),
        confidence=confidence,
        query_hash=query_hash,
        query_source=resolved_query_source,
        matched_terms=matched_terms,
        candidates=tuple(scored),
    )


def _score_definition(
    definition: IndustrialPresetDefinition,
    *,
    task_card: IndustrialTaskCard,
    query: str,
    options: Mapping[str, Any],
) -> dict[str, Any]:
    terms = tuple(
        term for term in _INTENT_TERMS.get(definition.preset_id, ()) if term in query
    )
    score = 100 + len(terms) * 10
    reasons = ["target_type_compatible"]
    reasons.extend(f"intent_term:{term}" for term in terms)
    if definition.preset_id == "measure_single_part" and (
        task_card.measurement_units
        or options.get("tolerance")
        or any(
            "toler" in item.casefold() or "допуск" in item.casefold()
            for item in task_card.constraints
        )
    ):
        score += 25
        reasons.append("measurement_context_present")
    if definition.preset_id in {
        "reference_check",
        "registered_reference_check",
    } and options.get("reference_ref"):
        score += 25
        reasons.append("reference_input_present")
    return {
        "preset_id": definition.preset_id,
        "display_name": definition.display_name,
        "score": score,
        "matched_terms": list(terms),
        "reasons": reasons,
        "required_inputs": list(definition.required_inputs),
    }


def _stable_query_hash(query: str) -> str:
    encoded = json.dumps(
        {"query": str(query or "")},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"
