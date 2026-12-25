"""Real Qt notices and both cooperative schedulers keep the next stage reachable."""
from types import SimpleNamespace as NS

import pytest
from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import QApplication, QDialog, QPushButton, QVBoxLayout, QWidget

from application_test_lab import demo_errors
from application_test_lab.demo_errors import DemonstrationErrorDialog, attempt_scene
from application_test_lab.journeys.base import LiveJourneyExecution
from application_test_lab.cv_workflow_base import LiveCVWorkflowExecution


def make_execution(kind, qtbot, tmp_path):
    host = QWidget()
    host.resize(700, 420)
    button = QPushButton("Host is interactive", host)
    QVBoxLayout(host).addWidget(button)
    qtbot.addWidget(host)
    host.show()
    context = NS(workspace_root=tmp_path, session_tainted=False)
    if kind == "journey":
        ex = LiveJourneyExecution(context, scenario_id="demo.setup-models-accounts", parameters={"screenshots": False},
                                  journey=lambda _: iter(()), read_only=True, manage_canvas=False)
    else:
        ex = LiveCVWorkflowExecution(context, image_id="demo-errors")
    ex.output.mkdir(parents=True)
    ex.selector = ex.host = host
    ex.resources_before = {}
    ex.recording = NS(current={})
    ex.voice_stopped = []
    ex.demo_narration = NS(stop=lambda **_: ex.voice_stopped.append(True))
    return ex, host, button


@pytest.mark.parametrize("kind", ["journey", "cv"])
@pytest.mark.parametrize("failure", ["action", "predicate", "timeout"])
def test_failed_scene_has_three_second_modeless_notice_then_next_step(qtbot, tmp_path, monkeypatch, kind, failure):
    now = [10.0]
    monkeypatch.setattr(demo_errors, "monotonic", lambda: now[0])
    ex, host, button = make_execution(kind, qtbot, tmp_path)
    events, failures, completed = [], [], []
    ex.failed.connect(lambda message, _: failures.append(message))
    ex.completed.connect(completed.append)
    wait = ex.wait if kind == "journey" else ex._wait

    def first():
        events.append("first")
        if failure == "action":
            raise RuntimeError("<Missing connection choice>")
        def predicate():
            if failure == "predicate":
                raise RuntimeError("<Missing connection choice>")
            return False
        yield wait(predicate, "Connection choice deadline", -1)
        pytest.fail("Failed action resumed")

    def workflow():
        yield from attempt_scene(ex, "connections", "API и Codex Account", first)
        events.append("second")
        yield None
    ex.flow = workflow()
    try:
        ex._advance()
        if failure != "action":
            ex._advance()
        notice = host.findChild(DemonstrationErrorDialog)
        assert notice is not None and notice.isVisible()
        assert not notice.isModal() and QApplication.activeModalWidget() is None
        assert notice.description.textFormat() == Qt.TextFormat.PlainText
        assert "API и Codex Account" in notice.heading.text()
        assert notice.grab().save(str(tmp_path / "demo-error-notice.png"))
        assert events == ["first"] and ex.voice_stopped == [True]
        assert ex.recording.current["status"] == "failed"
        with qtbot.waitSignal(button.clicked):
            qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
        now[0] += 2.999
        ex._advance()
        assert notice.isVisible() and events == ["first"]
        now[0] += .002
        ex._advance()
        assert not notice.isVisible() and events == ["first", "second"]
        ex._advance()
        assert ex.done and len(failures) == 1 and not completed
        assert ex.final_evidence["demonstration_completed_with_errors"] is True
        assert ex.final_evidence["demo_scene_errors"][0]["scene"] == "connections"
        assert ex.final_evidence["demo_scene_errors"][0]["continued"] is True
        assert not ex.context.session_tainted
    finally:
        if not ex.done:
            ex.cancel()
        ex.deleteLater()


@pytest.mark.parametrize("kind", ["journey", "cv"])
def test_cancel_during_error_notice_stops_and_closes_it(qtbot, tmp_path, kind):
    ex, host, _button = make_execution(kind, qtbot, tmp_path)
    events = []
    def action():
        raise RuntimeError("Missing page")
        yield
    def workflow():
        yield from attempt_scene(ex, "first", "Первый этап", action)
        events.append("must not run")
    ex.flow = workflow()
    # CV workflows delegate this to their concrete cleanup owner.
    if kind == "cv":
        ex._cleanup = lambda: ex.flow.close()
    try:
        ex._advance()
        notice = host.findChild(DemonstrationErrorDialog)
        assert notice.isVisible()
        ex.cancel()
        assert ex.done and not notice.isVisible() and not events
        assert not ex.final_evidence.get("demonstration_completed_with_errors")
        assert ex.final_evidence["demo_scene_errors"][0]["continued"] is False
    finally:
        ex.deleteLater()


def test_guided_chapter_error_is_delivered_once_and_not_repeated_during_notice():
    from application_test_lab.guided_tour.execution import GuidedTourExecution
    ex = NS(final_evidence={}, video_import_chapter=NS(error="Import failed", blocked=False))
    assert str(GuidedTourExecution._pending_scene_error(ex)) == "Import failed"
    assert GuidedTourExecution._pending_scene_error(ex) is None
    # A synchronous chapter check can reach the scene boundary first.
    ex.screen_capture_chapter = NS(error="Capture failed", blocked=False)
    ex.final_evidence["demo_scene_errors"] = [{"error": "Capture failed"}]
    assert GuidedTourExecution._pending_scene_error(ex) is None


def test_canvas_timeout_releases_modal_picker_and_clicks_before_notice(qtbot, tmp_path):
    from application_test_lab.guided_tour.canvas_project import CanvasProjectChapter
    ex, host, _button = make_execution("journey", qtbot, tmp_path)
    ex.set_host = lambda widget: setattr(ex, "host", widget)
    chapter = CanvasProjectChapter.__new__(CanvasProjectChapter)
    QObject.__init__(chapter)
    chapter.t, chapter.error = ex, ""
    clicked = []
    chapter.clicks = [NS(stop=lambda: clicked.append("stopped"))]
    picker = QDialog(host)
    picker.setModal(True)
    chapter.dialogs = [picker]
    chapter.expecting = (QDialog, host)
    chapter.seen = picker
    def action():
        picker.show()
        ex.set_host(picker)
        assert QApplication.activeModalWidget() is picker
        yield ex.wait(lambda: False, "PNG validation did not finish", -1)
    ex.flow = attempt_scene(ex, "import", "Импорт", action, recover=chapter.recover_scene)
    try:
        ex._advance()
        ex._advance()
        notice = host.findChild(DemonstrationErrorDialog)
        assert notice.isVisible() and not notice.isModal()
        assert not picker.isVisible() and QApplication.activeModalWidget() is None
        assert clicked == ["stopped"] and ex.host is host
        assert chapter.expecting is None and chapter.error
        ex.cancel()
    finally:
        ex.deleteLater()
        chapter.deleteLater()


def test_failed_recovery_requires_session_restart(qtbot, tmp_path):
    ex, host, _button = make_execution("journey", qtbot, tmp_path)
    def action():
        raise TimeoutError("Step failed")
        yield
    def recover(_error):
        raise RuntimeError("Owned dialog could not close")
    try:
        with pytest.raises(RuntimeError, match="Owned dialog"):
            list(attempt_scene(ex, "import", "Импорт", action, recover=recover))
        assert ex.context.session_tainted
        assert not host.findChildren(DemonstrationErrorDialog)
    finally:
        ex.deleteLater()


@pytest.mark.parametrize("reason", ["cancelled", "budget", "tainted"])
def test_stop_conditions_are_not_recoverable(qtbot, tmp_path, reason):
    from llm.core.errors import LLMBudgetExceededError
    ex, host, _button = make_execution("journey", qtbot, tmp_path)
    ex.cancel_requested = reason == "cancelled"
    ex.context.session_tainted = reason == "tainted"
    error = LLMBudgetExceededError("Budget stopped") if reason == "budget" else RuntimeError("Stop")
    def action():
        raise error
        yield
    try:
        with pytest.raises(type(error)):
            list(attempt_scene(ex, "first", "Первый этап", action))
        assert not host.findChildren(DemonstrationErrorDialog)
        assert not ex.final_evidence.get("demo_scene_errors")
    finally:
        ex.deleteLater()
