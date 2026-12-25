"""What a refused external agent is told, without the program's windows."""
from threading import Thread
import time
from types import SimpleNamespace

from PySide6.QtWidgets import QApplication
import pytest

from ai_agent.external import refusals
from ai_agent.external.session import ExternalAgentSession


REJECTED = {"phase": "cancelled", "decisions": [{"decision": "approved"}, {"decision": "rejected"}]}


def test_only_refusals_made_for_the_caller_carry_fields():
    private = ValueError("document.failed")
    private.details = {"path": "C:/private"}
    assert refusals.details(private) == {}
    assert refusals.details(refusals.ControlRefusal("agent.control.busy", next="Repeat")) == {"next": "Repeat"}


@pytest.fixture
def session():
    app = QApplication.instance() or QApplication([])
    task = {}
    session = ExternalAgentSession(SimpleNamespace(), status_provider=lambda: dict(task), activate_desktop=False)
    session.request = SimpleNamespace(session_id="dialogue", request_id="turn")
    session.service = SimpleNamespace(proposals=[object()], policy=None, close=lambda: None)

    def call(name, **state):
        task.clear()
        task.update(state)
        answers = []
        worker = Thread(target=lambda: answers.append(session.call(name, {})), daemon=True)
        worker.start()
        deadline = time.monotonic() + 60
        while worker.is_alive() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.01)
        return answers[0]

    yield call
    session.cancel()
    session._cleanup_thread.join(60)
    for _attempt in range(10):
        app.processEvents()
        time.sleep(.03)


def test_next_call_after_the_persons_decision_says_how_the_task_ended(session):
    for phase in ("running", "awaiting_confirmation", "ready_to_resume", "awaiting_job"):
        assert session("screph_call", phase=phase)["status"] == "awaiting_review"
    for name in ("screph_call", "screph_context", "screph_catalog"):
        answer = session(name, **REJECTED)
        assert (answer["status"], answer["error_code"]) == ("rejected", "agent.action_rejected")
        assert "The person rejected" in answer["message"] and "Do not repeat" in answer["next"]
    status = session("screph_status", **REJECTED)
    assert (status["message"], status["next"]) == (answer["message"], answer["next"])
    stopped = session("screph_call", phase="cancelled", decisions=[])
    assert (stopped["status"], stopped["error_code"]) == ("closed", "agent.task_closed")
    assert "rejected" not in stopped["message"]
