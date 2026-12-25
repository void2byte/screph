from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from application_test_lab.demonstrations import DEMONSTRATIONS
from application_test_lab.model_budget import ModelLimits
from application_test_lab.window import ApplicationTestLabWindow


def test_demonstrations_panel_builds_selected_plan_with_visible_options(qtbot, monkeypatch, tmp_path):
    window = ApplicationTestLabWindow(session_root=tmp_path)
    qtbot.addWidget(window)
    window.show()
    panel = window.demonstrations

    assert window.tabs.tabText(window.tabs.indexOf(panel)) == "Демонстрации"
    assert panel.list.count() == len(DEMONSTRATIONS)
    assert panel.current_id() == "demo.program-overview"
    assert not panel.show_hints.isChecked()
    assert panel.narration_enabled.isChecked()
    assert not panel.debug_capture_actions.isChecked()
    assert not panel.intro_seconds.isEnabled()
    panel.narration_enabled.setChecked(False)
    assert not panel.intro_seconds.isEnabled()
    panel.show_hints.setChecked(True)
    assert panel.intro_seconds.isEnabled()
    panel.show_hints.setChecked(False)
    assert not panel.intro_seconds.isEnabled()
    panel.narration_enabled.setChecked(True)
    assert "квоту аккаунта" in panel.external_notice.text()
    assert panel.scroll.widgetResizable()

    panel.list.setCurrentRow(next(i for i, demo in enumerate(DEMONSTRATIONS) if demo.scenario_id == "demo.canvas-project"))
    panel.speed_percent.setValue(125)
    panel.action_pause_percent.setValue(150)
    panel.intro_seconds.setValue(9)
    panel.video_fps.setCurrentIndex(panel.video_fps.findData("30"))
    panel.narration_enabled.setChecked(False)
    panel.reduced_motion.setChecked(True)
    panel.record_video.setChecked(False)
    panel.debug_capture_actions.setChecked(True)
    panel.runtime_path.setText(sys.executable)
    plans = []
    panel.plan_requested.connect(plans.append)
    monkeypatch.setattr(window.controller, "run", lambda _plan: None)
    qtbot.mouseClick(panel.run_selected, Qt.MouseButton.LeftButton)

    assert len(plans) == 1
    plan = plans[0]
    assert plan.scenario_ids == ("demo.canvas-project",)
    assert plan.parameters["demo.canvas-project"].items() >= {
        "show_hints": False,
        "narration_enabled": False,
        "speed_percent": 125,
        "action_pause_percent": 150,
        "intro_seconds": 9,
        "video_fps": "30",
        "reduced_motion": True,
        "video": False,
        "debug_capture_actions": True,
        "script_runtime_path": sys.executable,
    }.items()
    window.close()


def test_demonstrations_run_all_uses_controller_and_current_model_limits(qtbot, monkeypatch, tmp_path):
    window = ApplicationTestLabWindow(session_root=tmp_path)
    qtbot.addWidget(window)
    window.show()
    observed = []
    monkeypatch.setattr(window.controller, "run", observed.append)
    limits = ModelLimits(total_tokens=123, output_tokens=45, requests=4, request_seconds=30, audio_seconds=10)
    window.options.model_limits.load(limits)

    qtbot.mouseClick(window.demonstrations.run_all, Qt.MouseButton.LeftButton)

    assert len(observed) == 1
    plan = observed[0]
    assert plan.scenario_ids == tuple(item.scenario_id for item in DEMONSTRATIONS)
    assert plan.model_limits == limits
    assert plan.parameters["agent.annotation-demo.external"]["record_video"] is True
    assert plan.scenario_ids[:3] == (
        "demo.program-overview", "demo.setup-models-accounts", "demo.context-feedback",
    )
    assert plan.scenario_ids.index("demo.canvas-project") < plan.scenario_ids.index("demo.guided-tour")
    assert "demo.code-workspace" not in plan.scenario_ids

    window.controller._plan_active = True
    window._sync_controls()
    assert not window.demonstrations.run_selected.isEnabled()
    assert not window.demonstrations.run_all.isEnabled()
    assert not window.demonstrations.record_video.isEnabled()
    assert window.cancel_button.isEnabled()
    window.close()


def test_window_keeps_video_export_owned_until_it_finishes(qtbot, tmp_path):
    window = ApplicationTestLabWindow(session_root=tmp_path)
    qtbot.addWidget(window)
    window.show()
    window.video_exports._active = tmp_path

    assert not window.close()
    assert window.isVisible()
    assert "ждёт завершения" in window.demonstrations.export_status.text()

    window.video_exports._active = None
    window.close()


def test_code_demonstration_uses_selected_snapshot_without_canvas_rerun(qtbot):
    from application_test_lab.ui.demonstrations_panel import DemonstrationsPanel
    panel = DemonstrationsPanel()
    qtbot.addWidget(panel)
    from application_test_lab.demonstrations import DEMONSTRATIONS
    panel.list.setCurrentRow(next(i for i, demo in enumerate(DEMONSTRATIONS)
                                 if demo.scenario_id == 'demo.project-code'))
    panel.project_path.setText('C:/saved canvas/manifest.json')
    plans = []
    panel.plan_requested.connect(plans.append)
    panel.run_selected.click()
    assert plans[0].scenario_ids == ('demo.project-code',)
    assert plans[0].parameters['demo.project-code']['saved_project_path'] == 'C:/saved canvas/manifest.json'


def test_demonstration_recordings_keep_each_export_path_and_partial_video(qtbot, tmp_path, monkeypatch):
    from PySide6.QtGui import QDesktopServices

    window = ApplicationTestLabWindow(session_root=tmp_path)
    qtbot.addWidget(window)
    window.show()
    recordings = window.demonstrations.recordings
    window.demonstrations.set_recording_root(tmp_path)
    assert recordings.recordings_root.text() == str(tmp_path.resolve())
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    (first / "tour-report.json").write_text('{"chapter": "canvas_project"}', encoding="utf-8")
    (second / "tour-report.json").write_text('{"chapter": "video_import"}', encoding="utf-8")
    partial = second / "tour.partial.mp4"
    partial.write_bytes(b"partial")
    finished = first / "tour.mp4"
    finished.write_bytes(b"mp4")

    window.demonstrations.set_export_status("queued", str(first))
    window.demonstrations.set_export_status("running", str(first))
    window.demonstrations.set_export_status("failed", str(second), "FFmpeg exited 1")
    window.demonstrations.set_export_status("passed", str(finished))

    assert recordings.list.topLevelItemCount() == 2
    assert recordings.list.topLevelItem(0).text(0) == "Создание проекта на Canvas"
    assert recordings.list.topLevelItem(0).text(1) == "MP4 готов"
    from PySide6.QtCore import QCoreApplication
    video_demo = next(item for item in DEMONSTRATIONS if item.scenario_id == "demo.video-import")
    assert recordings.list.topLevelItem(1).text(0) == QCoreApplication.translate(
        "ApplicationTestLabCatalog", video_demo.title,
    )
    assert recordings.list.topLevelItem(1).text(1) == "Ошибка экспорта"
    recordings.list.setCurrentItem(recordings.list.topLevelItem(1))
    window.demonstrations.set_export_status("already_exported", str(finished))
    assert recordings.recording_path.text() == str(second)
    assert recordings.video_path.text() == str(partial)
    assert recordings.open_video.isEnabled()
    recordings.copy_video.click()
    assert QApplication.clipboard().text() == str(partial)
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile()))
    recordings.open_video.click()
    assert len(opened) == 1 and Path(opened[0]).resolve() == partial.resolve()
    assert "FFmpeg exited 1" in recordings.detail.text()
    assert "Частичная запись" in recordings.detail.text()
    assert "Ошибка сценария" in recordings.explanation.text()
    window.close()


def test_partial_mp4_is_never_presented_as_a_complete_export(qtbot, tmp_path):
    window = ApplicationTestLabWindow(session_root=tmp_path)
    qtbot.addWidget(window)
    window.show()
    root = tmp_path / "partial"
    root.mkdir()
    partial = root / "tour.partial.mp4"
    partial.write_bytes(b"partial")

    window.demonstrations.set_export_status("passed", str(partial), "Видео записано после сбоя сценария")

    recordings = window.demonstrations.recordings
    item = recordings.list.topLevelItem(0)
    assert item.text(1) == "Частичная запись готова"
    assert "не подтверждает успешное завершение сценария" in recordings.detail.text()
    assert "MP4 готов" not in recordings.detail.text()
    window.close()


def test_pristine_route_defaults_and_explicit_presentation_override(qtbot):
    from application_test_lab.ui.demonstrations_panel import DemonstrationsPanel
    panel = DemonstrationsPanel()
    qtbot.addWidget(panel)
    panel.show()
    plans = []
    panel.plan_requested.connect(plans.append)
    skill_row = next(i for i, demo in enumerate(DEMONSTRATIONS) if demo.scenario_id == "demo.agent-skills")
    panel.list.setCurrentRow(skill_row)
    assert not panel.show_hints.isChecked() and panel.narration_enabled.isChecked()
    assert not panel.intro_seconds.isEnabled()
    assert "narration_enabled" not in panel._options() and "show_hints" not in panel._options()
    panel.retranslate_ui()
    panel.run_selected.click()
    assert plans[-1].parameters["demo.agent-skills"]["narration_enabled"] is True
    assert plans[-1].parameters["demo.agent-skills"]["show_hints"] is False
    panel.run_all.click()
    assert plans[-1].parameters["demo.agent-skills"]["narration_enabled"] is True
    assert plans[-1].parameters["demo.program-overview"]["narration_enabled"] is True
    assert plans[-1].parameters["demo.program-overview"]["show_hints"] is False

    panel.scroll.ensureWidgetVisible(panel.narration_enabled)
    panel.narration_enabled.setFocus()
    qtbot.keyClick(panel.narration_enabled, Qt.Key.Key_Space)
    panel.show_hints.setChecked(True)
    assert panel._options()["narration_enabled"] is False
    panel.list.setCurrentRow(0)
    panel.retranslate_ui()
    assert not panel.narration_enabled.isChecked() and panel.show_hints.isChecked()
    panel.list.setCurrentRow(skill_row)
    panel.run_selected.click()
    assert plans[-1].parameters["demo.agent-skills"]["narration_enabled"] is False
    panel.run_all.click()
    assert all(not options["narration_enabled"] and options["show_hints"]
               for options in plans[-1].parameters.values())
