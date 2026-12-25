"""Exit stays observable through MCP until the application has really closed."""
import pytest
from PySide6.QtCore import QObject
from PySide6.QtWidgets import QMessageBox

from ai_agent.external.bootstrap import ApplicationControl
from ui_common.agent_dialogs import install_agent_dialogs


@pytest.fixture
def broker(qapp, qtbot, tmp_path):
    install_agent_dialogs(qapp)
    application = QObject()
    application.app = qapp
    application.exit_pending = True
    requested = []
    application.request_exit = lambda: requested.append(True)
    directory = tmp_path / "control"
    directory.mkdir()
    control = ApplicationControl(application, directory, start_transport=False)
    control.mark_ready()
    yield control, application, requested
    control.close()
    qtbot.waitUntil(lambda: not control._cleanup.is_alive(), timeout=20000)


def test_shutdown_reply_and_status_point_to_a_blocking_close_dialog(broker, qtbot):
    control, _application, requested = broker
    reply = control._execute("screph_app_shutdown", {})
    assert reply["status"] == "shutdown_requested"
    assert "screph_app_dialog_respond" in reply["next"]
    qtbot.waitUntil(lambda: requested == [True])
    status = control.status()
    assert status["status"] == "shutting_down"
    assert status["shutdown"]["phase"] == "closing"
    box = QMessageBox(QMessageBox.Icon.Critical, "Autosave failed", "Could not autosave before closing.")
    box.addButton("Stay", QMessageBox.ButtonRole.RejectRole)
    box.addButton("Close without saving", QMessageBox.ButtonRole.DestructiveRole)
    box.setModal(True)
    qtbot.addWidget(box)
    box.show()
    qtbot.waitUntil(lambda: control.status()["shutdown"]["phase"] == "waiting_for_dialog")
    blocking = control.status()["shutdown"]["blocking_dialogs"]
    assert [row["title"] for row in blocking] == ["Autosave failed"]
    # The dialog itself is answered with the ordinary dialog tools.
    listed = control._execute("screph_app_dialogs", {})
    assert any(row["dialog_id"] == blocking[0]["dialog_id"] for row in listed["dialogs"])
    box.close()


def test_new_work_is_refused_while_exiting_but_observation_stays(broker):
    control, _application, _requested = broker
    control._execute("screph_app_shutdown", {})
    for name, args in (("screph_app_open_task", {"idempotency_key": "k", "objective": "x", "execution": "external",
                                                   "mode": "delegated", "artifact_consent": False}),
                       ("screph_app_open_document", {"kind": "image", "path": "C:/x.png", "sha256": "0" * 64,
                                                     "expected_revision": "r"})):
        with pytest.raises(ValueError, match="agent.control.shutting_down"):
            control._execute(name, args)
    assert control._execute("screph_app_status", {})["status"] == "shutting_down"
    assert "dialogs" in control._execute("screph_app_dialogs", {})


def test_declined_exit_returns_to_ready(broker, monkeypatch):
    control, application, _requested = broker
    control._execute("screph_app_shutdown", {})
    application.exit_pending = False  # "Stay in the application"
    clock = control._shutdown_requested_at + 5
    monkeypatch.setattr("ai_agent.external.bootstrap.time.monotonic", lambda: clock)
    status = control.status()
    assert status["status"] == "ready"
    assert status["last_shutdown"] == "declined"
