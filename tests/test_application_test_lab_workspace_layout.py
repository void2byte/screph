"""The workspace layout journey is a finite opt-in plan with an optional project."""

from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

from application_test_lab.journeys.base import LiveJourneyExecution
from application_test_lab.journeys.registry import create
from application_test_lab.journeys.workspace_layout import _shown_fraction, clipped_captions
from application_test_lab.plans import RunPlan


def test_workspace_layout_plan_uses_the_fixture_unless_a_project_is_given(qapp, tmp_path):
    plan = RunPlan(("selector.workspace-layout",)).validated()
    parameters = plan.parameters["selector.workspace-layout"]
    assert parameters == {"step_delay_ms": 80, "screenshots": True, "project_path": "",
                          "project_sha256": "", "reset_save_profile": False}
    context = SimpleNamespace(workspace_root=tmp_path)

    fixture = create("selector.workspace-layout", context, parameters, None)
    assert isinstance(fixture, LiveJourneyExecution)
    assert fixture.prepare_scene and not fixture.retain_project
    fixture.deleteLater()

    project = create("selector.workspace-layout", context,
                     {**parameters, "project_path": "demo.json", "project_sha256": "0" * 64}, None)
    assert not project.prepare_scene and project.retain_project
    project.deleteLater()


def test_layout_facts_see_scrolled_away_controls_and_short_captions(qtbot):
    window = QWidget()
    qtbot.addWidget(window)
    layout = QVBoxLayout(window)
    pinned = QPushButton("Save", window)
    layout.addWidget(pinned)
    area = QScrollArea(window)
    content = QWidget()
    body = QVBoxLayout(content)
    first = QPushButton("First", content)
    body.addWidget(first)
    body.addSpacing(600)
    last = QPushButton("Last", content)
    body.addWidget(last)
    area.setWidget(content)
    area.setWidgetResizable(True)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    layout.addWidget(area)
    cut = QLabel("A caption that cannot fit", window)
    cut.setFixedWidth(30)
    layout.addWidget(cut)
    window.resize(260, 220)
    window.show()
    qtbot.waitExposed(window)

    assert _shown_fraction(pinned, window) == 1.0
    assert _shown_fraction(first, window) == 1.0
    assert _shown_fraction(last, window) == 0.0
    assert [row["text"] for row in clipped_captions(window, window)] == ["A caption that cannot fit"]
