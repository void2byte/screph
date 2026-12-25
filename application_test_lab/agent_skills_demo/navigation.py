"""Reversible settings interaction on the normally composed MainWindow page."""
from PySide6.QtCore import QCoreApplication, QSignalBlocker, Qt
from PySide6.QtWidgets import QAbstractScrollArea, QSplitter
from shiboken6 import isValid

from ..journeys.base import PrerequisiteUnavailable
from runtime.agent_skills.packages import builtin_entries, verified_text
from .restoration import SkillSettingsRestoration
from .browser_restoration import BrowserPresentationRestoration


class SkillDemoNavigation:
    def __init__(self, ex):
        self.ex = ex
        self.main = ex.context.application.main_window
        if self.main is None:
            raise PrerequisiteUnavailable("The composed MainWindow is unavailable")
        self.row = self.main.nav_list.currentRow()
        self.geometry, self.window_state, self.visible = (
            self.main.saveGeometry(), self.main.windowState(), self.main.isVisible())
        self.page = None
        self.agent_page = None
        self.original_section = None
        self.preview_state = None
        self.closed = False
        self.scrolls = {}
        self.splitters = {}
        self._prepared_surface = None
        ex.defer(self.close)

    def open(self):
        index = next((i for i, spec in enumerate(self.main._page_specs)
                      if spec["attr"] == "agent_settings_tab"), -1)
        if index < 0:
            raise PrerequisiteUnavailable("The agent settings page is unavailable")
        row = next((i for i, (_item, page_index) in enumerate(self.main._nav_items)
                    if page_index == index), -1)
        if row < 0:
            raise RuntimeError("The Agent page is absent from MainWindow navigation")
        self.main.showMaximized()
        self.main.raise_()
        self.main.activateWindow()
        self.ex.set_host(self.main)
        self.main.nav_list.scrollToItem(self.main.nav_list.item(row))
        yield from self.ex.presentation.click(self.main.nav_list.viewport(),
            position=lambda: self.main.nav_list.visualItemRect(self.main.nav_list.item(row)).center())
        self.agent_page = self.main._page_widget_for_attr("agent_settings_tab")
        if self.main.pages.currentWidget() is not self.agent_page:
            raise AssertionError("MainWindow navigation did not open the real Agent page")
        tabs = self.agent_page.tabs
        self.original_section = tabs.currentIndex()
        self.ex.audit.watch("agent_settings_section", tabs.currentIndex)
        page = self.page = self.agent_page.skills_tab
        skill_index = tabs.indexOf(page)
        if skill_index < 0:
            raise PrerequisiteUnavailable("The Skills section is absent from Agent settings")
        tab_bar = tabs.tabBar()
        yield from self.ex.presentation.click(tab_bar,
            position=lambda: tab_bar.tabRect(skill_index).center())
        yield self.ex.wait(lambda: tabs.currentWidget() is page and page.isVisible(),
                           "Навыки открыты в настройках Агента", 8)
        self.preview_state = (page.agent_combo.currentIndex(), page.mode_combo.currentIndex(),
                              page.browser.search.text(), page.browser._selected_path,
                              page.rule_toggle.isChecked())
        self.scrolls = {area: (area.horizontalScrollBar().value(), area.verticalScrollBar().value())
                        for area in page.findChildren(QAbstractScrollArea)}
        self.splitters = {splitter: splitter.sizes() for splitter in page.findChildren(QSplitter)}
        scope = SkillSettingsRestoration(page.settings_manager)
        self.ex.audit.watch("skill_preferences", scope.state)
        self.ex.defer(scope.close)
        self.ex.final_evidence["original_program_mode"] = self.program_mode()
        self.ex.audit.watch("program_mode", self.program_mode)
        # This is a disposable managed demonstration. Clear inherited overrides
        # so its named examples have a deterministic, documented starting point.
        page._service.set_policy("rules", {})
        yield from self.ready()

    def program_mode(self):
        settings = self.main.settings_manager
        return {key: settings.get_setting(key, "general")
                for key in ("selector.app_mode", "cv.app_mode")}

    def ready(self):
        browser = self.page.browser
        yield self.ex.wait(lambda: not browser._busy, "Каталог навыков загружен", 45)
        if browser._error:
            raise RuntimeError("The real skills catalogue failed: " + browser._error)
        if self.page.error_label.text():
            raise RuntimeError(self.page.error_label.text())

    def choose(self, combo, value):
        yield from self.ex.presentation.choose(combo, value)
        yield from self.ready()

    def policy(self, key, value):
        yield from self.choose(self.page.policy_editor.combos[key], value)
        actual = self.page._service.policy_settings()[key]
        self.ex.check("Правило доступности принято: " + key, value, actual, matches=actual == value)

    def select_skill(self, name="gui-visual-targets"):
        browser = self.page.browser
        item = next((browser.skills_list.item(index) for index in range(browser.skills_list.count())
                     if browser.skills_list.item(index).data(Qt.ItemDataRole.UserRole)["name"]
                     == name), None)
        if item is None:
            raise AssertionError(f"The shipped skill is absent from the real page: {name}")
        browser.skills_list.scrollToItem(item)
        yield self.ex.settle(.1)
        yield from self.ex.presentation.click(browser.skills_list.viewport(),
            position=lambda: browser.skills_list.visualItemRect(item).center())
        yield self.ex.wait(lambda: not browser._preview_loading, "Инструкции навыка открыты", 30)
        entries, errors = builtin_entries()
        expected = verified_text(next(entry for entry in entries if entry.name == name), "SKILL.md")
        actual = browser.preview.toPlainText()
        self.ex.check("Показан полный текст встроенного навыка", True, actual == expected,
                      matches=not errors and actual == expected)
        yield from self.ex.presentation.point(browser.preview)

    def catalogue(self, label):
        browser = self.page.browser
        names = sorted(row["name"] for row in browser._skills
                       if row.get("source") == "builtin" and row["enabled"])
        self.ex.final_evidence.setdefault("visible_catalogues", []).append({
            "label": label, "agent": self.page.agent_combo.currentData(),
            "preview_mode": self.page.mode_combo.currentData(), "skills": names})
        return names

    def instructions(self):
        page = self.page
        # Every source change uses the real checkbox and persistence consumer.
        for source, check in page.policy_editor.source_checks.items():
            desired = source == "builtin"
            if check.isChecked() != desired:
                yield from self.ex.presentation.click(check)
                yield from self.ready()
        yield from self.policy("agent_policy", "shared")
        yield from self.policy("mode_policy", "follow_program")
        yield from self.choose(page.agent_combo, "assistant")
        yield from self.choose(page.mode_combo, "gui_automation")
        yield from self.select_skill()
        yield from self.select_skill("gui-tables-grids")
        yield self.ex.settle(self.ex.presentation.timing.region_dwell)
        yield from self.select_skill("gui-indicators-state")
        yield self.ex.settle(self.ex.presentation.timing.region_dwell)
        names = self.catalogue("shared_gui")
        entries, errors = builtin_entries()
        expected = sorted(entry.name for entry in entries if "gui_automation" in entry.modes)
        self.ex.check("Общий набор GUI соответствует поставке", expected, names,
                      matches=not errors and names == expected)

    def roles(self):
        yield from self.policy("agent_policy", "specialized")
        assistant = self.catalogue("specialized_assistant")
        yield from self.ex.presentation.point(self.page.browser.skills_list)
        yield from self.choose(self.page.agent_combo, "code")
        yield from self.select_skill("gui-project-codegen")
        code = self.catalogue("specialized_code")
        entries, errors = builtin_entries()
        if errors:
            raise AssertionError("The shipped skill packages must be intact")
        for role, actual in (("assistant", assistant), ("code", code)):
            expected = sorted(entry.name for entry in entries
                              if role in entry.agents and "gui_automation" in entry.modes)
            self.ex.check("Навыки соответствуют роли: " + role, expected, actual,
                          matches=actual == expected)
        yield from self.ex.presentation.point(self.page.browser.skills_list)

    def modes(self):
        entries, errors = builtin_entries()
        if errors:
            raise AssertionError("The shipped skill packages must be intact")
        code_entries = [entry for entry in entries if "code" in entry.agents]
        yield from self.choose(self.page.mode_combo, "industrial")
        names = self.catalogue("industrial_follow_program")
        expected = sorted(entry.name for entry in code_entries if "industrial" in entry.modes)
        self.ex.check("Промышленный просмотр использует свои знания", expected, names,
                      matches=names == expected)
        gui_only = {entry.name for entry in code_entries
                    if "gui_automation" in entry.modes and "industrial" not in entry.modes}
        excluded = sorted(gui_only & set(names))
        self.ex.check("Промышленный просмотр исключает GUI знания", [], excluded,
                      matches=not excluded)
        yield from self.policy("mode_policy", "all")
        names = self.catalogue("industrial_all_modes")
        expected = sorted(entry.name for entry in code_entries)
        self.ex.check("Все режимы возвращают знания Code", expected, names,
                      matches=names == expected)
        yield from self.policy("mode_policy", "follow_program")

    def prepare(self, surface):
        if surface == "empty_rule":
            yield from self._prepare_empty_rule()
        self._prepared_surface = surface

    def _prepare_empty_rule(self):
        page = self.page
        yield from self.choose(page.agent_combo, "assistant")
        yield from self.choose(page.mode_combo, "gui_automation")
        yield from self.select_skill()
        if not page.rule_toggle.isChecked():
            yield from self.ex.presentation.click(page.rule_toggle)
        editor = page.rule_editor
        if not editor.agent_override.isChecked():
            yield from self.ex.presentation.click(editor.agent_override)
        from ..guided_tour.visibility import reveal_target
        # Present the apply control while the rule editor is still expanded;
        # resetting the rule later may collapse or reflow this source.
        yield from reveal_target(self.ex.presentation, editor.apply_button)

    def empty_rule(self):
        if self._prepared_surface != "empty_rule":
            raise RuntimeError(QCoreApplication.translate(
                "ApplicationTestLabCatalog", "Сцена индивидуального правила навыка не подготовлена"))
        page = self.page
        editor = page.rule_editor
        for check in editor.agent_checks.values():
            if check.isChecked():
                yield from self.ex.presentation.click(check)
        yield from self.ex.presentation.click(editor.apply_button)
        yield from self.ready()
        names = self.catalogue("empty_agents_rule")
        self.ex.check("Пустой список агентов исключил навык", False, "gui-visual-targets" in names,
                      matches="gui-visual-targets" not in names)
        # Applying a rule reloads the real catalogue and clears its selection.
        # Reopen the same rule, then frame its committed state for the accent.
        yield from self.select_skill()
        from ..guided_tour.visibility import reveal_target
        yield from reveal_target(self.ex.presentation, editor.apply_button)

    def reset_rule(self):
        page = self.page
        editor = page.rule_editor
        yield from self.ex.presentation.click(editor.reset_button)
        yield from self.ready()
        self.ex.check("Сброс вернул общую специализацию", {}, page._service.get_rule("screph.gui.visual-targets"),
                      matches=not page._service.get_rule("screph.gui.visual-targets"))

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.page is not None and self.preview_state is not None and isValid(self.page):
            page = self.page
            agent, mode, search, selected, expanded = self.preview_state
            for combo, index in ((page.agent_combo, agent), (page.mode_combo, mode)):
                with QSignalBlocker(combo):
                    combo.setCurrentIndex(index)
            with QSignalBlocker(page.browser.search):
                page.browser.search.setText(search)
            page.rule_toggle.setChecked(expanded)
            self.browser_restoration = BrowserPresentationRestoration(
                page, selected, self.scrolls, self.splitters)
            page.load_config({})
            # set_service clears the transient list before its queued catalogue
            # receipt; restore the selection for that receipt after the reset.
            page.browser._selected_path = selected
            for splitter, sizes in self.splitters.items():
                if isValid(splitter):
                    splitter.setSizes(sizes)
            for area, (x, y) in self.scrolls.items():
                if isValid(area):
                    area.horizontalScrollBar().setValue(x)
                    area.verticalScrollBar().setValue(y)
        if self.agent_page is not None and self.original_section is not None and isValid(self.agent_page):
            with QSignalBlocker(self.agent_page.tabs):
                self.agent_page.tabs.setCurrentIndex(self.original_section)
        if isValid(self.main):
            self.main.nav_list.setCurrentRow(self.row)
            self.main.restoreGeometry(self.geometry)
            self.main.setWindowState(self.window_state)
            self.main.setVisible(self.visible)
