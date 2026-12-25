from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QPushButton, QWidget

from ide_interaction.codegen.gui.runtime_execution_controller import (
    CodegenRuntimeExecutionController,
    RuntimeExecutionPorts,
    RuntimeExecutionView,
)

pytestmark = pytest.mark.usefixtures("qt_application")


def _execution(qtbot, tmp_path):
    parent = QWidget()
    qtbot.addWidget(parent)
    prepared, launched, restarted, cancelled = [], [], [], []
    status = {
        "runner_id": "python",
        "path": tmp_path / "last_run.py",
        "can_restart": True,
    }
    manager = SimpleNamespace(
        active_status=lambda: dict(status),
        launch=lambda path: launched.append(path) or True,
        restart_active=lambda: restarted.append(True) or True,
        should_use_runtime_fix_context=lambda: False,
        collect_recent_history_text=lambda **kwargs: "",
        collect_recent_diagnostics_entries=lambda **kwargs: [],
    )
    view = RuntimeExecutionView(
        run_button=QPushButton(parent),
        stop_button=QPushButton(parent),
        restart_button=QPushButton(parent),
    )
    current = tmp_path / "edited.py"
    ports = RuntimeExecutionPorts(
        get_current_file=lambda: current,
        set_current_file=lambda path: None,
        get_explorer_file=lambda: None,
        persist_editor=lambda path, done: prepared.append((path, done)),
        cancel_preparation=lambda: cancelled.append(True),
        set_current_file_display=lambda *args, **kwargs: None,
        set_status=lambda *args, **kwargs: None,
        set_chat_input=lambda *args: None,
        show_builder=lambda: None,
        append_chat=lambda *args: None,
        send_chat=lambda: None,
        set_summary=lambda value: None,
        show_execution=lambda: None,
        has_runtime_summary=lambda: False,
    )
    controller = CodegenRuntimeExecutionController(
        parent=parent,
        manager=manager,
        translate=lambda text: text,
        view=view,
        ports=ports,
    )
    return controller, prepared, launched, restarted, cancelled, status, view


def test_run_waits_for_save_and_ignores_cancelled_or_duplicate_completion(
    qtbot, tmp_path
):
    controller, prepared, launched, _, cancelled, _, view = _execution(qtbot, tmp_path)
    controller.run()
    assert (
        not launched
        and not view.run_button.isEnabled()
        and view.stop_button.isEnabled()
    )
    controller.stop()
    prepared[0][1](True)
    assert not launched and cancelled == [True]
    controller.run()
    prepared[-1][1](False)
    assert not launched and view.run_button.isEnabled()
    controller.run()
    prepared[-1][1](True)
    prepared[-1][1](True)
    assert launched == [tmp_path / "edited.py"]


def test_restart_saves_the_running_file_and_revalidates_the_target(qtbot, tmp_path):
    controller, prepared, launched, restarted, _, status, _ = _execution(
        qtbot, tmp_path
    )
    controller.restart()
    assert prepared[0][0] == status["path"] and not restarted and not launched
    status["path"] = tmp_path / "changed_run.py"
    prepared[0][1](True)
    assert not restarted
    controller.restart()
    prepared[-1][1](True)
    assert restarted == [True] and not launched
