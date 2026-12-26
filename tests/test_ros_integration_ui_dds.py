"""Opt-in component qualification of the real Qt panel and actual ROS/DDS.

Set SCREPH_ROS_UI_DDS_PYTHON to the absolute external ROS Python executable.
Ordinary pytest skips the live test without importing or starting ROS.
Artifacts go to .tmp/ros2/ui-qualification/<unique run>/ by default; override
the parent directory with SCREPH_ROS_UI_DDS_OUTPUT if required.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from uuid import uuid4

import pytest


def test_diagnostic_tail_keeps_native_text_and_complete_characters():
    from ros_integration.qualification.runner import diagnostic_tail

    text = f"{Path.home()}/project/Модель.py\nparser: token=identifier\n"
    assert diagnostic_tail(text) == text
    result = diagnostic_tail("я" * 10000 + "!")
    assert result == "я" * 8191 + "!"


@pytest.mark.skipif(
    not os.environ.get("SCREPH_ROS_UI_DDS_PYTHON"),
    reason="Opt-in actual ROS/DDS Qt qualification requires SCREPH_ROS_UI_DDS_PYTHON",
)
def test_real_panel_preview_explicit_cv_stop_and_reconnect(qtbot, monkeypatch):
    # Keep all ROS SDK imports in the external peer/bridge interpreters.
    import numpy as np
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtGui import QFont, QFontDatabase

    from ros_integration.adapters.cv import evaluate_frame, saved_project_sha256
    from ros_integration.frames import RosFrame
    from ros_integration.qualification.fixture import (
        SUBJECT_ID, SUBJECT_UUID, create_saved_project, expected_pixels, read_authored_pixels,
    )
    from ros_integration.qualification.runner import Peer, diagnostic_tail
    from ros_integration.service import RosIntegrationService
    from ros_integration.ui.dialog import RosIntegrationDialog

    ros_python = Path(os.environ["SCREPH_ROS_UI_DDS_PYTHON"])
    assert ros_python.is_absolute() and ros_python.is_file(), "Select an existing absolute ROS Python"
    root = Path(__file__).resolve().parents[1]
    parent = Path(os.environ.get("SCREPH_ROS_UI_DDS_OUTPUT", root / ".tmp/ros2/ui-qualification"))
    output = parent / ("run-" + uuid4().hex)
    output.mkdir(parents=True, exist_ok=False)
    project = create_saved_project(output / "fixture")
    project_bytes = project.read_bytes()
    project_sha = saved_project_sha256(project)
    prefix = "/screph_ui_" + uuid4().hex[:12]
    domain = 174
    monkeypatch.setenv("ROS_DOMAIN_ID", str(domain))
    monkeypatch.setenv("ROS_LOCALHOST_ONLY", "1")
    monkeypatch.setenv("ROS_AUTOMATIC_DISCOVERY_RANGE", "LOCALHOST")
    monkeypatch.setenv("ROS_STATIC_PEERS", "")
    monkeypatch.setenv("RMW_IMPLEMENTATION", "rmw_fastrtps_cpp")
    evidence = {"schema": "screph.ros.qt-dds-qualification.v1", "status": "running",
                "scope": "Production Qt ROS component and real DDS; not full application or packaged build",
                "domain_id": domain, "topic_prefix": prefix, "project_sha256": project_sha,
                "stages": [], "screenshots": [], "bridge_processes": []}
    service = RosIntegrationService(None)
    peer = None
    dialog = None
    processes = []

    def checkpoint(name):
        evidence["stage"] = name
        evidence["stages"].append(name)

    def click(button):
        assert button.isEnabled(), button.objectName() + " is disabled"
        qtbot.mouseClick(button, Qt.MouseButton.LeftButton)

    def idle():
        qtbot.waitUntil(lambda: not dialog.jobs.is_running, timeout=20000)

    def screenshot(name):
        filename = name + ".png"
        assert dialog.grab().save(str(output / filename))
        evidence["screenshots"].append(filename)

    def topics():
        return {dialog.graph.topLevelItem(index).text(0): dialog.graph.topLevelItem(index)
                for index in range(dialog.graph.topLevelItemCount())}

    def connect():
        click(dialog.connect_button)
        qtbot.waitUntil(lambda: dialog._connected and not dialog.jobs.is_running, timeout=25000)
        assert service.connected
        process = service._client._process
        assert process.poll() is None
        processes.append(process)
        assert dialog.graph.topLevelItemCount() > 0, "Connect must automatically load the ROS graph"

    def stop():
        click(dialog.stop_button)
        qtbot.waitUntil(lambda: service.cleanup_complete and not dialog.jobs.is_running, timeout=20000)
        assert not dialog.evaluate_checkbox.isChecked()
        assert not dialog._live and not dialog._connected
        assert not dialog.poll_timer.isActive()
        assert not service.live and not service.connected
        assert processes[-1].poll() == 0, "Owned bridge must finish gracefully"

    def drain_panel(owned):
        owned.cleanup()
        qtbot.waitUntil(lambda: owned.cleanup_complete, timeout=20000)

    try:
        checkpoint("peer_start")
        peer = Peer(ros_python, prefix, "reliable", 15)
        ready = peer.find(lambda event: event.get("event") == "ready")
        assert ready and ready["rmw"] == "rmw_fastrtps_cpp"
        evidence["ros_environment"] = ready
        expected_header = peer.command("frame", encoding="rgb8", sequence=71)["header"]
        reference = RosFrame(expected_pixels("rgb8"), expected_header, {})
        baseline = evaluate_frame(project, SUBJECT_UUID, reference, expected_sha256=project_sha)
        source_baseline = evaluate_frame(project, SUBJECT_UUID,
                                        RosFrame(read_authored_pixels(project), expected_header, {}),
                                        expected_sha256=project_sha)
        assert baseline["observation"]["source_regions"]
        assert not source_baseline["observation"]["source_regions"]
        evidence["saved_source_contrast"] = {"saved_source_regions": 0,
                                             "live_regions": len(baseline["observation"]["source_regions"])}

        checkpoint("configure_panel")
        dialog = RosIntegrationDialog(settings_manager=None, service=service)
        qtbot.addWidget(dialog, before_close_func=drain_panel)
        font_path = Path("C:/Windows/Fonts/segoeui.ttf")
        if font_path.exists():
            assert QFontDatabase.addApplicationFont(str(font_path)) >= 0
            dialog.setFont(QFont("Segoe UI", 9))
        dialog.show()
        qtbot.waitExposed(dialog)
        dialog.mode.setCurrentIndex(dialog.mode.findData("live"))
        dialog.python.setText(str(ros_python))
        dialog.project_path.setText(str(project))
        click(dialog.subject_refresh)
        idle()
        assert dialog.draft_config().subject_id == SUBJECT_ID
        assert not dialog.domain.isVisible(), "Advanced settings should start collapsed"
        click(dialog.advanced_button)
        assert dialog.domain.isVisible()
        dialog.domain.setValue(domain)
        dialog.qos.setCurrentIndex(dialog.qos.findData("reliable"))
        dialog.input_topic.setText(prefix + "/input")
        dialog.image_topic.setText(prefix + "/image")
        dialog.result_topic.setText(prefix + "/result")
        click(dialog.advanced_button)
        assert dialog._dirty()

        checkpoint("connect_and_automatic_graph")
        connect()
        assert not dialog._dirty(), "Connect must apply the edited settings"
        # Discovery is asynchronous. If the initial graph precedes peer discovery,
        # exercise the panel's ordinary Refresh action, without touching the model.
        for _ in range(10):
            if prefix + "/input" in topics() and prefix + "/result" in topics():
                break
            qtbot.wait(150)
            click(dialog.graph_button)
            idle()
        items = topics()
        assert prefix + "/input" in items and prefix + "/result" in items
        for name, enabled in ((prefix + "/result", False), (prefix + "/input", True)):
            item = items[name]
            qtbot.mouseClick(dialog.graph.viewport(), Qt.MouseButton.LeftButton,
                             pos=dialog.graph.visualItemRect(item).center())
            assert dialog.topic_button.isEnabled() is enabled
        click(dialog.topic_button)
        assert dialog.input_topic.text() == prefix + "/input"
        screenshot("connected-graph")

        checkpoint("snapshot")
        click(dialog.snapshot_button)
        qtbot.waitUntil(lambda: dialog._frame is not None and not dialog.jobs.is_running, timeout=15000)
        assert dialog._frame.header == expected_header
        assert np.array_equal(dialog._frame.image, reference.image)
        assert dialog.preview.pixmap() is not None
        assert peer.command("stats")["counts"]["result"] == 0
        screenshot("snapshot")

        checkpoint("preview_without_cv")
        assert not dialog.evaluate_checkbox.isChecked()
        click(dialog.start_button)
        qtbot.waitUntil(lambda: dialog._live and dialog._received >= 5, timeout=15000)
        assert service._project_sha256 is None, "Preview must not pin or execute saved CV"
        preview_counts = peer.command("stats")["counts"]
        assert preview_counts["result"] == 0 and preview_counts["image"] == 0
        evidence["preview_only"] = {"frames": dialog._received, "dds_counts": preview_counts}
        screenshot("preview-without-cv")

        checkpoint("explicit_cv_publication")
        assert dialog.evaluate_checkbox.isEnabled()
        # A QCheckBox hit target is its indicator/text, not the unused right
        # half of its layout allocation. Click the visible indicator itself.
        qtbot.mouseClick(dialog.evaluate_checkbox, Qt.MouseButton.LeftButton,
                         pos=QPoint(8, dialog.evaluate_checkbox.height() // 2))
        assert dialog.evaluate_checkbox.isChecked()
        receipts = []

        def received_result():
            event = peer.find(lambda event: event.get("event") == "result", timeout=0.001)
            if event is not None:
                receipts.append(event)
            return bool(receipts) and dialog._published >= 1

        qtbot.waitUntil(received_result, timeout=25000)
        assert receipts[0]["value"] == baseline
        assert service._project_sha256 == project_sha
        assert dialog.evaluate_checkbox.isChecked()
        assert project.read_bytes() == project_bytes
        evidence["dds_result_exact_baseline_equal"] = True
        evidence["published_results"] = dialog._published
        (output / "dds-result.json").write_text(json.dumps(receipts[0]["value"], indent=2) + "\n", encoding="utf-8")
        screenshot("cv-published")

        checkpoint("stop")
        stop()
        screenshot("stopped")
        # Allow pre-Stop DDS sends to drain, then measure a bounded quiet window.
        qtbot.wait(300)
        stopped_count = peer.command("stats")["counts"]["result"]
        qtbot.wait(500)
        assert peer.command("stats")["counts"]["result"] == stopped_count
        evidence["stop_result_count"] = stopped_count

        checkpoint("reconnect_preview_without_accidental_cv")
        connect()
        assert not dialog.evaluate_checkbox.isChecked()
        click(dialog.start_button)
        qtbot.waitUntil(lambda: dialog._live and dialog._received >= 6, timeout=15000)
        assert dialog._published == 0
        assert service._project_sha256 is None
        assert peer.command("stats")["counts"]["result"] == stopped_count
        evidence["reconnected_preview_frames"] = dialog._received
        screenshot("reconnected-preview")
        stop()
        checkpoint("complete")
        evidence["status"] = "passed"
    finally:
        try:
            if dialog is not None:
                evidence["final_panel_state"] = {
                    "status_text": dialog.status_label.text(), "live": dialog._live,
                    "connected": dialog._connected, "cv_checked": dialog.evaluate_checkbox.isChecked(),
                    "received": dialog._received, "published": dialog._published,
                }
                if evidence["status"] != "passed":
                    screenshot("failure")
                drain_panel(dialog)
        finally:
            # A failed panel assertion/cleanup must not abandon its DDS peer.
            try:
                service.disconnect()
            finally:
                if peer is not None:
                    peer.close()
                    evidence["peer_exit_code"] = peer.process.returncode
                    evidence["peer_stderr_tail"] = diagnostic_tail(peer.stderr_tail)
        evidence["bridge_processes"] = [{"pid": process.pid, "exit_code": process.poll()}
                                         for process in processes]
        evidence["cleanup_complete"] = service.cleanup_complete
        if evidence["status"] != "passed":
            evidence["status"] = "failed"
        (output / "evidence.json").write_text(json.dumps(evidence, indent=2, ensure_ascii=False) + "\n",
                                              encoding="utf-8")
        print("ROS Qt DDS evidence:", output / "evidence.json")
