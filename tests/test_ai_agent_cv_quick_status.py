"""The shared Processing controls project the selected ROI, not the latest callback."""
from types import SimpleNamespace
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QWidget
from ai_agent.ui.cv_quick_status import CVQuickStatus
from screen_selector.selector.domain.selection_subject import SelectionSubject


class Canvas(QObject):
    selection_subject_changed = Signal(object)

    def select(self, name):
        self.selection_subject = SelectionSubject.element(name)
        self.selection_subject_changed.emit(self.selection_subject)


class Window:
    def __init__(self, name):
        self._quick_turn = True
        self.context = SimpleNamespace(metadata={"roi_target": {"element_id": name, "element_uuid": "uuid-" + name}})
        self._delegated_execution = SimpleNamespace(waiter=SimpleNamespace(active=True))
        self._task_state = SimpleNamespace(phase="awaiting_job")
        self.views = SimpleNamespace(status_label=SimpleNamespace(text=lambda: "Stopped"))
        self.receipt = {"state": "processing"}
        self.runtime = SimpleNamespace(roi_adapter=SimpleNamespace(request_id="job-" + name,
            target=SimpleNamespace(status=lambda key: self.receipt)))

    def is_chat_busy(self):
        return False


def test_selection_projects_own_busy_and_receipt_without_cross_roi_disable(qtbot):
    host = QWidget()
    qtbot.addWidget(host)
    canvas = Canvas(host)
    canvas.elements_map = {name: SimpleNamespace(uuid_val="uuid-" + name, name="Plate " + name) for name in ("A", "B")}
    canvas.select("A")
    host.canvas_controller = canvas
    updates = []
    panel = SimpleNamespace(mw=host, processing_agent_controls=SimpleNamespace(
        set_quick_status=lambda text, **kwargs: updates.append((text, kwargs["busy"]))))
    a, b = Window("A"), Window("B")
    host.ai_agent_roi_workspaces = {"A": a}
    owner = CVQuickStatus(panel, host)
    owner.update(a)
    assert updates[-1][1] and "Plate A" in updates[-1][0]
    canvas.select("B")
    assert not updates[-1][1] and "Plate A" in updates[-1][0]
    host.ai_agent_roi_workspaces["B"] = b
    owner.update(b)
    assert updates[-1][1] and "Plate B" in updates[-1][0]
    b._quick_turn = False  # The same ROI's ordinary chat also owns its live writer.
    a.receipt = {"state": "completed", "receipt": {"accepted": True}}
    a._delegated_execution.waiter.active = False
    a._task_state.phase = "completed"
    owner.update(a)  # Late completion must not replace B's active status.
    assert updates[-1][1] and "Plate B" in updates[-1][0]
    canvas.select("A")
    assert not updates[-1][1] and "панели компьютерного зрения" in updates[-1][0]
    assert "Plate A" in updates[-1][0]
    a.receipt = {"state": "cancelled"}
    owner.refresh()
    assert "не применён" in updates[-1][0] and "Обработка готова" not in updates[-1][0]
    a._roi_closed = True
    host.ai_agent_roi_workspaces.pop("A")
    owner.refresh()
    assert updates[-1] == ("", False)
    b._quick_turn = True
    owner.update(b)
    assert "Plate B" in updates[-1][0]
    owner.update(a)  # The closed chat has stopped at last: B is still running.
    assert "Plate B" in updates[-1][0]
