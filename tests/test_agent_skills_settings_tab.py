from copy import deepcopy
from threading import Event, get_ident

import pytest
from PySide6.QtCore import QEvent, QObject, QTimer, Qt, Signal
from PySide6.QtWidgets import QScrollArea

from gui.agent_skills_settings_tab import AgentSkillsSettingsTab
from runtime.agent_skills.settings_schema import DEFAULTS


class Translation(QObject):
    language_changed = Signal(str)


class Manager:
    def __init__(self):
        self.policy = deepcopy(DEFAULTS)
        self.writes = []
        self.services = []
        self.block_mode = None
        self.started = Event()
        self.release = Event()
        self.finished = Event()


class Service:
    def __init__(self, settings, *, project_path, agent, program_mode):
        self.manager = settings
        self.project_path, self.agent, self.program_mode = project_path, agent, program_mode
        settings.services.append(self)

    def policy_settings(self):
        return deepcopy(self.manager.policy)

    def set_policy(self, key, value):
        self.manager.writes.append((key, deepcopy(value), get_ident()))
        self.manager.policy[key] = deepcopy(value)

    def get_rule(self, skill_id):
        return deepcopy(self.manager.policy["rules"].get(skill_id, {}))

    def set_rule(self, skill_id, rule):
        self.manager.writes.append((skill_id, deepcopy(rule), get_ident()))
        self.manager.policy["rules"][skill_id] = deepcopy(rule)

    def reset_rule(self, skill_id):
        self.manager.writes.append((skill_id, None, get_ident()))
        self.manager.policy["rules"].pop(skill_id, None)

    def list_skills(self, *, force_reload):
        assert get_ident() != MAIN_THREAD
        if self.program_mode == self.manager.block_mode and self.program_mode is not None:
            self.manager.started.set()
            assert self.manager.release.wait(5)
            self.manager.finished.set()
        rule = self.get_rule("builtin:alpha")
        available = rule.get("enabled", True) and "builtin" in self.manager.policy["sources"]
        return {"skills": [{"id": "builtin:alpha", "name": "alpha", "description": "Instructions for " + self.agent,
            "path": "C:/skills/alpha/SKILL.md", "scope": "builtin", "source": "builtin", "source_enabled": True,
            "enabled": bool(available), "access_reason": "available" if available else "source_disabled",
            "modes": ["general"], "agents": ["assistant"], "native_toggle_supported": False}], "errors": [], "can_create": False}

    def preview_skill(self, path):
        assert get_ident() != MAIN_THREAD
        return "# Instructions for " + self.agent

    def set_enabled(self, path, enabled):
        self.set_rule("builtin:alpha", {"enabled": enabled})


MAIN_THREAD = get_ident()


@pytest.fixture
def page(qtbot, monkeypatch):
    translator = Translation()
    monkeypatch.setattr("gui.base_tab.get_translation_manager", lambda *_: translator)
    manager = Manager()
    widget = AgentSkillsSettingsTab(manager, service_factory=Service)
    qtbot.addWidget(widget)
    widget.resize(1060, 850)
    widget.show()
    qtbot.waitUntil(lambda: widget.browser.skills_list.count() == 1 and not widget.browser._busy)
    return widget, manager


def wait_loaded(qtbot, widget):
    qtbot.waitUntil(lambda: widget.browser.skills_list.count() == 1 and not widget.browser._busy)


def test_hydration_retranslation_and_save_do_not_write(page, qtbot):
    widget, manager = page
    widget.load_config({})
    wait_loaded(qtbot, widget)
    widget.retranslate_ui()
    assert widget.get_config() == DEFAULTS
    assert manager.writes == []
    assert widget.policy_editor.combos["agent_policy"].currentData() == "specialized"
    assert "профиля Codex" in widget.context_note.text()


def test_policy_changes_persist_and_preview_context_is_separate(page, qtbot):
    widget, manager = page
    widget.policy_editor.combos["agent_policy"].setCurrentIndex(1)
    wait_loaded(qtbot, widget)
    assert manager.policy["agent_policy"] == "specialized"
    writes = list(manager.writes)
    widget.agent_combo.setCurrentIndex(1)
    widget.mode_combo.setCurrentIndex(widget.mode_combo.findData("industrial"))
    wait_loaded(qtbot, widget)
    assert manager.services[-1].agent == "code"
    assert manager.services[-1].program_mode == "industrial"
    assert manager.writes == writes
    assert all(write[2] == MAIN_THREAD for write in writes)


def test_task_profile_labels_and_explicit_all_skills_status(page, qtbot):
    widget, manager = page
    assert widget.agent_combo.itemText(0) == "Работа в основном интерфейсе"
    assert widget.agent_combo.itemText(1) == "Работа с кодом"
    combo = widget.policy_editor.combos["agent_policy"]
    combo.setCurrentIndex(combo.findData("shared"))
    wait_loaded(qtbot, widget)
    assert manager.policy["agent_policy"] == "shared"
    assert "Все навыки" in widget.context_note.text()
    assert "отключён" in widget.context_note.text()
    widget.retranslate_ui()
    assert "Все навыки" in widget.context_note.text()
    combo.setCurrentIndex(combo.findData("specialized"))
    wait_loaded(qtbot, widget)
    assert "фильтр по типу задачи отключён" not in widget.context_note.text()


def test_rule_edits_only_apply_explicitly_and_allow_empty_assignments(page, qtbot):
    widget, manager = page
    qtbot.mouseClick(widget.rule_toggle, Qt.MouseButton.LeftButton)
    editor = widget.rule_editor
    editor.enabled_combo.setCurrentIndex(editor.enabled_combo.findData(False))
    editor.mode_override.setChecked(True)
    editor.agent_override.setChecked(True)
    for check in (*editor.mode_checks.values(), *editor.agent_checks.values()):
        check.setChecked(False)
    assert manager.writes == []
    qtbot.mouseClick(editor.apply_button, Qt.MouseButton.LeftButton)
    wait_loaded(qtbot, widget)
    assert manager.policy["rules"]["builtin:alpha"] == {"enabled": False, "modes": [], "agents": []}
    assert not widget.browser.use_button.isEnabled()
    qtbot.mouseClick(editor.reset_button, Qt.MouseButton.LeftButton)
    wait_loaded(qtbot, widget)
    assert manager.policy["rules"] == {}


def test_source_filter_has_reason_and_does_not_change_native_state(page, qtbot):
    widget, manager = page
    qtbot.mouseClick(widget.policy_editor.source_checks["builtin"], Qt.MouseButton.LeftButton)
    wait_loaded(qtbot, widget)
    assert "builtin" not in manager.policy["sources"]
    assert "Источник исключён" in widget.browser.details.text()
    assert widget.browser._current()["source_enabled"] is True
    assert manager.policy["rules"] == {}


def test_context_switch_discards_late_catalog_and_cleanup_is_nonblocking(page, qtbot):
    widget, manager = page
    manager.block_mode = "industrial"
    widget.mode_combo.setCurrentIndex(widget.mode_combo.findData("industrial"))
    qtbot.waitUntil(manager.started.is_set)
    widget.agent_combo.setCurrentIndex(1)
    widget.mode_combo.setCurrentIndex(widget.mode_combo.findData("general"))
    wait_loaded(qtbot, widget)
    manager.release.set()
    qtbot.waitUntil(manager.finished.is_set)
    ticks = []
    QTimer.singleShot(0, lambda: ticks.append(True))
    qtbot.waitUntil(lambda: bool(ticks))
    assert "code" in widget.browser.details.text()
    widget.cleanup()
    assert widget.browser._closed
    assert not widget.browser._jobs


def test_language_change_preserves_override_draft_and_layout(page, qtbot):
    widget, manager = page
    qtbot.mouseClick(widget.rule_toggle, Qt.MouseButton.LeftButton)
    editor = widget.rule_editor
    editor.agent_override.setChecked(True)
    editor.agent_checks["code"].setChecked(True)
    before = editor.rule()
    event = QEvent(QEvent.Type.LanguageChange)
    widget.changeEvent(event)
    assert editor.rule() == before
    assert manager.writes == []
    assert widget.agent_combo.accessibleName()
    assert widget.browser.search.objectName() == "agentSkillsSearch"
    assert widget.minimumSizeHint().width() <= 1100
    assert widget.minimumSizeHint().height() <= 900


def test_real_library_settings_catalog_and_rule_round_trip(qtbot, monkeypatch, tmp_path):
    import os
    from pathlib import Path
    from runtime.agent_skills import SkillLibrary
    from runtime.agent_skills.settings_schema import get_agent_skills_provider

    class Settings:
        def __init__(self):
            self.values = {spec.key: spec.default for spec in get_agent_skills_provider().specs}
            self.values.update({"cv.app_mode": "general", "selector.app_mode": "general"})
            self.writes = []

        def get_setting(self, key, default=None):
            return deepcopy(self.values.get(key, default))

        def set_setting(self, key, value):
            self.writes.append((key, deepcopy(value)))
            self.values[key] = deepcopy(value)
            return True

    monkeypatch.setenv("SCREPH_CHATGPT_ACCOUNT_HOME", str(tmp_path / "profile"))
    translation = Translation()
    monkeypatch.setattr("gui.base_tab.get_translation_manager", lambda *_: translation)
    manager = Settings()
    factory = lambda settings, **kwargs: SkillLibrary(settings, backend="custom", **kwargs)
    widget = AgentSkillsSettingsTab(manager, service_factory=factory)
    qtbot.addWidget(widget)
    widget.resize(1060, 850)
    widget.show()
    qtbot.waitUntil(lambda: widget.browser.skills_list.count() >= 1 and not widget.browser._busy)
    qtbot.waitUntil(lambda: bool(widget.browser.preview.toPlainText()))
    assert manager.writes == []
    assert all(skill["source"] == "builtin" for skill in widget.browser._skills)
    assert "Источник исключён" not in widget.browser.details.text()
    skill_id = widget.browser._current()["id"]
    assert not widget.rule_editor.isVisible()
    qtbot.mouseClick(widget.rule_toggle, Qt.MouseButton.LeftButton)
    widget.rule_editor.enabled_combo.setCurrentIndex(widget.rule_editor.enabled_combo.findData(False))
    qtbot.mouseClick(widget.rule_editor.apply_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not widget.browser._busy and widget.browser._current()["enabled"] is False)
    assert manager.values["agent_skills.rules"][skill_id] == {"enabled": False}
    assert "Отключён" in widget.browser.details.text()
    qtbot.mouseClick(widget.rule_editor.reset_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not widget.browser._busy and widget.browser._current()["enabled"] is True)
    assert manager.values["agent_skills.rules"] == {}
    assert widget.rect().contains(widget.rule_scroll.mapTo(widget, widget.rule_scroll.rect().bottomRight()))
    assert widget.rect().contains(widget.policy_editor.mapTo(widget, widget.policy_editor.rect().bottomRight()))
    assert "следующего запроса" in widget.apply_note.text()
    qtbot.waitUntil(lambda: not widget.browser._preview_loading and bool(widget.browser.preview.toPlainText()))
    assert "Рекомендованные режимы" in widget.browser.details.text()
    assert "Этапы работы" in widget.browser.details.text()
    screenshot = os.environ.get("SCREPH_SKILLS_SETTINGS_PREVIEW")
    if screenshot:
        target = Path(screenshot)
        target.parent.mkdir(parents=True, exist_ok=True)
        qtbot.mouseClick(widget.rule_toggle, Qt.MouseButton.LeftButton)
        assert not widget.rule_editor.isVisible()
        qtbot.waitUntil(lambda: widget.browser.preview.height() > 200)
        assert widget.grab().save(str(target))
        qtbot.mouseClick(widget.rule_toggle, Qt.MouseButton.LeftButton)
        assert widget.rule_editor.isVisible()
        assert widget.grab().save(str(target.with_name(target.stem + "_expanded" + target.suffix)))
    # The same scrollable page lives in the settings window and the narrower chat panel.
    page, = widget.findChildren(QScrollArea, options=Qt.FindChildOption.FindDirectChildrenOnly)

    def can_reach(control):
        for corner in (control.rect().topLeft(), control.rect().bottomRight()):
            point = control.mapTo(page.widget(), corner)
            if not page.widget().rect().contains(point):
                return False
            page.ensureVisible(point.x(), point.y())
            if not page.viewport().rect().contains(control.mapTo(page.viewport(), corner)):
                return False
        return True

    for width, expanded in ((900, False), (900, True), (400, True), (400, False)):
        widget.rule_toggle.setChecked(expanded)
        widget.resize(width, 700)
        widget.layout.activate()
        assert widget.width() == width
        assert widget.height() == 700
        qtbot.waitUntil(lambda: can_reach(widget.browser.preview) and can_reach(widget.rule_toggle))
        if expanded:
            qtbot.waitUntil(lambda: can_reach(widget.rule_scroll))
            for control in (*widget.rule_editor.mode_checks.values(), *widget.rule_editor.agent_checks.values(), widget.rule_editor.mode_override, widget.rule_editor.agent_override, widget.rule_editor.apply_button, widget.rule_editor.reset_button):
                assert widget.rule_editor.rect().contains(control.mapTo(widget.rule_editor, control.rect().bottomRight()))
                assert control.height() >= control.minimumSizeHint().height()
                widget.rule_scroll.ensureWidgetVisible(control)
                assert widget.rule_scroll.viewport().rect().intersects(control.rect().translated(control.mapTo(widget.rule_scroll.viewport(), control.rect().topLeft())))
            assert widget.rule_editor.rect().contains(widget.rule_editor.apply_button.mapTo(widget.rule_editor, widget.rule_editor.apply_button.rect().bottomRight()))
        assert widget.browser.preview.height() >= widget.browser.preview.minimumSizeHint().height()


def test_display_name_search_and_rule_expansion_are_presentation_only(page, qtbot):
    widget, manager = page
    skill = widget.browser._skills[0]
    skill["interface"] = {"displayName": "Визуальные цели GUI"}
    widget.browser._filter()
    assert widget.browser.skills_list.item(0).text().startswith("Визуальные цели GUI")
    assert widget.browser.details.text().splitlines()[:2] == ["Визуальные цели GUI", "alpha"]
    assert "alpha" in widget.browser.skills_list.item(0).toolTip()
    qtbot.keyClicks(widget.browser.search, "alpha")
    assert widget.browser.skills_list.count() == 1
    assert not widget.rule_editor.isVisible()
    qtbot.mouseClick(widget.rule_toggle, Qt.MouseButton.LeftButton)
    assert widget.rule_editor.isVisible()
    qtbot.mouseClick(widget.rule_toggle, Qt.MouseButton.LeftButton)
    assert not widget.rule_editor.isVisible()
    assert manager.writes == []


def test_help_entry_is_click_only_and_launches_shared_playback(page, qtbot, monkeypatch):
    from application_test_lab import context_help
    from PySide6.QtWidgets import QLabel

    class Player(QObject):
        state_changed = Signal(bool, str)
        busy = False
        message = ""

        def __init__(self):
            super().__init__()
            self.starts = []

        def start(self, ids, settings):
            self.starts.append((ids, settings))

    widget, manager = page
    player = Player()
    loads = []

    def shared_player():
        loads.append(True)
        return player

    monkeypatch.setattr(context_help, "_shared_player", shared_player)
    monkeypatch.setattr(context_help, "_missing_assets", lambda: ())
    button = widget.demo_help
    assert button.objectName() == "demoHelp_agent-skills"
    assert button.isVisible() and button.autoRaise()
    assert button.accessibleName() == button.toolTip()
    assert "Навыки агентов" in button.accessibleName()
    assert button._popup is None and button._player is None
    assert loads == [] and player.starts == [] and manager.writes == []

    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    assert button._popup.isVisible()
    assert loads == [True] and player.starts == []
    assert "следующего запроса" in button._description.text()
    widget.retranslate_ui()
    link = button._popup.findChild(QLabel, "demoHelpPlay_demo.agent-skills")
    assert link is not None and link.isEnabled()
    qtbot.keyClick(link, Qt.Key.Key_Return)
    assert player.starts == [(("demo.agent-skills",), manager)]
    assert not button._popup.isVisible()
    assert manager.writes == []


@pytest.fixture
def bound_page(qtbot, monkeypatch, tmp_path):
    from types import SimpleNamespace
    from ai_agent import settings_tab
    from gui.agent_setting_bindings import register_page
    from runtime.agent_skills import SkillLibrary
    from settings_modules.settings_manager import SettingsManager

    translation = Translation()
    monkeypatch.setattr("gui.base_tab.get_translation_manager", lambda *_: translation)
    monkeypatch.setenv("SCREPH_CHATGPT_ACCOUNT_HOME", str(tmp_path / "profile"))
    manager = SettingsManager(str(tmp_path / "settings.json"))
    monkeypatch.setattr(settings_tab, "AgentSkillsSettingsTab", lambda settings, parent:
        AgentSkillsSettingsTab(settings, parent, service_factory=lambda settings, **kwargs:
            SkillLibrary(settings, backend="custom", **kwargs)))
    agent = settings_tab.AIAgentSettingsTab(manager)
    qtbot.addWidget(agent)
    host = SimpleNamespace(settings_manager=manager, agent_settings_tab=agent)
    register_page(host, "agent_settings_tab", agent)
    widget = agent.skills_tab
    assert not widget.browser._jobs
    agent.tabs.setCurrentWidget(widget)
    agent.show()
    qtbot.waitUntil(lambda: widget.browser.skills_list.count() > 0 and not widget.browser._busy)
    yield widget, manager, host
    widget.cleanup()


def test_nested_skills_projection_preserves_unrelated_rule_draft_and_blocks_rule_replacement(bound_page, qtbot):
    from gui.agent_setting_bindings import prepare_commit, sync_committed, control_target
    from settings_modules.agent_settings import AgentSettingError

    widget, manager, host = bound_page
    editor = widget.rule_editor
    editor.agent_override.setChecked(True)
    editor.agent_checks["code"].setChecked(True)
    draft = editor.rule()
    patch = {"agent_skills.agent_policy": "specialized", "agent_skills.sources": ["builtin"]}
    assert control_target(host, "agent_skills.agent_policy") is widget.policy_editor.combos["agent_policy"]
    prepare_commit(host, patch)
    for key, value in patch.items():
        assert manager.set_setting(key, value)
    sync_committed(host, patch)
    qtbot.waitUntil(lambda: not widget.browser._busy and widget.browser.skills_list.count() > 0)
    assert widget.policy_editor.combos["agent_policy"].currentData() == "specialized"
    assert widget.policy_editor.source_checks["builtin"].isChecked()
    assert not widget.policy_editor.source_checks["user"].isChecked()
    assert editor.rule() == draft
    with pytest.raises(AgentSettingError, match="ui_draft_conflict"):
        prepare_commit(host, {"agent_skills.rules": {}})
    assert manager.get_setting("agent_skills.rules") == {}

    widget.project_rules({})
    rules = {widget._skill["id"]: {"enabled": False, "modes": []}}
    patch = {"agent_skills.rules": rules}
    prepare_commit(host, patch)
    assert manager.set_setting("agent_skills.rules", rules)
    sync_committed(host, patch)
    qtbot.waitUntil(lambda: not widget.browser._busy)
    assert editor.rule() == rules[widget._skill["id"]]
    assert widget.browser._current()["enabled"] is False


def test_skill_ui_writes_have_user_actor_and_preserve_enclosing_agent(bound_page, qtbot):
    from settings_modules.change_history import get_settings_history, settings_change

    widget, manager, host = bound_page
    history = get_settings_history(manager)
    combo = widget.policy_editor.combos["agent_policy"]
    assert combo.currentData() == "specialized"
    combo.setCurrentIndex(combo.findData("shared"))
    qtbot.waitUntil(lambda: not widget.browser._busy)
    assert history.list_changes(actor="user")[0]["changes"][0]["key"] == "agent_skills.agent_policy"
    widget.policy_editor.source_checks["repo"].setChecked(False)
    qtbot.waitUntil(lambda: not widget.browser._busy)
    assert history.list_changes(actor="user")[0]["changes"][0]["key"] == "agent_skills.sources"
    widget.rule_editor.enabled_combo.setCurrentIndex(widget.rule_editor.enabled_combo.findData(False))
    widget.rule_editor.apply_button.click()
    qtbot.waitUntil(lambda: not widget.browser._busy)
    assert history.list_changes(actor="user")[0]["changes"][0]["key"] == "agent_skills.rules"
    widget.rule_editor.reset_button.click()
    qtbot.waitUntil(lambda: not widget.browser._busy)
    assert history.list_changes(actor="user")[0]["changes"][0]["after"] == {}
    widget.browser.toggle_button.click()
    qtbot.waitUntil(lambda: not widget.browser._busy)
    assert history.list_changes(actor="user")[0]["changes"][0]["key"] == "agent_skills.rules"
    with settings_change("agent", task_id="skills-task") as origin:
        widget.browser.toggle_button.click()
    qtbot.waitUntil(lambda: not widget.browser._busy)
    row = history.list_changes(actor="agent")[0]
    assert row["id"] == origin.operation_id and row["metadata"]["task_id"] == "skills-task"
    with settings_change("agent", task_id="policy-task") as origin:
        combo.setCurrentIndex(combo.findData("specialized"))
    qtbot.waitUntil(lambda: not widget.browser._busy)
    assert history.list_changes(actor="agent")[0]["id"] == origin.operation_id
    with settings_change("agent", task_id="rule-task") as origin:
        widget.rule_editor.enabled_combo.setCurrentIndex(widget.rule_editor.enabled_combo.findData(False))
        widget.rule_editor.apply_button.click()
    qtbot.waitUntil(lambda: not widget.browser._busy)
    assert history.list_changes(actor="agent")[0]["id"] == origin.operation_id


def test_native_toggle_carries_user_or_agent_context_into_worker(page, qtbot, monkeypatch):
    from settings_modules.change_history import current_settings_change, settings_change

    widget, manager = page
    observed = []
    original = widget._service.set_enabled
    def enabled(path, value):
        origin = current_settings_change()
        observed.append((origin.actor, origin.operation_id))
        original(path, value)
    monkeypatch.setattr(widget._service, "set_enabled", enabled)
    def external_skill():
        skill = widget.browser._skills[0]
        skill["source"] = "user"
        skill["native_toggle_supported"] = True
        widget.browser._filter()
    external_skill()
    widget.browser.toggle_button.click()
    wait_loaded(qtbot, widget)
    assert observed[0][0] == "user"
    external_skill()
    with settings_change("agent", task_id="native-task") as origin:
        widget.browser.toggle_button.click()
    wait_loaded(qtbot, widget)
    assert observed[1] == ("agent", origin.operation_id)


def test_skills_preferences_follow_user_reset_scope(bound_page):
    from settings_modules.application_reset import _exclusion
    widget, manager, host = bound_page
    specs = [spec for spec in manager._settings_registry.specs() if spec.owner == "agent_skills"]
    assert len(specs) == 5
    assert all(str(spec.scope) == "user" and _exclusion(spec, manager._settings_registry) is None for spec in specs)
