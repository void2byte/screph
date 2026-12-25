from types import SimpleNamespace

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QWidget

from application_test_lab.demonstrations import DEMONSTRATIONS
from application_test_lab.guided_tour.introduction import show_introduction
from application_test_lab.guided_tour.overlay import TourCursor, TourOverlay
from ui_common.demo_timing import DemoTiming


def test_introduction_records_large_window_and_closes_on_cancellation(qtbot, tmp_path):
    host = QWidget()
    host.resize(1280, 800)
    qtbot.addWidget(host)
    host.show()
    cursor, overlay = TourCursor(host), TourOverlay(host)
    events = []
    execution = SimpleNamespace(
        parameters={"intro_seconds": 9, "show_hints": True, "narration_enabled": False},
        scenario_id="demo.datasets", cancel_requested=False, final_evidence={}, output=tmp_path, host=host,
        cursor=cursor, overlay=overlay, cancel=lambda: events.append("cancel"),
    )
    execution.recording = SimpleNamespace(
        start_step=lambda step, text, record: events.append((step["id"], record, execution.host)),
        end_step=lambda: events.append("end"),
    )
    flow = show_introduction(execution, "demo.datasets", settle=lambda seconds: seconds)
    assert next(flow) == .15
    dialog = execution.host
    assert dialog is not host and dialog.isVisible()
    assert dialog.width() >= 900 and dialog.height() >= 600
    definition = next(demo for demo in DEMONSTRATIONS if demo.scenario_id == "demo.datasets")
    assert dialog.title_label.text() == QCoreApplication.translate(
        "ApplicationTestLabCatalog", definition.title)
    assert next(flow) == 9
    assert events[0] == ("introduction", True, dialog)
    dialog.cancel_button.click()
    assert events[-1] == "cancel"
    flow.close()
    assert execution.host is host
    assert not dialog.isVisible()


def test_hidden_unvoiced_introduction_has_no_reading_pause(qtbot, tmp_path):
    host = QWidget()
    qtbot.addWidget(host)
    host.resize(1280, 800)
    host.show()
    execution = SimpleNamespace(
        parameters={"intro_seconds": 30, "show_hints": False, "narration_enabled": False},
        scenario_id="demo.datasets", cancel_requested=False, final_evidence={},
        output=tmp_path, host=host, cursor=TourCursor(host), overlay=TourOverlay(host),
        cancel=lambda: None,
        recording=SimpleNamespace(start_step=lambda *args, **kwargs: None, end_step=lambda: None),
    )
    waits = []
    flow = show_introduction(execution, "demo.datasets", settle=lambda seconds: waits.append(seconds) or seconds)
    assert list(flow) == [0.15]
    assert waits == [0.15]
    assert execution.host is host


def test_disabled_hints_remain_hidden_after_host_and_step_changes(qtbot):
    hosts = [QWidget(), QWidget()]
    for host in hosts:
        qtbot.addWidget(host)
        host.resize(1280, 800)
        host.show()
    overlay = TourOverlay(hosts[0])
    overlay.set_hints_enabled(False)
    overlay.set_host(hosts[1])
    overlay.present({"id": "1", "title": "Title", "on_screen": "Hint"}, "Narration")
    assert not overlay.isVisible()


def test_speed_scales_motion_and_reading_together():
    normal = DemoTiming.for_pace("natural", speed_percent=100)
    faster = DemoTiming.for_pace("natural", speed_percent=200)
    assert faster.drag == normal.drag / 2
    assert faster.pointer_move == normal.pointer_move / 2
    assert faster.reading_seconds("A reasonably long instructional caption") == normal.reading_seconds("A reasonably long instructional caption") / 2
