"""The Canvas action catalogue of canvas.project-actions follows the code's registries."""

from dataclasses import fields

from application_test_lab.canvas_actions.catalog import ACTIONS, BY_ID, SURFACES
from application_test_lab.canvas_actions.drivers import DRIVERS

SHAPE_IDS = {"rect": "rect", "ellipse": "ellipse", "polygon": "polygon", "path": "lasso",
             "magnetic_path": "magnetic"}


def test_entries_are_unique_and_described():
    assert len(BY_ID) == len(ACTIONS)
    for action in ACTIONS:
        assert action.surface in SURFACES, action.id
        assert action.effect in {"document", "view", "external"}, action.id
        assert action.title and action.source, action.id
        # An action is either run live or says why it cannot be.
        assert (action.effect == "external") == bool(action.external), action.id


def test_every_driver_belongs_to_a_catalogued_live_action():
    for identity in DRIVERS:
        assert identity in BY_ID, identity
        assert not BY_ID[identity].external, identity


def test_canvas_shortcuts_are_catalogued():
    from screen_selector.selector.ui.tools.shortcut_definitions import definitions

    expected = set()
    for item in definitions():
        key = item.action_id
        if key.startswith("canvas.intent."):
            expected.add("tools.intent." + key.removeprefix("canvas.intent."))
        elif key.startswith("canvas.shape."):
            expected.add("tools.shape." + SHAPE_IDS[key.removeprefix("canvas.shape.")])
        elif key == "canvas.palette.open":
            expected.add("tools.palette.open")
        elif key == "canvas.tool.previous":
            expected.add("tools.palette.previous")
        elif key.startswith("canvas.tool."):
            expected.add("tools.mode." + key.removeprefix("canvas.tool."))
    assert expected and expected <= set(BY_ID), sorted(expected - set(BY_ID))


def test_tools_and_creation_intents_are_catalogued():
    from screen_selector.selector.application.creation_tools import CREATION_INTENT_CATALOG
    from screen_selector.selector.ui.tools.panel_components.catalog import EDIT_TOOL_MODES

    for mode in EDIT_TOOL_MODES:
        assert "tools.mode." + mode in BY_ID, mode
    for item in CREATION_INTENT_CATALOG:
        assert "tools.intent." + item.intent.value in BY_ID, item.intent.value


def test_every_project_map_appearance_setting_is_catalogued():
    from screen_selector.selector.ui.canvas.project_map.appearance import MapAppearance

    for field in fields(MapAppearance):
        assert "project_map.settings." + field.name in BY_ID, field.name
    for extra in ("hops", "limit", "arrange", "reset"):
        assert "project_map.settings." + extra in BY_ID, extra
