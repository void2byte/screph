"""Agent receipts name the refusal and never report work that did not happen."""
import pytest

from ai_agent.contracts import ActionStatus
from camera_calibration.ui.dialog import CalibrationDialog
from tests.test_agent_application_tools import approved
from tests.test_camera_calibration_assistant import arguments, attached
from tests.test_camera_calibration_jobs import _board


def start_collection(dialog):
    return dialog.extensions.dispatch("start_collection", {
        "session_id": dialog._session_id, "expected_revision": str(dialog.session.revision),
        "source_key": dialog.extensions.source_key()})


@pytest.mark.parametrize("reason", ["restored_set", "replaced_source"])
def test_collection_that_did_not_start_is_refused(qtbot, reason):
    dialog = CalibrationDialog(frame_provider=lambda: {"source_key": "replacement", "sequence": 2})
    qtbot.addWidget(dialog)
    dialog.raw_confirmed.setChecked(True)
    if reason == "restored_set":
        dialog._restored_dataset = True
    else:
        dialog.session.source_key = "original"
    with pytest.raises(ValueError, match="camera.job_not_started"):
        start_collection(dialog)
    assert not dialog.is_busy and not dialog.extensions._agent_jobs


def test_started_collection_returns_its_own_job(qtbot):
    calls = []

    def snapshot():
        calls.append(1)
        image = _board()
        image[0, 0] = len(calls) % 255
        return {"image": image, "source_key": "same-capture-session", "sequence": len(calls)}

    dialog = CalibrationDialog(frame_provider=snapshot)
    qtbot.addWidget(dialog)
    dialog.raw_confirmed.setChecked(True)
    receipt = start_collection(dialog)
    assert receipt["collection"] == "started" and dialog.is_busy
    dialog.extensions.dispatch("cancel_job", {"job_id": receipt["job_id"]})
    qtbot.waitUntil(lambda: not dialog.is_busy, timeout=15000)


@pytest.mark.parametrize("message, code", [
    ("camera.owner_busy", "camera.owner_busy"),
    ("Cannot read a local file", "camera.action_failed")])
def test_owner_refusal_code_reaches_the_agent(qtbot, tmp_path, message, code):
    def refuse(_arguments):
        raise ValueError(message)

    value, _, _, runtime, _, session = attached(tmp_path, {"solve": refuse})
    session.invoke("camera.inspect", {})
    proposal = session.invoke("camera.solve", arguments(value))
    result = runtime.apply_action(approved(proposal.proposed_actions[0], session.context))
    assert result.status == ActionStatus.BLOCKED and result.error_code == code
    session.cancel()


def test_cancel_reports_only_an_owned_job(qtbot, tmp_path):
    cancelled = []
    value, _, _, runtime, _, session = attached(tmp_path, {
        "solve": lambda _: {"state": "pending", "job_id": "agent-owned"},
        "cancel_job": lambda args: cancelled.append(args["job_id"]) or {"state": "cancelled"}})
    session.invoke("camera.inspect", {})
    proposal = session.invoke("camera.solve", arguments(value))
    assert runtime.apply_action(approved(proposal.proposed_actions[0], session.context)).status == ActionStatus.APPLIED
    foreign = session.invoke("camera.cancel_job", {"job_id": "manual-job"})
    assert foreign.payload["error_code"] == "camera.job_not_owned" and not cancelled
    owned = session.invoke("camera.cancel_job", {"job_id": "agent-owned"})
    assert owned.payload["output"]["state"] == "cancel_requested" and cancelled == ["agent-owned"]
    session.cancel()
