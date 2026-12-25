"""Verify the live scenario's evidence guards with real published packets."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtGui import QImage
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QWidget
from shiboken6 import isValid

from application_test_lab.feedback_agent_scenario import (
    DEFAULTS, SCENARIO_ID, FeedbackAgentExecution, _OwnedTaskWindow,
    _assert_packet_binding, _pixel_digest, _verify_pixels,
)
from application_test_lab.runtime_cleanup import register_runtime_cleanup
from feedback.agent_context import FrozenTaskContext
from test_feedback_media import media_draft


def packet(tmp_path):
    draft, blobs = media_draft(tmp_path)
    prepared = FrozenTaskContext.from_draft(draft).publish_for_task(
        root=tmp_path / "tasks", media_store=blobs)
    expected = {"draft_id": draft.draft_id, "revision": draft.revision,
                "text": draft.text, "context": draft.task_context.to_dict(),
                "media": [media.to_dict() for media in draft.media]}
    return prepared, expected


def test_live_guard_checks_real_worker_packet_and_exact_pixels(tmp_path):
    prepared, expected = packet(tmp_path)
    receipt, payload, images = _assert_packet_binding(prepared, expected)
    assert receipt["media_count"] == 1 and payload["text"] == expected["text"]
    image = QImage.fromData(Path(images[0]).read_bytes(), "PNG")
    result = _verify_pixels(prepared, _pixel_digest(image))
    assert result["verified"] is True
    assert result["image_sha256"] == [expected["media"][0]["sha256"]]
    with pytest.raises(AssertionError, match="pixels differ"):
        _verify_pixels(prepared, "0" * 64)
    Path(images[0]).write_bytes(b"changed after approval")
    with pytest.raises(ValueError):
        _verify_pixels(prepared, _pixel_digest(image))


@pytest.mark.parametrize("field", ["draft_id", "revision", "text", "context", "media"])
def test_live_guard_rejects_mismatched_source_approval(tmp_path, field):
    prepared, expected = packet(tmp_path)
    changed = deepcopy(expected)
    changed[field] = {"context": {}, "media": [], "revision": -1}.get(field, "changed")
    with pytest.raises(AssertionError, match=field):
        _assert_packet_binding(prepared, changed)


def test_scenario_identity_and_default_scope_are_finite():
    assert SCENARIO_ID == "app.feedback.agent-tasks"
    assert DEFAULTS["support_roundtrip"] is True
    assert not {"code", "python", "path", "endpoint", "factory"} & DEFAULTS.keys()


class DelayedCloseWindow(QWidget):
    """A real Qt close which acknowledges asynchronously, without owner mocks."""
    def __init__(self):
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.allow_close = False
        self.close_attempts = 0

    def closeEvent(self, event):
        self.close_attempts += 1
        if self.allow_close:
            super().closeEvent(event)
        else:
            self.hide()  # Hidden is deliberately weaker than native destruction.
            event.ignore()

    def acknowledge(self):
        self.allow_close = True
        QTimer.singleShot(0, self.close)


@pytest.mark.parametrize("outcome", ["completed", "failed", "cancelled", "timeout"])
def test_finish_defers_restoration_and_one_terminal_result_until_real_close(
        qtbot, tmp_path, outcome):
    window = DelayedCloseWindow()
    # This test owns and verifies native deletion explicitly; pytest-qt must
    # not call close() again on the retained Python wrapper during teardown.
    window.show()
    context = SimpleNamespace(workspace_root=tmp_path, session_tainted=False)
    execution = FeedbackAgentExecution(context, parameters={"screenshots": False})
    execution.output.mkdir(parents=True)
    lease = _OwnedTaskWindow(window, timeout_seconds=0 if outcome == "timeout" else 45)
    execution._task_windows.append(lease)
    register_runtime_cleanup(execution, lease)
    restoration, results = [], []
    execution.defer(lambda: restoration.append("settings restored"))
    execution.completed.connect(lambda _result: results.append(("completed", "")))
    execution.failed.connect(lambda error, _details: results.append(("failed", error)))
    execution.cancel_requested = outcome == "cancelled"
    try:
        execution._finish("original scenario failure" if outcome == "failed" else "")
        execution._finish()  # Repeated callbacks cannot erase the first failure.
        assert isValid(window) and not window.isVisible()
        assert not execution.done and not restoration and not results
        assert window.close_attempts == 1
        if outcome == "timeout":
            assert lease.timed_out and context.session_tainted
        window.acknowledge()
        qtbot.waitUntil(lambda: execution.done)
        assert not isValid(window) and lease.complete
        assert restoration == ["settings restored"] and len(results) == 1
        assert results[0][0] == ("completed" if outcome == "completed" else "failed")
        if outcome == "failed":
            assert results[0][1] == "original scenario failure"
        elif outcome == "cancelled":
            assert "cancelled" in results[0][1].lower()
        elif outcome == "timeout":
            assert "cleanup failed" in results[0][1]
        assert execution.final_evidence["runtime_cleanup"][0]["window_destroyed"] is True
        qtbot.wait(50)
        assert len(results) == 1
    finally:
        if isValid(window):
            window.acknowledge()
            qtbot.waitUntil(lambda: not isValid(window))
        execution.deleteLater()
