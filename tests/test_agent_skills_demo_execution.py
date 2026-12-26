"""Real skill package admission and reversible demo lifecycle regressions."""
from copy import deepcopy
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QListWidget, QMainWindow, QWidget

from application_test_lab.agent_skills_demo.probe import SettingsSnapshot, verify_skill_distribution
from application_test_lab.agent_skills_demo.restoration import SkillSettingsRestoration
from application_test_lab.agent_skills_demo.navigation import SkillDemoNavigation
from application_test_lab.journeys.base import LiveJourneyExecution


class Preferences(SettingsSnapshot):
    def get_all_settings(self):
        return deepcopy(self.values)

    def save_settings(self, values):
        self.values = deepcopy(values)
        return True


def test_real_shipped_packages_filter_roles_modes_and_revoke_reads(tmp_path, monkeypatch):
    # Codex profile resolution itself stays production; point its explicit
    # deployment override at an empty disposable home, never a personal account.
    monkeypatch.setenv("SCREPH_CHATGPT_ACCOUNT_HOME", str(tmp_path / "account"))
    values = {"selector": {"app_mode": "uav"}, "cv": {"app_mode": "uav"},
              "agent_skills": {"rules": {"screph.gui.visual-targets": {"enabled": False}}}}
    saved = deepcopy(values)
    evidence = verify_skill_distribution(values, tmp_path)
    assert values == saved
    assert evidence["model_called"] is False
    assert "screph-project-workflow" in evidence["role_catalogs"]["assistant"]
    assert "gui-visual-targets" in evidence["role_catalogs"]["assistant"]
    assert "gui-project-codegen" not in evidence["role_catalogs"]["assistant"]
    assert evidence["role_catalogs"]["code"] == [
        "gui-action-recording", "gui-project-codegen", "gui-runtime-coordinates", "gui-runtime-state-machine",
        "screph-plugin-authoring", "screph-project-workflow"]
    assert set(evidence["mode_matrix"]["industrial"]) - set(evidence["mode_matrix"]["uav"]) == {
        "cnc-runtime-vision", "industrial-calibration-tolerances", "industrial-dimensional-inspection",
        "industrial-inspection-program", "industrial-part-counting", "industrial-reference-defects",
        "industrial-template-presence",
    }
    for names in evidence["mode_matrix"].values():
        assert "screph-project-workflow" in names
    assert "gui-visual-targets" not in evidence["mode_matrix"]["industrial"]
    assert "gui-visual-targets" in evidence["mode_matrix"]["gui_automation"]
    assert evidence["denials"]["revoked_turn"] == "changed_skill_scope"
    assert evidence["denials"]["empty_agents_assistant"] == "disabled_skill"
    assert evidence["denials"]["empty_modes_code"] == "disabled_skill"
    assert evidence["read"]["reference"] == "references/anchors.md"
    assert evidence["read"]["body_sha256"] and evidence["read"]["reference_sha256"]


def test_demo_mode_preview_keeps_industrial_code_knowledge():
    checks = []

    def check(action, expected, actual, *, matches):
        checks.append((action, expected, actual))
        assert matches, action

    def change(*args):
        yield None

    navigation = SkillDemoNavigation.__new__(SkillDemoNavigation)
    navigation.ex = SimpleNamespace(check=check)
    navigation.page = SimpleNamespace(mode_combo=object())
    navigation.choose = navigation.policy = change
    catalogues = {
        "industrial_follow_program": ["cnc-runtime-vision", "industrial-inspection-program", "ros2-codegen",
                                      "screph-plugin-authoring", "screph-project-workflow"],
        "industrial_all_modes": ["cnc-runtime-vision", "gui-action-recording", "gui-project-codegen",
                                 "gui-runtime-coordinates",
                                 "gui-runtime-state-machine", "industrial-inspection-program",
                                 "robot-perception-replay-program", "robot-readonly-integration-contracts",
                                 "ros2-codegen", "screph-plugin-authoring", "screph-project-workflow",
                                 "uav-motion-odometry-program", "uav-sequence-replay-program"],
    }
    navigation.catalogue = catalogues.__getitem__
    list(navigation.modes())
    assert checks[0][2] == catalogues["industrial_follow_program"]
    assert checks[1][2] == []
    assert checks[2][2] == catalogues["industrial_all_modes"]


@pytest.mark.parametrize("original", [None, {}, {"rules": {"kept": {"agents": []}}}])
@pytest.mark.parametrize("outcome", ["complete", "cancel", "error"])
def test_skill_preferences_restore_on_every_terminal_path(qtbot, tmp_path, monkeypatch, original, outcome):
    selector = QMainWindow()
    selector.setCentralWidget(QWidget())
    qtbot.addWidget(selector)
    selector.show()
    selector.canvas_controller = SimpleNamespace()
    selector.cv_panel_widget = SimpleNamespace()
    selector.settings_manager = Preferences({})
    values = {"unrelated": {"value": "before"}}
    if original is not None:
        values["agent_skills"] = deepcopy(original)
    settings = Preferences(values)
    context = SimpleNamespace(workspace_root=tmp_path, ensure_selector=lambda: selector, session_tainted=False)
    monkeypatch.setattr("application_test_lab.journeys.base.selector_ready", lambda _selector: True)

    def journey(ex):
        scope = SkillSettingsRestoration(settings)
        ex.audit.watch("skills", scope.state)
        ex.defer(scope.close)
        settings.set_setting("agent_skills.rules", {"temporary": {"agents": []}})
        settings.set_setting("unrelated.value", "changed by another owner")
        yield None
        if outcome == "error":
            raise RuntimeError("Preview failed")

    ex = LiveJourneyExecution(context, scenario_id="skill-scope-test", parameters={"screenshots": False},
                              journey=journey, read_only=True)
    completed, failed = [], []
    ex.completed.connect(completed.append)
    ex.failed.connect(lambda error, details: failed.append(error))
    ex.start()
    ex.timer.stop()
    ex._advance()
    if outcome == "cancel":
        ex.cancel()
    else:
        ex._advance()
    assert ex.done and not context.session_tainted
    assert bool(completed) == (outcome == "complete")
    assert bool(failed) == (outcome != "complete")
    assert settings.get_all_settings().get("agent_skills") == original
    assert ("agent_skills" in settings.get_all_settings()) == (original is not None)
    assert settings.get_setting("unrelated.value") == "changed by another owner"
    restored = ex.final_evidence["restoration"][0]
    assert restored["name"] == "skills" and restored["passed"]
    assert restored["expected"] == restored["actual"]
    ex.deleteLater()


def test_navigation_closes_and_restores_main_window_even_before_page_creation(qtbot):
    main = QMainWindow()
    main.setCentralWidget(QListWidget())
    main.nav_list = main.centralWidget()
    main.nav_list.addItems(["Original", "Skills"])
    main.nav_list.setCurrentRow(0)
    qtbot.addWidget(main)
    main.show()
    deferred = []
    ex = SimpleNamespace(context=SimpleNamespace(application=SimpleNamespace(main_window=main)),
                         defer=deferred.append)
    navigation = SkillDemoNavigation(ex)
    main.nav_list.setCurrentRow(1)
    main.hide()
    navigation.close()
    navigation.close()
    assert main.nav_list.currentRow() == 0
    assert main.isVisible()
    assert deferred == [navigation.close]




def test_restoration_failure_is_reported_and_can_be_retried():
    settings = Preferences({})
    scope = SkillSettingsRestoration(settings)
    settings.set_setting("agent_skills.rules", {"demo": {"modes": []}})
    save = settings.save_settings
    settings.save_settings = lambda _values: False
    with pytest.raises(RuntimeError, match="Cannot restore"):
        scope.close()
    assert not scope.closed
    settings.save_settings = save
    scope.close()
    assert "agent_skills" not in settings.get_all_settings()


def test_settings_only_journey_never_owns_canvas_voice_or_cv_jobs(qtbot, tmp_path, monkeypatch):
    selector = QMainWindow()
    selector.setCentralWidget(QWidget())
    qtbot.addWidget(selector)
    selector.canvas_controller = SimpleNamespace(document={"unsaved": "untouched"})
    operations = []
    selector.cv_panel_widget = SimpleNamespace(
        automatic_compute=SimpleNamespace(invalidate=lambda: operations.append("invalidate")),
        context_ports=SimpleNamespace(jobs=SimpleNamespace(is_running=True, cancel=lambda *_: operations.append("cancel"))))
    selector.settings_manager = SimpleNamespace(set_setting=lambda *_: operations.append("voice"))
    context = SimpleNamespace(workspace_root=tmp_path, ensure_selector=lambda: selector, session_tainted=False)
    monkeypatch.setattr("application_test_lab.journeys.base.selector_ready", lambda _selector: True)
    monkeypatch.setattr("application_test_lab.journeys.base.CanvasScene", lambda *_args, **_kw: pytest.fail("Canvas fixture must not be created"))
    def journey(_ex):
        yield None
    ex = LiveJourneyExecution(context, scenario_id="settings-only-test", parameters={"screenshots": False},
                              journey=journey, manage_canvas=False)
    assert not ex.read_only
    ex.start()
    ex.timer.stop()
    ex._advance()
    ex.cancel()
    assert ex.done and not context.session_tainted
    assert operations == []
    assert selector.canvas_controller.document == {"unsaved": "untouched"}
    ex.deleteLater()



def test_browser_selection_and_scroll_restore_after_real_async_preview(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QAbstractScrollArea, QSplitter, QVBoxLayout
    from PySide6.QtCore import Qt, QThreadPool
    from settings_modules.skills_browser_ports import skills_browser_ports
    from ui_common.agent_skills_view import SkillsBrowser
    from runtime.agent_skills import SkillLibrary
    from application_test_lab.agent_skills_demo.browser_restoration import BrowserPresentationRestoration

    monkeypatch.setenv("SCREPH_CHATGPT_ACCOUNT_HOME", str(tmp_path / "account"))
    settings = Preferences({"cv": {"app_mode": "gui_automation"}, "selector": {"app_mode": "gui_automation"},
                            "agent_skills": {"sources": ["builtin"]}})
    library = SkillLibrary(settings, str(tmp_path), backend="custom")
    page = QWidget()
    page.browser = SkillsBrowser(library, page, ports=skills_browser_ports())
    QVBoxLayout(page).addWidget(page.browser)
    page.resize(1000, 420)
    qtbot.addWidget(page)
    page.show()
    browser = page.browser
    qtbot.waitUntil(lambda: not browser._busy, timeout=10000)
    item = next(browser.skills_list.item(index) for index in range(browser.skills_list.count())
                if browser.skills_list.item(index).data(Qt.ItemDataRole.UserRole)["name"] == "gui-runtime-coordinates")
    assert browser.skills_list.row(item) > 0
    browser.skills_list.setCurrentItem(item)
    qtbot.waitUntil(lambda: not browser._preview_loading, timeout=10000)
    browser.skills_list.scrollToBottom()
    browser.preview.verticalScrollBar().setValue(browser.preview.verticalScrollBar().maximum())
    # Capture an actually painted document; QPlainTextEdit lays out wrapped
    # blocks lazily when the bottom of a new document first becomes visible.
    page.layout().activate()
    browser.layout().activate()
    browser.preview.viewport().repaint()
    original_text = browser.preview.toPlainText()
    expected_scroll = browser.preview.verticalScrollBar().value()
    assert expected_scroll > 0
    path = browser._selected_path
    scrolls = {area: (area.horizontalScrollBar().value(), area.verticalScrollBar().value())
               for area in page.findChildren(QAbstractScrollArea)}
    splitters = {splitter: splitter.sizes() for splitter in page.findChildren(QSplitter)}
    helper = BrowserPresentationRestoration(page, path, scrolls, splitters)
    browser.set_service(library)
    browser._selected_path = path
    qtbot.waitUntil(lambda: helper.closed, timeout=10000)
    assert browser._selected_path == path
    assert browser.skills_list.currentItem().data(Qt.ItemDataRole.UserRole)["name"] == "gui-runtime-coordinates"
    assert browser.preview.toPlainText() == original_text
    assert browser.preview.verticalScrollBar().value() == expected_scroll
    assert not browser._preview_loading
    browser.stop()
    qtbot.waitUntil(lambda: QThreadPool.globalInstance().activeThreadCount() == 0, timeout=10000)


def test_page_released_before_the_restoration_deletes_itself_is_destroyed_once():
    """Run apart: a second destruction of the helper aborts the whole process."""
    script = """
from PySide6.QtCore import QCoreApplication, QEvent, QObject, Signal
from application_test_lab.agent_skills_demo.browser_restoration import BrowserPresentationRestoration

class Browser(QObject):
    catalog_changed = Signal()
    preview_changed = Signal()
    _selected_path, _preview_loading = "", False

app = QCoreApplication([])
destroyed = []
page = QObject()
page.browser = Browser(page)
helper = BrowserPresentationRestoration(page, "", {}, {})
helper.destroyed.connect(lambda *_: destroyed.append(True))
page.browser.catalog_changed.emit()
while not helper.closed:
    app.processEvents()
assert not destroyed
del helper, page
app.processEvents()
QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
assert destroyed == [True], destroyed
"""
    result = subprocess.run([sys.executable, "-c", script], cwd=Path(__file__).resolve().parents[1],
                            capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("cancel_on_skills_tab", [False, True])
def test_demo_opens_agent_then_skills_and_restores_original_section(qtbot, tmp_path, monkeypatch, cancel_on_skills_tab):
    from PySide6.QtCore import QObject, Signal, Qt, QThreadPool
    from PySide6.QtWidgets import QHBoxLayout, QStackedWidget, QTabWidget, QVBoxLayout
    from gui.agent_skills_settings_tab import AgentSkillsSettingsTab
    from runtime.agent_skills import SkillLibrary
    from application_test_lab.state_audit import StateAudit

    class Translation(QObject):
        language_changed = Signal(str)
    translation = Translation()
    monkeypatch.setattr("gui.base_tab.get_translation_manager", lambda *_: translation)
    monkeypatch.setenv("SCREPH_CHATGPT_ACCOUNT_HOME", str(tmp_path / "account"))
    settings = Preferences({"cv": {"app_mode": "gui_automation"}, "selector": {"app_mode": "gui_automation"}})
    main = QMainWindow()
    main.settings_manager = settings
    center = QWidget()
    main.setCentralWidget(center)
    layout = QHBoxLayout(center)
    main.nav_list = QListWidget()
    main.nav_list.addItems(["Other", "Agent"])
    layout.addWidget(main.nav_list)
    main.pages = QStackedWidget()
    layout.addWidget(main.pages, 1)
    main.pages.addWidget(QWidget())
    agent = QWidget()
    agent.tabs = QTabWidget()
    agent.tabs.setObjectName("agentSettingsTabs")
    agent.settings_page = QWidget()
    agent.skills_tab = AgentSkillsSettingsTab(settings, service_factory=lambda manager, **context:
        SkillLibrary(manager, backend="custom", **context))
    agent.tabs.addTab(agent.settings_page, "Settings")
    agent.tabs.addTab(agent.skills_tab, "Skills")
    QVBoxLayout(agent).addWidget(agent.tabs)
    main.pages.addWidget(agent)
    main.nav_list.currentRowChanged.connect(main.pages.setCurrentIndex)
    main.nav_list.setCurrentRow(0)
    main._page_specs = [{"attr": "other"}, {"attr": "agent_settings_tab"}]
    main._nav_items = [(main.nav_list.item(index), index) for index in range(2)]
    requests = []
    def page_for_attr(attr):
        requests.append(attr)
        assert attr == "agent_settings_tab"
        return agent
    main._page_widget_for_attr = page_for_attr
    qtbot.addWidget(main)
    main.resize(1100, 800)
    main.show()
    clicks, callbacks = [], []
    def click(widget, *, position):
        clicks.append(widget.objectName() or type(widget).__name__)
        qtbot.mouseClick(widget, Qt.MouseButton.LeftButton, pos=position())
        yield None
    ex = SimpleNamespace(context=SimpleNamespace(application=SimpleNamespace(main_window=main)),
                         defer=callbacks.append, presentation=SimpleNamespace(click=click),
                         set_host=lambda _host: None, wait=lambda predicate, *_args: predicate,
                         audit=StateAudit(), final_evidence={})
    navigation = SkillDemoNavigation(ex)
    flow = navigation.open()
    for condition in flow:
        if cancel_on_skills_tab and len(clicks) == 2:
            flow.close()
            break
        if callable(condition):
            qtbot.waitUntil(condition, timeout=10000)
    assert requests == ["agent_settings_tab"]
    assert len(clicks) == 2
    assert main.pages.currentWidget() is agent
    assert agent.tabs.currentWidget() is agent.skills_tab
    # Execute the same reverse-order cleanup used by the scenario lifecycle.
    for callback in reversed(callbacks):
        callback()
    assert main.nav_list.currentRow() == 0
    assert agent.tabs.currentWidget() is agent.settings_page
    assert all(record["passed"] for record in ex.audit.verify())
    agent.skills_tab.cleanup()
    qtbot.waitUntil(lambda: QThreadPool.globalInstance().activeThreadCount() == 0, timeout=10000)


@pytest.mark.parametrize("phase", ["catalog", "preview"])
def test_page_destruction_during_pending_skill_receipt_is_safe(qtbot, phase):
    from threading import Event
    from PySide6.QtCore import QThreadPool
    from shiboken6 import isValid
    from settings_modules.skills_browser_ports import skills_browser_ports
    from ui_common.agent_skills_view import SkillsBrowser
    from application_test_lab.agent_skills_demo.browser_restoration import BrowserPresentationRestoration

    started, release, finished = Event(), Event(), Event()
    class DelayedService:
        def wait_for_owner_teardown(self, operation):
            if phase == operation:
                started.set()
                assert release.wait(10)
                finished.set()
        def list_skills(self, *, force_reload):
            self.wait_for_owner_teardown("catalog")
            return {"skills": [{"name": "instructions", "path": "C:/skills/instructions/SKILL.md",
                               "description": "Knowledge", "scope": "user", "enabled": True}]}
        def preview_skill(self, _path):
            self.wait_for_owner_teardown("preview")
            return "The actual selected instructions"
    page = QWidget()
    browser = page.browser = SkillsBrowser(DelayedService(), page, ports=skills_browser_ports())
    helper = BrowserPresentationRestoration(page, "", {}, {})
    qtbot.addWidget(page)
    page.show()
    try:
        qtbot.waitUntil(started.is_set, timeout=10000)
        # The page owns both observer timers and receiver slots. Its teardown
        # cancels the browser independently of the worker's I/O completion.
        page.deleteLater()
        qtbot.waitUntil(lambda: not isValid(page), timeout=10000)
        assert not isValid(helper)
        release.set()
        qtbot.waitUntil(finished.is_set, timeout=10000)
        qtbot.waitUntil(lambda: QThreadPool.globalInstance().activeThreadCount() == 0, timeout=10000)
    finally:
        release.set()
        qtbot.waitUntil(lambda: QThreadPool.globalInstance().activeThreadCount() == 0, timeout=10000)
