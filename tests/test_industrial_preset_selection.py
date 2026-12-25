from __future__ import annotations

import pytest

from screen_selector.cv.industrial.domain.task_card import IndustrialTaskCard
from screen_selector.cv.industrial.planning.preset_selection import (
    IndustrialPresetSelectionError,
    recommend_industrial_preset,
)


def _task_card(
    *,
    goal: str,
    target_type: str = "PART",
    measurement_units: str = "",
) -> IndustrialTaskCard:
    return IndustrialTaskCard(
        task_id="preset_selection",
        source_ref="frame",
        goal=goal,
        target_type=target_type,
        measurement_units=measurement_units,
    )


def test_recommendation_selects_count_preset_from_russian_task_intent() -> None:
    raw_query = "Посчитать детали в выбранной области"

    selection = recommend_industrial_preset(
        _task_card(goal="Inspect the selected parts."),
        query=raw_query,
    ).to_dict()

    assert selection["state"] == "selected"
    assert selection["selected_preset_id"] == "count_parts"
    assert selection["confidence"] == "high"
    assert "детал" in selection["matched_terms"]
    assert selection["query_hash"].startswith("sha256:")
    assert raw_query not in repr(selection)


def test_recommendation_uses_measurement_contract_as_explainable_signal() -> None:
    selection = recommend_industrial_preset(
        _task_card(
            goal="Inspect one part.",
            measurement_units="mm",
        )
    ).to_dict()

    assert selection["selected_preset_id"] == "measure_single_part"
    selected = selection["candidates"][0]
    assert "measurement_context_present" in selected["reasons"]


def test_recommendation_blocks_ambiguous_part_task_and_excludes_side_effects() -> None:
    with pytest.raises(IndustrialPresetSelectionError) as caught:
        recommend_industrial_preset(
            _task_card(goal="Inspect the selected region."),
        )

    assert caught.value.code == "preset_selection_ambiguous"
    selection = caught.value.selection
    assert selection["state"] == "ambiguous"
    assert {
        item["preset_id"] for item in selection["candidates"]
    } == {"count_parts", "measure_single_part"}
    assert "vector_from_contour" not in {
        item["preset_id"] for item in selection["candidates"]
    }

