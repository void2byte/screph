"""Demonstrations use fine polling; ordinary live-test pacing stays configurable."""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

from application_test_lab.journeys.base import LiveJourneyExecution


@pytest.mark.parametrize("scenario_id, configured, expected", [
    ("demo.program-overview", 80, 25),
    ("demo.setup-models-accounts", 120, 25),
    ("demo.program-overview", 10, 10),
    ("selector.canvas-live", 80, 80),
    ("selector.canvas-live", 120, 120),
])
def test_presentation_cadence_keeps_non_demo_pacing(qtbot, tmp_path, scenario_id, configured, expected):
    selector = QWidget()
    qtbot.addWidget(selector)
    selector.canvas_controller = SimpleNamespace()
    selector.cv_panel_widget = SimpleNamespace()
    selector.ui_manager = SimpleNamespace(is_magnifier_visible=lambda: False,
        toggle_magnifier=lambda *_args, **_options: None)
    context = SimpleNamespace(workspace_root=tmp_path, ensure_selector=lambda: selector)
    execution = LiveJourneyExecution(context, scenario_id=scenario_id,
        parameters={"step_delay_ms": configured}, journey=lambda _ex: iter(()),
        read_only=True, manage_canvas=False)
    execution.start()
    try:
        assert execution.timer.interval() == expected
        if scenario_id.startswith("demo."):
            assert execution.timer.timerType() == Qt.TimerType.PreciseTimer
        else:
            assert execution.timer.timerType() == Qt.TimerType.CoarseTimer
    finally:
        execution.timer.stop()
        execution.cleanup.close()
