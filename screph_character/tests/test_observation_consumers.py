"""Read-only tour consumers on actual settings widgets and owner-defined nav."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QPointF

from screph_character.demos.render_observation import CONSUMERS, ObservationComponents


@pytest.fixture
def components(qtbot, qapp, tmp_path):
    surface = ObservationComponents(qapp, tmp_path)
    qtbot.addWidget(surface.host)
    try:
        yield surface
    finally:
        surface.close()


@pytest.mark.parametrize("page_name,name,avoid_names", CONSUMERS)
def test_actual_field_observation_has_visible_cursor_full_clearance_and_no_input(components, page_name, name, avoid_names):
    surface = components
    surface.show_page(page_name)
    before = QPointF(surface.actor.robot.pos())
    surface.drive(surface.start_observation(page_name, name, avoid_names))
    page = surface.pages[page_name]
    receipt = surface.receipt(getattr(page, name), tuple(getattr(page, key) for key in avoid_names))
    assert receipt["observation"]["phase"] == "observed"
    assert receipt["observation"]["contact"] is False
    assert receipt["whole_robot_overlaps"] == [False] * (len(avoid_names)+1)
    assert surface.actor.robot.pos() == before
    assert surface.actor.mode != "point" and surface.actor.point_target is None
    assert not surface.actor.motion.busy
    assert receipt["cursor_visible"] and receipt["highlight_rect"] is not None
    assert surface.cursor.pointer_mode == "read_only_observation"
    assert not surface.actor.approach_state.point_ready
    assert receipt["settings_values_unchanged"]
    assert receipt["settings_writes"] == 0
    assert receipt["mouse_events"] == [] and receipt["held_buttons"] == 0
    # A real observation token cannot be consumed by strict nav click guards.
    with pytest.raises(RuntimeError, match="Read-only observation"):
        surface.execution._require_point_ready(surface.actor.observation_state.command_id)


def test_actual_field_lost_during_acquisition_stops_real_consumer_and_cursor(components):
    surface = components
    page_name, name, avoids = CONSUMERS[0]
    surface.show_page(page_name)
    flow = surface.start_observation(page_name, name, avoids)
    wait = next(flow)
    assert surface.actor.observation_state.phase == "acquiring"
    assert not wait.predicate()
    surface.tray.hide()
    surface.app.processEvents()
    assert wait.predicate()
    with pytest.raises(RuntimeError, match="read-only observation unavailable"):
        next(flow)
    assert surface.actor.observation_state.phase == "target_unavailable"
    assert not surface.cursor.isVisible()
    assert surface.cursor.target_rect is None
    assert surface.values() == surface.initial_values
    assert surface.settings.set_setting.call_count == 0
    assert surface.mouse.events == []


def test_actual_strict_nav_then_read_only_field_then_strict_nav_owns_modes(components):
    surface = components
    first = surface.strict_nav("nav_tray.svg")
    assert first.point_ready and surface.cursor.pointer_mode == "strict_point"
    first_id = first.command_id
    surface.show_page("tray_app_tab")  # The demo's explicit page entry, not a contact relocation.
    surface.drive(surface.start_observation(*CONSUMERS[0]))
    assert surface.actor.observation_state.phase == "observed"
    assert surface.cursor.pointer_mode == "read_only_observation"
    assert not surface.actor.approach_state.point_ready
    second = surface.strict_nav("nav_logging.svg")
    assert second.point_ready and second.command_id != first_id
    assert surface.cursor.pointer_mode == "strict_point"
    assert surface.actor.observation_state.phase == "cancelled"
    assert surface.settings.set_setting.call_count == 0
    assert surface.values() == surface.initial_values
    assert surface.mouse.events == []
