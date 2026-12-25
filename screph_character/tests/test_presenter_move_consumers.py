"""Actual remaining settings consumers after the execution-owned presenter move."""
import pytest

from screph_character.demos.render_observation import ObservationComponents
from screph_character.demos.render_presenter_move import run_consumers


@pytest.fixture
def components(qtbot, qapp, tmp_path):
    surface = ObservationComponents(qapp, tmp_path)
    qtbot.addWidget(surface.host)
    try:
        yield surface
    finally:
        surface.close()


def test_real_execution_move_leaves_all_remaining_settings_consumers_operable(components):
    report = run_consumers(components)
    assert set(report["consumers"]) == {"autostart_checkbox", "save_dir_edit", "root_level_combo"}
    assert all(value["observation"]["phase"] == "observed" for value in report["consumers"].values())
    assert report["logging_navigation"]["state"]["phase"] == "ready"
    assert report["movement"]["route"] and report["movement"]["reached"]
    assert report["movement"]["synthetic_clock_final_ms"] >= 3200
    assert report["settings_writes"] == 0 and report["mouse_events"] == []
    assert report["settings_values_unchanged"]
