"""The Video CV columns re-flow when a narrow dock cannot show them side by side."""

from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractButton, QVBoxLayout, QWidget

from screen_selector.cv.panel.video_workspace import VideoCvWorkspace
from screen_selector.cv.providers import TemporalProviderParam
from test_cv_video_workspace import _Capture, _panel


def _workspace(qtbot):
    descriptor = SimpleNamespace(
        display_name="Motion",
        provider_id="motion.provider",
        params=(
            TemporalProviderParam("history", "История", "int", 120, 1, 500, 1),
            TemporalProviderParam("shadows", "Тени", "bool", False),
        ),
    )
    registry = SimpleNamespace(descriptors=lambda: (descriptor,))
    mw = SimpleNamespace(
        capture_temporal_source_service=object(),
        temporal_run_service=object(),
        temporal_provider_registry=registry,
        screen_capture_widget=_Capture(),
    )
    host = QWidget()
    qtbot.addWidget(host)
    layout = QVBoxLayout(host)
    layout.setContentsMargins(0, 0, 0, 0)
    workspace = VideoCvWorkspace(_panel(mw=mw), host)
    layout.addWidget(workspace)
    return host, workspace


def _clipped_buttons(workspace):
    return [
        button.text()
        for button in workspace.findChildren(QAbstractButton)
        if button.isVisible() and button.text()
        # A fixed action-button cap is a separate, pinned contract.
        and button.width() < min(button.minimumSizeHint().width(), button.maximumWidth())
    ]


def test_columns_stack_in_a_narrow_dock_and_return_when_wide(qtbot):
    host, workspace = _workspace(qtbot)
    splitter = workspace.workspace_splitter
    columns = [splitter.widget(index) for index in range(3)]
    history = workspace.findChild(QWidget, "sequence_clear_analysis_roi")

    host.resize(2200, 900)
    host.show()
    qtbot.waitExposed(host)
    qtbot.waitUntil(lambda: splitter.orientation() == Qt.Orientation.Horizontal)
    assert _clipped_buttons(workspace) == []

    host.resize(760, 900)
    qtbot.waitUntil(lambda: splitter.orientation() == Qt.Orientation.Vertical)
    # A top-level test host keeps its clamped width; a dock viewport would not.
    qtbot.waitUntil(lambda: (host.resize(760, 900), workspace.width() < 1000)[1])
    assert [splitter.widget(index) for index in range(3)] == columns
    assert workspace.findChild(QWidget, "sequence_clear_analysis_roi") is history
    assert _clipped_buttons(workspace) == []
    assert workspace.inspector_tabs.height() >= 180
    grid = workspace._header_grid
    assert grid.getItemPosition(grid.indexOf(workspace.live_drop_policy_box))[:2] == (4, 1)
    assert workspace.width() < 1000  # the one-row header no longer sets the minimum

    host.resize(2200, 900)
    qtbot.waitUntil(lambda: splitter.orientation() == Qt.Orientation.Horizontal)
    assert workspace.inspector_tabs.minimumHeight() == 0
    assert [splitter.widget(index) for index in range(3)] == columns
    assert grid.getItemPosition(grid.indexOf(workspace.live_drop_policy_box))[:2] == (3, 5)
    assert _clipped_buttons(workspace) == []


def test_lent_parameter_column_keeps_the_current_arrangement(qtbot):
    host, workspace = _workspace(qtbot)
    splitter = workspace.workspace_splitter
    host.resize(2200, 900)
    host.show()
    qtbot.waitExposed(host)
    lent = QWidget()
    qtbot.addWidget(lent)
    QVBoxLayout(lent)
    workspace.parameters_column_widget.setParent(lent)
    lent.layout().addWidget(workspace.parameters_column_widget)
    assert splitter.count() == 2

    host.resize(700, 900)
    qtbot.wait(30)

    assert splitter.orientation() == Qt.Orientation.Horizontal
