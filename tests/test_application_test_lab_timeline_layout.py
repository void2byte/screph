"""The composed Timeline journey is available as a finite opt-in plan."""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QApplication, QTabWidget, QVBoxLayout, QWidget

from application_test_lab.journeys.base import LiveJourneyExecution
from application_test_lab.journeys.registry import create
from application_test_lab.plans import RunPlan


def test_timeline_layout_plan_dispatches_to_real_selector_journey(qapp, tmp_path):
    plan = RunPlan(("capture.timeline-layout",)).validated()
    parameters = plan.parameters["capture.timeline-layout"]
    assert parameters == {"step_delay_ms": 80, "screenshots": True}
    execution = create("capture.timeline-layout",
                       SimpleNamespace(workspace_root=tmp_path), parameters, None)
    assert isinstance(execution, LiveJourneyExecution)
    assert not execution.prepare_scene
    assert execution.scenario_id == "capture.timeline-layout"
    execution.deleteLater()


def test_timeline_journey_positions_the_cursor_read_by_hover_timer(qtbot):
    from application_test_lab.journeys.timeline_layout import _move_desktop_pointer

    if QApplication.platformName() != "offscreen":
        pytest.skip("moves the system cursor")
    host = QWidget()
    host.resize(400, 140)
    qtbot.addWidget(host)
    host.show()
    qtbot.waitExposed(host)
    original = QCursor.pos()
    try:
        QCursor.setPos(host.mapToGlobal(QPoint(350, 110)))
        _move_desktop_pointer(host, QPoint(30, 3))
        assert host.mapFromGlobal(QCursor.pos()) == QPoint(30, 3)
    finally:
        QCursor.setPos(original)


def test_timeline_diagnostics_accept_native_tab_widget_without_exposed_layout(qtbot):
    from application_test_lab.journeys.timeline_layout import _layout_diagnostics

    container = QWidget()
    qtbot.addWidget(container)
    container_layout = QVBoxLayout(container)
    host = QWidget(container)
    QVBoxLayout(host)
    tabs = QTabWidget(container)
    tabs.addTab(QWidget(tabs), "Capture")
    container_layout.addWidget(host)
    container_layout.addWidget(tabs)
    container.resize(400, 300)
    container.show()
    qtbot.waitExposed(container)

    diagnostics = _layout_diagnostics(SimpleNamespace(
        capture_container=container,
        capture_layout=container_layout,
        capture_timeline_host=host,
        capture_tabs=tabs,
    ))
    assert tabs.layout() is None
    assert diagnostics["tabs_layout"] is None
    assert diagnostics["tabs"]["geometry"][2:] == [tabs.width(), tabs.height()]
    assert diagnostics["container_layout"]["geometry"] is not None
