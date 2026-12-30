"""Capture UI contracts. This file never claims Windows visual qualification."""
from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt

from screen_selector.capture.ui.capture_source_panel import CaptureSourcePanel
from screen_selector.capture.domain.media_source_history import MediaSourceHistoryStore
from application_test_lab.journeys.capture_live import CaptureLiveExecution, capture_live
from application_test_lab.journeys.base import PrerequisiteUnavailable
from application_test_lab.journeys.registry import create
from application_test_lab.plans import RunPlan


def test_live_controls_have_real_camera_data_and_cancel_start(qtbot, monkeypatch, tmp_path):
    from screen_selector.capture.ui import capture_source_panel
    monkeypatch.setattr(capture_source_panel, "MediaSourceHistoryStore", lambda: MediaSourceHistoryStore(tmp_path / "history.json"))
    panel = CaptureSourcePanel()
    qtbot.addWidget(panel)
    combo = panel.source_type_combo
    index = combo.findData("camera")
    assert index >= 0
    combo.setCurrentIndex(index)
    panel.show()
    panel.set_stream_state("starting")
    assert not panel.start_stream_btn.isEnabled() and panel.stop_stream_btn.isEnabled()
    assert "Стоп" in panel.source_status_label.text()
    with qtbot.waitSignal(panel.stop_stream_requested):
        qtbot.mouseClick(panel.stop_stream_btn, Qt.MouseButton.LeftButton)
    panel.set_stream_state("stopping")
    assert not panel.start_stream_btn.isEnabled() and not panel.stop_stream_btn.isEnabled()
    panel.retranslate_ui()
    assert "Остановка" in panel.source_status_label.text()
    panel.set_stream_state("shutdown_blocked")
    assert not panel.start_stream_btn.isEnabled() and not panel.stop_stream_btn.isEnabled()
    assert "не подтверждено" in panel.source_status_label.text()
    panel.set_stream_state("stopped")
    assert panel.start_stream_btn.isEnabled() and not panel.stop_stream_btn.isEnabled()


def test_finite_journey_has_no_invoke_or_external_source_parameter(qapp, tmp_path):
    plan = RunPlan(("capture.live-source",)).validated()
    assert plan.parameters["capture.live-source"] == {"step_delay_ms": 80, "screenshots": True}
    ex = create("capture.live-source", SimpleNamespace(workspace_root=tmp_path), plan.parameters["capture.live-source"], None)
    assert isinstance(ex, CaptureLiveExecution) and not ex.prepare_scene
    ex.deleteLater()
    with pytest.raises(ValueError, match="Unknown parameters"):
        RunPlan(("capture.live-source",), {"capture.live-source": {"url": "anything"}}).validated()


def test_offscreen_is_not_live_acceptance(qapp):
    assert qapp.platformName() == "offscreen"
    with pytest.raises(PrerequisiteUnavailable, match="Windows"):
        next(capture_live(SimpleNamespace()))


def test_worker_dispatch_is_before_gui_bootstrap_and_command_is_finite():
    from screen_selector.capture.application.live_process import worker_command
    command = worker_command()
    assert command[-1] == "screen_selector.capture.application.live_worker"
    source = Path(__file__).parents[1] / "runtime" / "startup" / "workers.py"
    tree = next(node for node in ast.parse(source.read_text("utf-8")).body
                if isinstance(node, ast.FunctionDef) and node.name == "run_isolated_worker")
    branches = [node for node in tree.body if isinstance(node, ast.If)
                and "--internal-live-capture-worker" in ast.unparse(node.test)]
    assert len(branches) == 1
    imports = [node.module for node in ast.walk(branches[0]) if isinstance(node, ast.ImportFrom)]
    assert imports == ["screen_selector.capture.application.live_worker"]
    assert any(isinstance(node, ast.Raise) for node in ast.walk(branches[0]))
