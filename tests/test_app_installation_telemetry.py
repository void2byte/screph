from __future__ import annotations

import threading
import pytest
from PySide6.QtCore import QTimer

from gui.app import Application
from runtime.qt_jobs import QtJobController
from utils.installation_telemetry import HEARTBEAT_INTERVAL_MS


pytestmark = pytest.mark.usefixtures("qt_application")


def _controller():
    controller = Application.__new__(Application)
    controller._shutdown_started = False
    controller._installation_telemetry_jobs = QtJobController()
    controller._installation_telemetry_timer = QTimer()
    controller._installation_telemetry_timer.setInterval(HEARTBEAT_INTERVAL_MS)
    return controller


def test_start_and_heartbeat_are_background_jobs_independent_of_update_schedule(monkeypatch, qtbot):
    controller = _controller()
    calls = []
    gui_thread = threading.get_ident()
    monkeypatch.setattr("gui.app.client_telemetry_enabled", lambda: True)
    monkeypatch.setattr("gui.app.report_client_event", lambda event: calls.append((event, threading.get_ident())))
    try:
        controller._start_installation_telemetry()
        qtbot.waitUntil(lambda: not controller._installation_telemetry_jobs.is_running)
        assert controller._installation_telemetry_timer.isActive()
        assert controller._installation_telemetry_timer.interval() == 300_000
        controller._send_installation_heartbeat()
        qtbot.waitUntil(lambda: not controller._installation_telemetry_jobs.is_running)
        assert [event for event, _ in calls] == ["client_started", "client_heartbeat"]
        assert all(thread_id != gui_thread for _, thread_id in calls)
    finally:
        controller._installation_telemetry_timer.stop()
        controller._installation_telemetry_jobs.shutdown()


def test_busy_job_drops_extra_observation_and_shutdown_never_sends_final_network(monkeypatch, qtbot):
    controller = _controller()
    entered, release = threading.Event(), threading.Event()
    calls = []

    def send(event):
        calls.append(event)
        entered.set()
        release.wait(timeout=3)

    monkeypatch.setattr("gui.app.report_client_event", send)
    monkeypatch.setattr("gui.app.cleanup_translation_manager", lambda: None)
    controller.main_window = controller.tray_app = controller._documentation_refresh_service = None
    controller.voice_session_runtime = controller.agent_control = None
    try:
        controller._dispatch_installation_observation("client_started")
        assert entered.wait(timeout=2)
        controller._send_installation_heartbeat()
        controller._finalize_shutdown()
        assert controller._shutdown_started
        assert not controller._installation_telemetry_timer.isActive()
        controller._send_installation_heartbeat()
    finally:
        release.set()
        controller._installation_telemetry_jobs.shutdown()
        qtbot.waitUntil(lambda: not controller._installation_telemetry_jobs.is_running)
    assert calls == ["client_started"]
