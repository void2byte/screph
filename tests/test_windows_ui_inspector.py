from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from threading import Event

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QDialog

from automation_runtime.windows_ui.inspector import RecordingUiInspector


@dataclass(frozen=True)
class _Match:
    bounds: tuple[float, float, float, float]
    is_enabled: bool = True
    is_offscreen: bool = False


@dataclass(frozen=True)
class _FindResult:
    status: str
    candidates: tuple[_Match, ...] = ()
    reason: str = ""


class _Client:
    def __init__(self, result: _FindResult) -> None:
        self.result = result
        self.calls = []

    def find(self, locator, *, timeout, cancel):
        self.calls.append((locator, timeout))
        cancel()
        return self.result


class _BlockingClient(_Client):
    def __init__(self, result: _FindResult) -> None:
        super().__init__(result)
        self.entered = Event()
        self.release = Event()

    def find(self, locator, *, timeout, cancel):
        self.calls.append((locator, timeout))
        self.entered.set()
        while not self.release.wait(0.01):
            cancel()
        cancel()
        return self.result


def _context() -> dict:
    return {
        "schema": "screph.recording-code-context.v1",
        "steps": [
            {
                "step_id": "step-1",
                "action_type": "mouse_click",
                "source_event_ids": ["event-1"],
                "event": {
                    "type": "mouse_click",
                    "uia": {
                        "schema": "screph.windows-ui-observation.v1",
                        "source_event_id": "event-1",
                        "status": "ok",
                        "target": {
                            "control_type": "ControlType.Button",
                            "automation_id": "save",
                            "name": "Save",
                            "bounds": [1, 2, 30, 40],
                        },
                        "ancestors": [
                            {"control_type": "ControlType.Window", "automation_id": "main"}
                        ],
                        "ancestor_path_complete": True,
                    }
                },
            }
        ],
    }


def test_inspector_does_not_query_until_explicit_check_and_returns_original_context(qtbot):
    context = _context()
    client = _Client(_FindResult("matched", (_Match((1, 2, 30, 40)),)))
    dialog = RecordingUiInspector(context, client=client)
    qtbot.addWidget(dialog)

    assert dialog.context is context
    assert dialog.accepted_context is None
    assert client.calls == []
    assert dialog.check_button.objectName() == "recordingUiInspectorCheckButton"
    assert dialog.check_button.isEnabled()

    dialog.check_button.click()
    qtbot.waitUntil(lambda: bool(client.calls), timeout=5000)
    qtbot.waitUntil(lambda: "Элемент найден" in dialog.details_label.text(), timeout=5000)

    assert client.calls[0][1] == 3.0
    assert "(1, 2, 30, 40)" in dialog.details_label.text()
    assert "AutomationId save" in dialog.details_label.text()
    assert "доступен: да" in dialog.details_label.text()
    dialog.handoff_button.click()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.accepted_context is context


def test_inspector_marks_non_checkable_step_and_cancels_when_context_is_no_longer_current(qtbot):
    context = _context()
    context["steps"][0]["event"]["uia"]["status"] = "pending"
    current = {"value": True}
    client = _Client(_FindResult("matched"))
    dialog = RecordingUiInspector(context, client=client, current=lambda: current["value"])
    qtbot.addWidget(dialog)

    assert not dialog.check_button.isEnabled()
    assert client.calls == []
    QApplication.sendEvent(dialog, QEvent(QEvent.Type.LanguageChange))
    assert dialog.handoff_button.text() == "Передать агенту"

    current["value"] = False
    qtbot.waitUntil(lambda: dialog.result() == QDialog.DialogCode.Rejected, timeout=1000)
    assert client.calls == []


def test_inspector_rejects_direct_accept_when_context_is_stale(qtbot):
    dialog = RecordingUiInspector(_context(), current=lambda: False)
    qtbot.addWidget(dialog)

    dialog.accept()

    assert dialog.result() == QDialog.DialogCode.Rejected
    assert dialog.accepted_context is None


def test_inspector_retains_result_for_checked_step_when_selection_changes(qtbot):
    context = _context()
    second_step = deepcopy(context["steps"][0])
    second_step["step_id"] = "step-2"
    second_step["source_event_ids"] = ["event-2"]
    second_step["event"]["uia"]["source_event_id"] = "event-2"
    second_step["event"]["uia"]["target"]["automation_id"] = "open"
    second_step["event"]["uia"]["target"]["name"] = "Open"
    context["steps"].append(second_step)
    client = _BlockingClient(_FindResult("matched", (_Match((1, 2, 30, 40)),)))
    dialog = RecordingUiInspector(context, client=client)
    qtbot.addWidget(dialog)

    dialog.check_button.click()
    qtbot.waitUntil(client.entered.is_set, timeout=5000)
    dialog.steps_table.selectRow(1)
    client.release.set()
    qtbot.waitUntil(lambda: "step-1" in dialog._check_results, timeout=5000)

    assert "AutomationId open" in dialog.details_label.text()
    assert "Элемент найден" not in dialog.details_label.text()
    dialog.steps_table.selectRow(0)
    assert "AutomationId save" in dialog.details_label.text()
    assert "Элемент найден" in dialog.details_label.text()
    assert "доступен: да" in dialog.details_label.text()
