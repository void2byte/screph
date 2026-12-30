"""Control panel of the recognition service: the facts read from the service files, the
actions it starts and the places of the program that open it. No service, no task
scheduler and no child process: the panel's process start is replaced by a recorder.
"""
from datetime import datetime, timedelta, timezone
import json
import os

import pytest
from PySide6.QtWidgets import QPushButton

from automation_runtime import recognition_server_control as control
from gui import recognition_server_panel
from gui.recognition_server_panel import RecognitionServerPanel
from utils import process_priority

NOW = datetime(2026, 12, 17, 6, 0, 0, tzinfo=timezone.utc)
DEAD_PID = 4_000_000
READY = {"event": "ready", "bind": "192.168.1.10", "also": ["172.20.64.1"], "port": 47631,
         "clients": ["192.168.1.20"], "threads": 6, "device": "cuda", "projects": ["my-bot"],
         "template_device": "opencl:Intel(R) UHD Graphics 630", "template_note": "selected by the hardware benchmark",
         "priority": "above_normal"}


def _stamp(seconds_ago):
    return (NOW - timedelta(seconds=seconds_ago)).isoformat(timespec="milliseconds")


def _request(seconds_ago, path, ms, served, client="192.168.1.20"):
    return {"event": "request", "at": _stamp(seconds_ago), "served": served, "server_ms": ms,
            "client": client, "path": path}


def _service(tmp_path, events, *, pid=None):
    base = tmp_path / "RecognitionServer"
    (base / "logs").mkdir(parents=True)
    (base / "service.json").write_text(json.dumps({"python": "python.exe", "revision": "origin/main"}),
                                       encoding="utf-8-sig")
    (base / "current.txt").write_text(str(base / "releases" / "0123456789ab") + "\r\n", encoding="utf-8-sig")
    (base / "server.pid").write_text(str(os.getpid() if pid is None else pid), encoding="ascii")
    (base / "logs" / "server.log").write_text("".join(json.dumps(event) + "\n" for event in events),
                                              encoding="utf-8")
    return base


def _running(tmp_path, **ready):
    events = [{"event": "starting", "at": _stamp(4000)}, {**READY, "at": _stamp(3990), "pid": os.getpid(), **ready},
              _request(900, "/evaluate", 999, 1),  # older than the window
              _request(200, "/evaluate", 12, 2), _request(120, "/evaluate", 40, 3),
              _request(60, "/evaluate", 20, 4, client="127.0.0.1"), _request(30, "/text", 210, 5)]
    return _service(tmp_path, events)


# --- facts ---------------------------------------------------------------------------------

def test_a_computer_without_the_service_says_so(tmp_path):
    facts = control.read_facts(tmp_path / "RecognitionServer", now=NOW)
    assert facts.state == "not_installed" and facts.pid is None and not facts.load


def test_facts_of_a_running_service_come_from_its_files(tmp_path):
    facts = control.read_facts(_running(tmp_path), now=NOW)
    assert facts.state == "ready" and facts.pid == os.getpid()
    assert facts.release == "0123456789ab" and facts.revision == "origin/main"
    assert facts.priority == process_priority.process_priority()
    assert facts.ready["template_device"] == "opencl:Intel(R) UHD Graphics 630" and facts.served == 5
    assert facts.started_at == _stamp(4000)
    assert [(row.route, row.requests, row.median_ms, row.max_ms) for row in facts.load] == [
        ("/evaluate", 3, 20.0, 40.0), ("/text", 1, 210.0, 210.0)]
    assert facts.clients == (("192.168.1.20", 3), ("127.0.0.1", 1)) and facts.window_s == 200
    assert [event["event"] for event in facts.events] == ["starting", "ready"]


def test_a_stopped_or_failed_server_is_told_apart(tmp_path):
    stopped = control.read_facts(_service(tmp_path / "a", [{"event": "starting", "at": _stamp(50)},
                                                             {**READY, "at": _stamp(40)},
                                                             {"event": "stopped", "at": _stamp(5)}], pid=DEAD_PID),
                                 now=NOW)
    assert stopped.state == "stopped" and stopped.pid is None and not stopped.ready and not stopped.load
    failed = control.read_facts(_service(tmp_path / "b", [
        {"event": "starting", "at": _stamp(50)},
        {"event": "error", "at": _stamp(40), "error": "TemplateComputeError: Selected template device did not start"}],
        pid=DEAD_PID), now=NOW)
    assert failed.state == "failed" and "did not start" in failed.error
    starting = control.read_facts(_service(tmp_path / "c", [{"event": "starting", "at": _stamp(3)}]), now=NOW)
    assert starting.state == "starting" and starting.pid == os.getpid()


def test_the_start_of_a_long_run_is_read_from_the_head_of_its_log(tmp_path):
    requests = [_request(100 - index % 90, "/evaluate", 5, index + 1) for index in range(9000)]  # about 1.2 MB
    base = _service(tmp_path, [{"event": "starting", "at": _stamp(90000)}, {**READY, "at": _stamp(89990)}, *requests])
    assert (base / "logs" / "server.log").stat().st_size > control._TAIL_BYTES
    facts = control.read_facts(base, now=NOW)
    assert facts.state == "ready" and facts.ready["device"] == "cuda" and facts.served == 9000
    assert facts.load[0].route == "/evaluate" and facts.load[0].requests < 9000


def test_service_commands_are_the_service_script_actions(tmp_path):
    script = tmp_path / "recognition_server_service.ps1"
    assert control.service_command("restart", script=script)[-4:] == ["-File", str(script), "-Action", "restart"]
    tune = control.service_command("tune", script=script, device="opencl:Intel(R) UHD Graphics 630", repeats=3)
    assert tune[6:] == ["-Action", "tune", "-TestSet", "auto", "-Repeats", "3", "-Device",
                        "opencl:Intel(R) UHD Graphics 630"]
    assert control.service_command("select", script=script, policy="cpu", no_restart=True)[6:] == [
        "-Action", "select", "-Policy", "cpu", "-NoRestart"]
    with pytest.raises(ValueError):
        control.service_command("update", script=script)
    with pytest.raises(ValueError):
        control.service_command("select", script=script)


# --- the panel ---------------------------------------------------------------------------------

@pytest.fixture
def panel(qtbot, tmp_path, monkeypatch):
    base = _running(tmp_path)
    monkeypatch.setattr(control, "service_script", lambda: tmp_path / "recognition_server_service.ps1")
    spawned, answers = [], []

    def confirm(text):
        answers.append(text)
        return confirm.answer

    confirm.answer = True
    widget = RecognitionServerPanel(read_facts=lambda: control.read_facts(base, now=NOW), confirm=confirm)
    widget._spawn = lambda command: spawned.append(command) or object()
    qtbot.addWidget(widget)
    widget.spawned, widget.answers, widget.confirm, widget.base = spawned, answers, confirm, base
    return widget


def _text(panel, name):
    return panel._rows[name][1].text()


def test_panel_shows_the_running_service(panel):
    assert _text(panel, "state") == "Работает."
    assert _text(panel, "address") == "192.168.1.10, 172.20.64.1, порт 47631"
    assert _text(panel, "clients") == "192.168.1.20" and _text(panel, "projects") == "my-bot"
    assert _text(panel, "text") == "cuda, потоков: 6"
    assert _text(panel, "template") == "opencl:Intel(R) UHD Graphics 630 — selected by the hardware benchmark"
    assert _text(panel, "release") == "0123456789ab · origin/main" and _text(panel, "served") == "5"
    assert _text(panel, "priority") == panel._priority_title(process_priority.process_priority())
    assert panel.load_table.rowCount() == 2
    assert [panel.load_table.item(0, column).text() for column in range(5)] == ["/evaluate", "3", "20", "40", "40"]
    assert "200" in panel.load_group.title() and "192.168.1.20 — 3" in panel.load_clients_label.text()
    assert not panel.start_button.isEnabled() and panel.stop_button.isEnabled() and panel.restart_button.isEnabled()


def test_an_action_that_interrupts_clients_is_confirmed_first(panel):
    panel.confirm.answer = False
    assert not panel.run_action("restart") and not panel.spawned and len(panel.answers) == 1
    panel.confirm.answer = True
    assert panel.run_action("restart")
    assert panel.spawned[0][6:] == ["-Action", "restart"] and panel.busy()
    # One action at a time: the controls wait for it.
    assert not panel.run_action("stop") and len(panel.spawned) == 1
    assert not any(button.isEnabled() for button in (panel.start_button, panel.stop_button, panel.restart_button,
                                                     panel.tune_button, panel.apply_policy_button))
    assert "restart" in panel.output_label.text()
    panel.finish_action(0)
    assert not panel.busy() and panel.restart_button.isEnabled() and panel.output_label.text() == ""


def test_measurement_changes_nothing_and_is_not_confirmed(panel):
    assert panel.run_action("benchmark")
    assert panel.spawned[0][6:] == ["-Action", "benchmark", "-TestSet", "auto"] and not panel.answers
    panel.feed_output("640x360 / 16x16: cpu=40.1  opencl:Integrated=9.0\n")
    panel.finish_action(3)
    assert "640x360 / 16x16" in panel.output.toPlainText()
    assert "benchmark" in panel.output_label.text() and "3" in panel.output_label.text()


def test_hardware_report_fills_the_devices_and_the_stored_selection(panel):
    assert panel.run_action("hardware")
    inventory = {"cpu": {"name": "test"}, "fingerprint": "f", "opencl_devices": [
        {"key": "opencl:Quadro P600"}, {"key": "opencl:Intel(R) UHD Graphics 630"}]}
    status = {"policy": "auto", "devices": ["opencl:Intel(R) UHD Graphics 630", "opencl:Quadro P600"],
              "uses": "opencl:Intel(R) UHD Graphics 630", "reason": "selected by the hardware benchmark",
              "benchmark": {"created": "2026-12-17T05:24:20+00:00", "selected": "opencl:Intel(R) UHD Graphics 630",
                            "set": {"kind": "project"}, "current": True}}
    panel.feed_output(json.dumps(inventory, indent=1) + "\n" + json.dumps(status, indent=1) + "\n")
    panel.finish_action(0)
    keys = [panel.policy_combo.itemData(index) for index in range(panel.policy_combo.count())]
    assert keys == ["auto", "cpu", "opencl:Quadro P600", "opencl:Intel(R) UHD Graphics 630"]
    assert panel.policy_combo.currentData() == "auto" and panel.device_combo.itemData(0) == ""
    text = panel.selection_label.text()
    assert "opencl:Intel(R) UHD Graphics 630 (selected by the hardware benchmark)" in text
    assert "2026-12-17 05:24" in text and "project" in text
    # The operator limits the measurement to the integrated device and applies a policy.
    panel.device_combo.setCurrentIndex(panel.device_combo.findData("opencl:Intel(R) UHD Graphics 630"))
    assert panel.run_action("tune")
    assert panel.spawned[-1][6:] == ["-Action", "tune", "-TestSet", "auto", "-Device",
                                     "opencl:Intel(R) UHD Graphics 630"]
    panel.finish_action(0)
    assert panel.device_combo.currentData() == "opencl:Intel(R) UHD Graphics 630"  # the choice survives the refill
    panel.policy_combo.setCurrentIndex(panel.policy_combo.findData("cpu"))
    assert panel.run_action("select") and panel.spawned[-1][6:] == ["-Action", "select", "-Policy", "cpu"]
    assert len(panel.answers) == 2


def test_an_older_server_and_a_stale_measurement_are_named(panel):
    events = [{"event": "starting", "at": _stamp(60)},
              {key: value for key, value in {**READY, "at": _stamp(50)}.items()
               if key not in ("template_device", "template_note", "priority")}]
    (panel.base / "logs" / "server.log").write_text("".join(json.dumps(each) + "\n" for each in events),
                                                    encoding="utf-8")
    panel.refresh()
    assert "процессор" in _text(panel, "template") and panel.load_table.rowCount() == 0
    assert panel.run_action("hardware")
    panel.feed_output(json.dumps({"policy": "auto", "devices": [], "uses": "cpu", "reason": "run tune",
                                  "benchmark": {"created": "2026-12-01T00:00:00+00:00", "selected": None,
                                                "set": {"kind": "builtin"}, "current": False}}))
    panel.finish_action(0)
    assert "повторите замер" in panel.selection_label.text()


def test_without_the_service_or_its_script_the_actions_are_off(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(control, "service_script", lambda: tmp_path / "recognition_server_service.ps1")
    absent = RecognitionServerPanel(read_facts=lambda: control.read_facts(tmp_path / "none", now=NOW))
    qtbot.addWidget(absent)
    assert "не установлена" in _text(absent, "state") and "-Action install" in absent.output_label.text()
    assert not any(button.isEnabled() for button in absent.findChildren(QPushButton)
                   if button is not absent.log_button) and not absent.log_button.isEnabled()
    base = _running(tmp_path)
    monkeypatch.setattr(control, "service_script", lambda: None)
    packaged = RecognitionServerPanel(read_facts=lambda: control.read_facts(base, now=NOW))
    qtbot.addWidget(packaged)
    assert _text(packaged, "state") == "Работает." and not packaged.restart_button.isEnabled()
    assert "рабочей копии" in packaged.output_label.text()
    assert not packaged.run_action("restart") and not packaged.busy()


def test_monitoring_is_opt_in_and_stops_when_hidden_or_minimized(panel, monkeypatch, qtbot):
    samples = []
    monkeypatch.setattr(control, "request_snapshot", lambda pid: samples.append(pid) or True)
    panel.show()
    assert not panel.auto_refresh.isChecked() and not panel._timer.isActive()
    assert not panel.spawned and not samples
    assert panel.output.isHidden()
    panel.output.appendPlainText("test")
    assert panel.output.isVisible()
    panel.output.clear()
    assert panel.output.isHidden()
    panel.snapshot_button.click()
    assert samples == [os.getpid()] and not panel._timer.isActive()
    panel._readback.stop()
    panel.auto_refresh.click()
    assert panel._timer.isActive() and len(samples) == 2
    panel.showMinimized()
    qtbot.waitUntil(lambda: not panel._timer.isActive())
    panel.showNormal()
    qtbot.waitUntil(panel._timer.isActive)
    panel.auto_refresh.click()
    assert not panel._timer.isActive() and not panel._readback.isActive()
    panel.auto_refresh.click()
    panel.hide()
    assert not panel._timer.isActive() and not panel._readback.isActive()
    panel.show()
    assert not panel._timer.isActive()


def test_monitor_separates_busy_jobs_waiters_and_recent_stalls(panel):
    def job(pid):
        return dict(client="127.0.0.1", client_pid=pid, session="a" * 32, request_id=f"req-{pid}",
                    job=0, subject="3490", jobs=1, elapsed_ms=315)

    row = dict(server_pid=os.getpid(), workers=2, busy=[dict(job(100), thread=7, client_workers=1)],
               pending_requests=1, pending_jobs=1, template_compute=dict(
                   device="opencl:test", device_maps=34, processor_maps=72))
    with (panel.base / "logs" / "server.log").open("a", encoding="utf-8") as log:
        for record in (dict(row, event="cv_wait", waiting=job(201), waiting_ms=261.2),
                       dict(row, event="cv_snapshot", waiting_clients=[job(201)]),
                       dict(row, event="cv_snapshot", server_pid=DEAD_PID)):
            log.write(json.dumps(dict(record, at=_stamp(1))) + "\n")

    panel.refresh()
    assert panel.worker_table.rowCount() == 2 and panel.worker_table.item(0, 0).text() == "7"
    assert panel.worker_table.item(1, 2).text() == "req-201"
    assert "1/2" in panel.utilization.text() and "OpenCL 34" in panel.utilization.text()
    assert all(value in panel.stalls.text() for value in ("100", "201", "261"))
    assert [r["event"] for r in panel._facts.events] == ["starting", "ready"]
    assert _text(panel, "served") == "5"


@pytest.mark.skipif(os.name != "nt", reason="Windows standalone service")
def test_local_event_produces_a_snapshot_only_on_request():
    from threading import Event

    wake = Event()
    stop = control.listen_for_snapshots(wake.set)
    try:
        assert not wake.wait(0.06)
        assert control.request_snapshot(os.getpid()) and wake.wait(1)
        wake.clear()
        assert not wake.wait(0.06)
    finally:
        stop()
    assert not control.request_snapshot(os.getpid())


# --- the ways to the panel -------------------------------------------------------------------

@pytest.fixture
def opened(monkeypatch):
    calls = []
    monkeypatch.setattr(recognition_server_panel, "open_recognition_server_panel", lambda: calls.append("panel"))
    return calls


def test_the_program_keeps_one_panel(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(control, "read_facts", lambda *args, **kwargs: control.ServerFacts("not_installed"))
    monkeypatch.setattr(recognition_server_panel, "_panel", None)
    first = recognition_server_panel.open_recognition_server_panel()
    qtbot.addWidget(first)
    assert recognition_server_panel.open_recognition_server_panel() is first and first.isVisible()
    first.close()


def test_the_server_tab_opens_the_panel(qtbot, opened):
    from gui.ocr_server_settings import OCRServerSettings
    from tests.test_ocr_server_settings import _Store

    tab = OCRServerSettings(store_factory=lambda: _Store())
    qtbot.addWidget(tab)
    assert tab.server_panel_button.text() == "Панель управления сервером…"
    tab.server_panel_button.click()
    assert opened == ["panel"]


def test_the_runtime_window_opens_the_panel(qt_application, opened):
    from runtime.workbench import RuntimeCatalogContext, RuntimeTargetCatalog
    from runtime.workbench.controller import RunInspectionController
    from runtime.workbench.ui import RunInspectionWindow

    del qt_application
    controller = RunInspectionController(RuntimeTargetCatalog(()), RuntimeCatalogContext(program_mode="general"))
    window = RunInspectionWindow(controller)
    try:
        button = window.findChild(QPushButton, "runtimeWorkbenchOpenRecognitionServer")
        assert button.text() == "Сервер распознавания"
        button.click()
        assert opened == ["panel"]
    finally:
        window.close()
        controller.close()


def test_the_tray_offers_the_panel_as_a_quick_action(opened):
    from types import SimpleNamespace

    from gui.tray_preferences import QUICK_ACTION_IDS
    from screen_selector.tray import routes
    from screen_selector.tray.menu import describe_menu, quick_action_labels

    assert "recognition" in QUICK_ACTION_IDS and quick_action_labels()["recognition"] == "Сервер распознавания"
    entries = describe_menu({"tray.menu_profile": "extended", "tray.quick_actions": ["recognition"]},
                            {"routes": routes.route_availability()})
    assert any(entry.command == "quick.recognition" and entry.enabled for entry in entries)
    routes.open_quick_route(SimpleNamespace(route_status=routes.route_availability()), "recognition")
    assert opened == ["panel"]


def test_quiet_service_hides_missing_statistics(panel):
    panel._facts.ready["diagnostics"] = False
    panel._render()
    assert not panel.snapshot_button.isEnabled() and not panel.auto_refresh.isEnabled()
    assert panel.load_group.isHidden() and _text(panel, "served") == "—"
    assert "-Diagnostics" in panel.utilization.text()
