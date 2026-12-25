from types import SimpleNamespace

from PySide6.QtWidgets import QMainWindow, QToolBar

from application_test_lab.context_help import DemoHelpButton
from application_test_lab.help_topics import get_topic
from learning_workspace.workflows.layout import build_actions


class _WorkspaceStub(SimpleNamespace):
    def __getattr__(self, name):
        return lambda *args, **kwargs: None


def test_learning_toolbar_places_agent_demo_help_with_workspace_actions(qtbot):
    window = QMainWindow()
    qtbot.addWidget(window)
    toolbar = QToolBar(window)
    window.addToolBar(toolbar)
    workspace = _WorkspaceStub(
        workspace_toolbar=toolbar,
        _main_window=window,
        _settings_manager=object(),
    )

    build_actions(workspace)

    button = workspace.dataset_agent_help_button
    assert isinstance(button, DemoHelpButton)
    assert button.objectName() == "demoHelp_dataset-agent"
    assert button.parentWidget() is toolbar
    assert toolbar.widgetForAction(toolbar.actions()[-1]) is button
    assert get_topic(button.topic_key).scenario_ids == (
        "agent.annotation-demo.external",
        "demo.datasets",
    )
