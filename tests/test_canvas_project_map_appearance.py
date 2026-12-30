"""The map's gear: stored look, its effect on links and layout, and the shared minimap switch."""

from math import hypot

from PySide6.QtCore import Qt

from screen_selector.selector.application.canvas.project_map.model import Link, Ref
from screen_selector.selector.ui.canvas.project_map.appearance import MapAppearance
from screen_selector.selector.ui.canvas.project_map.layout import Item, Request, layout
from tests.test_canvas_project_map_interactions import _render_at, map_layer  # noqa: F401  (fixture)


def test_stored_look_is_validated_value_by_value():
    stored = {"link_shape": "straight", "curvature": 9, "spread": "wide", "titles": "never",
              "halos": 0, "strategy": "radial", "unknown": 1, "thumb_scale": 1.2}
    look = MapAppearance.from_payload(stored)
    assert look.link_shape == "straight" and look.strategy == "radial" and look.thumb_scale == 1.2
    assert look.curvature == 2.0                       # clamped to its slider
    assert look.spread == 1.0 and look.titles == "auto" and look.halos is True  # bad values fall back
    assert MapAppearance.from_payload(look.to_payload()) == look
    assert MapAppearance.from_payload(None) == MapAppearance()


def test_the_whole_map_is_the_default_and_the_part_stays_a_choice():
    assert MapAppearance.from_payload({"strategy": "radial"}).extent == "whole"   # stored before the choice existed
    assert MapAppearance.from_payload({"extent": "nonsense"}).extent == "whole"
    assert MapAppearance.from_payload({"extent": "part"}).extent == "part"


def test_spread_widens_a_cloud():
    hub = Item("hub", "clip")
    leaves = [Item(("frame", n), "frame", size=(1.0, 0.56)) for n in range(12)]
    edges = tuple((0, n + 1) for n in range(12))

    def reach(spread):
        placed = layout(Request((hub, *leaves), edges, 0, {}, "clouds", spread=spread))
        cx, cy = placed["hub"]
        return max(hypot(x - cx, y - cy) for key, (x, y) in placed.items() if key != "hub")

    assert reach(1.6) > reach(1.0) * 1.3 > reach(0.7) * 1.3


def test_gear_shows_a_reach_that_is_none_of_its_buttons(qtbot):
    """A preset (3 steps) or zooming out (32 objects) picks values outside the rows."""
    from screen_selector.selector.ui.canvas.project_map.settings_panel import MapSettingsPanel

    panel = MapSettingsPanel()
    qtbot.addWidget(panel)
    panel.retranslate()
    panel.sync(MapAppearance(), 2, 80)
    assert [button.isChecked() for button in panel.hops.buttons] == [False, True, False, False, False]
    assert panel.hops.other.isHidden() and panel.limit.other.isHidden()

    panel.sync(MapAppearance(), 3, 32)

    assert not any(button.isChecked() for button in (*panel.hops.buttons, *panel.limit.buttons))
    assert "3" in panel.hops.other.text() and not panel.hops.other.isHidden()
    assert "32" in panel.limit.other.text() and not panel.limit.other.isHidden()

    panel.sync(MapAppearance(), 4, 160)

    assert [button.isChecked() for button in panel.hops.buttons] == [False, False, True, False, False]
    assert panel.hops.other.isHidden() and panel.limit.other.isHidden()


def test_gear_changes_links_live_and_remembers_the_look(map_layer, qtbot):  # noqa: F811
    from screen_selector.local_state_service import SelectorLocalStateService

    current, display = map_layer
    other = Ref("frame", "next", "material")
    layer = display([current, other], (Link("next_frame", current, other),))
    _render_at(layer, current, 100)
    assert layer.drawing.groups[0][0].elementAt(1).isCurveTo()
    controls = layer.workspace.controls_widget.layout()
    assert controls.indexOf(layer.settings_button) == controls.indexOf(layer.button) + 1
    layer.settings_button.click()
    panel = layer.settings
    assert panel.isVisible() and panel.curvature.isEnabled()
    qtbot.mouseClick(panel.shape.buttons[1], Qt.MouseButton.LeftButton)   # Straight
    assert layer.appearance.link_shape == "straight" and not panel.curvature.isEnabled()
    _render_at(layer, current, 100)
    path = layer.drawing.groups[0][0]
    assert path.elementCount() == 2 and not path.elementAt(1).isCurveTo()
    panel.strategy.buttons[2].click()                                    # Rings
    assert layer.strategy == "radial" and layer.appearance.strategy == "radial"
    qtbot.waitUntil(lambda: not layer._save_timer.isActive(), timeout=3000)
    stored = MapAppearance.from_payload(SelectorLocalStateService().load_project_map_appearance())
    assert stored.link_shape == "straight" and stored.strategy == "radial"
    panel.reset.click()
    assert layer.appearance == MapAppearance() and panel.curvature.isEnabled()
    panel.hide()


def test_one_minimap_switch_for_image_and_map(map_layer, qtbot):  # noqa: F811
    current, display = map_layer
    other = Ref("frame", "next", "material")
    layer = display([current, other], (Link("next_frame", current, other),))
    window = layer.window()
    layer._place_hud()
    assert layer.minimap.isVisible()
    window.canvas_workspace.navigator_button.click()        # the image minimap button
    assert not window.navigator_controller.is_enabled()
    assert not layer.minimap_enabled and not layer.minimap.isVisible()
    window.canvas_workspace.navigator_button.click()
    assert layer.minimap_enabled and layer.minimap.isVisible()


def test_map_menus_lead_to_the_gear_instead_of_repeating_it(map_layer):  # noqa: F811
    current, display = map_layer
    layer = display([current], ())
    layer._options()
    texts = [action.text() for action in layer.button.menu().actions()]
    assert "Вид карты…" in texts and "Расположение" not in texts and "Глубина" not in texts
