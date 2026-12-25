import logging

from screen_selector.selector.application.tool_preferences import (
    MAX_PINNED,
    MAX_RECENT,
    ToolPreferences,
    ToolPreset,
)


def test_tool_preset_uses_creation_spec_and_manual_relation_types():
    assert ToolPreset("create_polygon") == ToolPreset("create_polygon")
    assert ToolPreset("relation", "hierarchy")
    assert ToolPreset("universal", "association")

    for value in (
        {"mode": "unknown"},
        {"mode": "relation", "relation_type": "dataset_model"},
        {"mode": "select", "relation_type": "hierarchy"},
    ):
        assert ToolPreset.from_payload(value) is None


def test_preferences_record_mru_frequency_pins_and_last_shapes():
    state = ToolPreferences()
    select = ToolPreset("select")
    polygon = ToolPreset("create_polygon")
    relation = ToolPreset("relation", "hierarchy")

    state.record_activation(select)
    state.record_activation(polygon)
    state.record_activation(polygon)
    state.record_activation(relation)

    assert state.recent == [relation, polygon, select]
    assert state.frequent()[:2] == [polygon, relation]
    assert state.toggle_pin(polygon) is True
    assert state.toggle_pin(polygon) is False
    assert state.toggle_pin(polygon) is True
    assert state.move_pin(polygon, 1) is False

    state.last_shapes["element"] = "polygon"
    restored = ToolPreferences.from_payload(state.to_payload())
    assert restored.recent == state.recent
    assert restored.pinned == state.pinned
    assert restored.last_shapes == {"element": "polygon"}


def test_preferences_are_bounded_and_decay_large_counts():
    presets = [ToolPreset("select"), ToolPreset("move")]
    state = ToolPreferences(counts={presets[0]: 1023, presets[1]: 1})
    state.record_activation(presets[0])

    assert state.to_payload()["counts"]["select"] == 512
    pins = [
        ToolPreset(mode)
        for mode in (
            "select",
            "move",
            "resize",
            "create",
            "create_polygon",
            "create_ellipse",
        )
    ]
    for preset in pins:
        assert state.toggle_pin(preset)
    assert not state.toggle_pin(ToolPreset("create_feature_polygon"))
    assert state.pinned == pins
    assert len(state.pinned) == MAX_PINNED
    assert state.move_pin(pins[-1], -1)
    assert state.pinned[-2:] == [pins[-1], pins[-2]]


def test_preferences_drop_corrupt_unknown_and_oversized_entries(caplog):
    with caplog.at_level(logging.WARNING):
        state = ToolPreferences.from_payload(
            {
                "recent": [{"mode": "select"}, {"mode": "missing"}] * 100,
                "pinned": "broken",
                "counts": {"missing": 4, "select": 2},
                "last_shapes": {"element": "not-a-shape", "missing": "rect"},
            }
        )

    assert len(state.recent) == 1
    assert state.pinned == []
    assert state.frequent() == [ToolPreset("select")]
    assert state.last_shapes == {}
    assert "selector tool preferences" in caplog.text
