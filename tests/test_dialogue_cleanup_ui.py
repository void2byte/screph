"""The quiet cleanup line, the data window and the settings of old dialogues. Without the agent window: these
modules load in seconds."""
from dataclasses import replace
import json
import time
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, Qt, QThreadPool
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from ai_agent.chat.session_storage import dialogue_storage
from ai_agent.conversations.ageing import AgeingPeriods
from ai_agent.conversations.cleanup_offer import GIB
from ai_agent.ui.cleanup_line import CleanupLine
from data_privacy_center.contracts import CleanupAction, RetentionPolicy
from data_privacy_center.launcher import open_data_privacy_center
from data_privacy_center.policy_store import RetentionPolicyStore
from data_privacy_center.providers.agent import AgentDataProvider
from data_privacy_center.providers.project_storage import build_project_storage_data_provider
from data_privacy_center.receipt_store import CleanupReceiptStore
from data_privacy_center.registry import DataProviderRegistry
from data_privacy_center.service import DataPrivacyService
from data_privacy_center.ui import window as data_window
from gui import project_storage_settings_tab as storage_page
from screph_storage import archive, load_declaration, space, trash
from settings_modules.settings_manager import SettingsManager
from tests.test_agent_session_archive import dialogue


@pytest.fixture(autouse=True)
def machine(tmp_path, monkeypatch):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "machine"))


@pytest.fixture
def app():
    """``app(widget)`` keeps a window until the end of its test and deletes it there: the garbage collector
    must not do it while another test handles events."""
    application = QApplication.instance() or QApplication([])
    widgets = []

    def keep(widget):
        widgets.append(widget)
        return widget

    yield keep
    QThreadPool.globalInstance().waitForDone()
    application.processEvents()
    for widget in reversed(widgets):
        widget.close()
        widget.deleteLater()
    application.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.fixture
def root(tmp_path):
    return tmp_path / "sessions"


@pytest.fixture
def service(tmp_path, root, monkeypatch):
    """The data window over made-up folders only: a cleanup confirmed here must not reach anything else."""
    monkeypatch.setattr("ai_agent.chat.workspace_store.default_sessions_root", lambda: root)
    registry = DataProviderRegistry()
    registry.register(AgentDataProvider(sessions_root=root, history_path=tmp_path / "history.jsonl"))
    registry.register(build_project_storage_data_provider())
    result = DataPrivacyService(registry, policy_store=RetentionPolicyStore(tmp_path / "policies.json"),
                                receipt_store=CleanupReceiptStore(tmp_path / "receipts.jsonl"))
    monkeypatch.setattr(data_window, "build_default_data_privacy_service", lambda **_: result)
    return result


def until(condition):
    deadline = time.monotonic() + 120
    while not condition():
        assert time.monotonic() < deadline
        QApplication.processEvents()
        time.sleep(0.005)


@pytest.fixture
def full_disk(root, monkeypatch):
    root.mkdir(exist_ok=True)
    monkeypatch.setattr(space.shutil, "disk_usage", lambda _: SimpleNamespace(free=5 * 2**30, total=0, used=0))
    space.report(dialogue_storage(root), live=3 * 2**30, archive=2**29, trash=0)


def test_line_offers_the_cleanup_once_a_week_and_opens_it(root, app, full_disk, monkeypatch):
    window = app(QWidget())
    window.store = SimpleNamespace(sessions_root=root, session_id="open")
    window.on_screen = window.isVisible
    window.resize(400, 300)
    line = CleanupLine(window)
    line.check()
    assert not line._job.is_running  # nobody sees the window yet
    window.show()
    line.check()
    until(lambda: not line.isHidden())
    assert "5" in line.link.toolTip() and "3" in line.link.toolTip()
    for width in (line.link.minimumSizeHint().width(), 200, 2000):  # the description gives way, the action does not
        line.link.resize(width, line.link.height())
        assert line.link.text().endswith("Открыть очистку")
        assert line.link.fontMetrics().horizontalAdvance(line.link.text()) <= width
    assert line.link.text() == line.link.toolTip()
    assert line.link.focusPolicy() == line.close_button.focusPolicy() == Qt.FocusPolicy.TabFocus
    assert line.height() < 3 * line.fontMetrics().height()
    shown = line._estimate
    # The trash is the reason: the line does not blame small dialogues.
    trashed = replace(shown, live_bytes=GIB // 10, archive_bytes=0, trash_bytes=21 * GIB)
    line._estimate = trashed
    line.retranslate_ui()
    assert "корзина хранилища 21" in line.link.toolTip()
    line._estimate = shown
    line.close_button.click()
    assert line.isHidden()
    line.check()
    until(lambda: not line._job.is_running)
    assert line.isHidden()
    opened = []
    monkeypatch.setattr("data_privacy_center.launcher.open_data_privacy_center",
                        lambda parent, *, area_id: opened.append((parent, area_id)))
    line.show()
    line.link.click()
    assert opened == [(window, "agent.sessions.global")] and line.isHidden()
    line._estimate = trashed
    line.show()
    line.link.click()
    assert opened[1:] == [(window, "project.storage.trash")]


def test_the_trash_is_planned_shown_and_emptied_in_the_data_window(root, app, service, monkeypatch):
    project = dialogue_storage(root)
    (root / "one").mkdir(parents=True)
    for days in (5, 3):
        (root / "one/frame.png").write_bytes(b"0" * 2048)
        batch = trash.TrashBatch(project, time.time() - days * 86400)
        batch.put(root / "one/frame.png", action="trash")
        batch.close()
    window = app(data_window.DataPrivacyCenterWindow())
    window.select_data_area("project.storage.trash")
    assert (window.cleanup_age_days.value(), window.cleanup_age_days.minimum()) == (1, 0)
    window.preview_selected_cleanup()
    until(lambda: window.cleanup_execute_button.isEnabled())
    lines = window.cleanup_status.text().splitlines()
    assert len(lines) == 3 and all("2.1 KiB · sessions" in line for line in lines[1:])
    monkeypatch.setattr(QMessageBox, "question", lambda *_, **__: QMessageBox.StandardButton.Yes)
    window.execute_pending_cleanup()
    until(lambda: not trash.batches(project))
    until(lambda: not window._jobs)
    window.select_data_area("agent.sessions.global")
    assert (window.cleanup_age_days.value(), window.cleanup_age_days.minimum()) == (90, 1)


def test_data_window_opens_at_the_cleanup_of_dialogues(app, service):
    parent = app(QWidget())
    for _ in range(2):  # a new window, then the one that is already open
        window = open_data_privacy_center(parent, area_id="agent.sessions.global")
        assert window.tabs.currentWidget() is window.data_page
        assert window._selected_data_area_id() == "agent.sessions.global"
        assert window.cleanup_preview_button.isEnabled() and not window.cleanup_execute_button.isEnabled()
        window.tabs.setCurrentIndex(0)
        window.data_table.clearSelection()
    with pytest.raises(ValueError, match="nowhere"):
        window.select_data_area("nowhere")


def test_two_periods_replace_the_old_one_and_the_settings_file_survives(tmp_path, app, monkeypatch):
    from ai_agent.settings_tab import AIAgentSettingsTab

    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"ai_agent": {"history": {"retention_days": 45, "mirror_project_history": False}}}),
                    encoding="utf-8")
    manager = SettingsManager(str(path))
    assert not manager.get_setting("ai_agent.history.mirror_project_history")
    assert AgeingPeriods.from_settings(manager) == AgeingPeriods(30, 90)
    estimates = [None, space.SpaceEstimate(time.time(), 50 * 2**30, 3 * 2**30, 2**29, 0, 0)]
    monkeypatch.setattr(space, "saved", lambda _project: estimates.pop(0))
    tab = app(AIAgentSettingsTab(manager))
    tab.settings_changed.connect(manager.update_settings)
    assert (tab.compress_images_control.value(), tab.archive_control.value()) == (30, 90)
    tab.compress_images_control._commit_value(14)  # as an edit by the person
    tab.archive_control._commit_value(200)
    assert AgeingPeriods.from_settings(SettingsManager(str(path))) == AgeingPeriods(14, 200)
    for shown in ("после первой проверки", "3"):
        tab.show()
        until(lambda: not tab._space_job.is_running and shown in tab.dialogue_size_label.text())
        tab.hide()
    assert "архив" in tab.dialogue_size_label.text()
    assert manager.reset_to_defaults() and AgeingPeriods.from_settings(manager) == AgeingPeriods(30, 90)


def test_a_saved_rule_of_the_data_window_deletes_nothing_by_itself(root, app, service):
    store = dialogue(root, "old", days=400)
    service.save_policy(RetentionPolicy(policy_id="rule", area_id="agent.sessions.global", max_age_days=1,
                                        action=CleanupAction.DELETE, triggers=("startup", "scheduled")))
    window = app(data_window.DataPrivacyCenterWindow())
    window.show()
    window.select_data_area("agent.sessions.global")
    end = time.monotonic() + 0.5
    until(lambda: time.monotonic() > end)
    assert store.paths.messages_jsonl.is_file() and not (root / ".storage").exists()


def test_the_storage_page_says_why_a_batch_stays_in_the_trash(tmp_path, app, monkeypatch):
    folder = tmp_path / "program"
    (folder / "runs/one").mkdir(parents=True)
    (folder / "runs/one/log.txt").write_text("done", encoding="utf-8")
    (folder / "screph-storage.json").write_text(json.dumps(dict(
        schema="screph.project-storage.v1", state_dir=".storage",
        areas=[dict(id="runs", kind="runs", path="runs")])), encoding="utf-8")
    project = load_declaration(folder)
    batch = trash.TrashBatch(project)
    archive.pack(project, folder / "runs/one", batch)
    batch.close()
    archive.archive_path(project, "runs/one").write_bytes(b"spoiled")
    monkeypatch.setattr(storage_page, "project_folders", lambda _settings: [folder])
    monkeypatch.setattr(storage_page, "_confirm", lambda *_args: True)
    tab = app(storage_page.ProjectStorageSettingsTab(SettingsManager(str(tmp_path / "settings.json"))))
    until(lambda: not tab._job.is_running and tab.projects_table.rowCount() == 1)
    tab.projects_table.selectRow(0)
    tab.trash_table.selectRow(0)
    tab._purge_selected()
    until(lambda: not tab._job.is_running)
    assert "the archive is damaged" in tab.status_label.text()  # the new sizes do not push it out
    assert len(trash.describe(project)) == 1
