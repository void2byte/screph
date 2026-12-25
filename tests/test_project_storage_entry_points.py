"""The capture tab icon and the timeline settings link open the project storage page."""

from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QHBoxLayout, QWidget

from screen_selector.capture.settings.capture_strategy_settings import ActionTimelineSettingsWidget
from screen_selector.capture.ui.capture_timeline_record_bar import CaptureTimelineRecordBar


@pytest.fixture(autouse=True)
def machine(tmp_path, monkeypatch):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "config"))


def test_capture_frame_actions_carry_a_compact_storage_button(qtbot, monkeypatch):
    from screen_selector.capture.ui.ui_components_manager import UIComponentsManager
    from screen_selector.cv.timeline.integration import TimelineImplementationFactory

    owner = QWidget()
    qtbot.addWidget(owner)
    bar = CaptureTimelineRecordBar(owner)
    adapter = SimpleNamespace(widget=lambda: bar, bind=lambda: None, unbind=lambda: None, cleanup=lambda: None)
    monkeypatch.setattr(TimelineImplementationFactory, "create_capture_timeline", lambda *args: adapter)
    translator = SimpleNamespace(register_widget=lambda _: None, translate=lambda text: text)
    manager = UIComponentsManager(owner, translator)
    manager.setup_ui(QHBoxLayout(owner))
    manager.retranslate_ui()
    button = manager.storage_settings_btn
    assert button.objectName() == "captureProjectStorageButton"
    assert button.accessibleName() == "Хранилище проектов"
    assert button.toolTip() and button.text() == ""
    assert manager.frame_actions.isAncestorOf(button)
    calls = []
    manager.storage_settings_clicked.connect(lambda: calls.append("storage"))
    button.click()
    assert calls == ["storage"]


def test_timeline_settings_link_requests_the_storage_page(qtbot):
    form = ActionTimelineSettingsWidget()
    qtbot.addWidget(form)
    link = form.storage_settings_button
    assert link.objectName() == "timelineProjectStorageLink" and link.text() and link.toolTip()
    with qtbot.waitSignal(form.storage_settings_requested, timeout=1000):
        link.click()


def test_selector_routes_storage_to_the_main_settings_window():
    from screen_selector.selector.main_window import MainWindow

    calls = []
    window = SimpleNamespace(on_related_settings_requested_callback=calls.append)
    MainWindow.open_related_settings(window, "storage")
    assert calls == ["storage"]


def test_tray_scheduler_runs_due_enabled_projects_once(monkeypatch, tmp_path):
    import json
    import screph_storage
    from screen_selector.tray import project_storage_scheduler as scheduler_module

    project = tmp_path / "config/projects/bot"
    (project / ".local/runs").mkdir(parents=True)
    (project / "screph-storage.json").write_text(json.dumps(dict(
        schema="screph.project-storage.v1", state_dir=".local/screph-storage",
        areas=[dict(id="runs", kind="runs", path=".local/runs")])), encoding="utf-8")
    monkeypatch.setattr(scheduler_module, "get_runtime_data_dir", lambda: tmp_path / "app-data")
    passes = []
    monkeypatch.setattr(scheduler_module.engine, "prune", lambda project, policy, data_dirs: passes.append(
        project.root) or dict(status="done"))
    scheduler = scheduler_module.ProjectStorageScheduler(None)
    scheduler.look()
    scheduler._thread.join(5)
    assert passes == [project]
    screph_storage.save_settings(screph_storage.load_settings().with_project(project, False))
    scheduler.look()
    assert scheduler._thread.join(5) is None and passes == [project]


def test_tray_scheduler_ages_dialogues_even_without_project_cleanup(monkeypatch, tmp_path, qapp):
    from dataclasses import replace
    import screph_storage
    from ai_agent.conversations import ageing
    from ai_agent.conversations.coordination import conversation_coordinator
    from screen_selector.tray import project_storage_scheduler as scheduler_module

    monkeypatch.setattr(scheduler_module, "get_runtime_data_dir", lambda: tmp_path / "app-data")
    root = tmp_path / "app-data/runtime/ai_assistant/sessions"
    screph_storage.save_settings(replace(screph_storage.load_settings(), auto_cleanup=False))
    values = {"ai_agent.history.compress_images_after_days": 5, "ai_agent.history.archive_after_days": 9}
    scheduler = scheduler_module.ProjectStorageScheduler(SimpleNamespace(
        get_setting=lambda key, expected_type: values[key]))
    scheduler.look()
    assert scheduler._thread is None  # no dialogues yet
    root.mkdir(parents=True)
    monkeypatch.setattr(conversation_coordinator(), "sessions_in_use", lambda path: {"open"} if path == root else set())
    age, passes = ageing.age_dialogues, []

    def spy(sessions_root, periods, policy, *, in_use):
        passes.append((sessions_root, periods, in_use))
        return age(sessions_root, periods, policy, in_use=in_use)

    monkeypatch.setattr(ageing, "age_dialogues", spy)
    for _ in range(2):  # the second look finds the pass done
        scheduler.look()
        scheduler._thread.join(30)
    assert passes == [(root, ageing.AgeingPeriods(5, 9), {"open"})]
