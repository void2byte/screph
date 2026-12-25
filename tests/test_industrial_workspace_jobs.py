from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QThread

from screen_selector.cv.panel.industrial_workspace_jobs import (
    IndustrialWorkspaceJobController,
)


def test_industrial_workspace_job_runs_off_ui_thread(qtbot) -> None:
    controller = IndustrialWorkspaceJobController()
    outcomes: list[tuple[str, object]] = []
    idle: list[str] = []
    ui_thread = QCoreApplication.instance().thread()
    controller.succeeded.connect(
        lambda operation, result: outcomes.append((operation, result))
    )
    controller.idle.connect(idle.append)

    def execute() -> dict[str, bool]:
        return {"off_ui": QThread.currentThread() is not ui_thread}

    controller.start("run", execute)
    qtbot.waitUntil(lambda: bool(outcomes) and idle == ["run"], timeout=5000)
    QCoreApplication.processEvents()

    assert outcomes == [("run", {"off_ui": True})]


def test_industrial_workspace_job_reports_failure_and_rejects_overlap(qtbot) -> None:
    controller = IndustrialWorkspaceJobController()
    failures: list[tuple[str, object]] = []
    idle: list[str] = []
    controller.failed.connect(lambda operation, exc: failures.append((operation, exc)))
    controller.idle.connect(idle.append)

    def fail() -> None:
        raise ValueError("broken persisted run")

    controller.start("load_latest", fail)
    try:
        controller.start("run", lambda: None)
    except RuntimeError as exc:
        assert "already active" in str(exc)
    else:
        raise AssertionError("overlapping Industrial job was accepted")

    qtbot.waitUntil(
        lambda: bool(failures) and idle == ["load_latest"],
        timeout=5000,
    )
    QCoreApplication.processEvents()

    assert failures[0][0] == "load_latest"
    assert isinstance(failures[0][1], RuntimeError)
    assert str(failures[0][1]) == "broken persisted run"
