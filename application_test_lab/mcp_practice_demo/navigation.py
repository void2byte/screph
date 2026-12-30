"""Real program surfaces of the MCP film and the multi-agent scheme window.

Settings, the window which connects an agent, the window «Агенты» with its menu
and Canvas are driven through their real widgets. The menu is
a QToolButton popup with a nested event loop, so its clicks are scheduled
outside the journey generator, as in ``agent_composer``. Scheme scenes change
through the page API; the cursor points at the objects the narration names,
never at the page step buttons.
"""
import json

from PySide6.QtCore import QPointF, QSignalBlocker, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialogButtonBox, QWidget
from shiboken6 import isValid

from ..guided_tour.visibility import PositionedTarget, VisibleTarget
from ..journeys.base import PrerequisiteUnavailable
from .content import PAGE_SCENES


class McpPracticeNavigation:
    def __init__(self, ex):
        self.ex = ex
        self.application = ex.context.application
        self.main = self.application.main_window
        if self.main is None:
            raise PrerequisiteUnavailable("The composed MainWindow is unavailable")
        self.selector = ex.selector
        self.row = self.main.nav_list.currentRow()
        self.geometry, self.window_state, self.visible = (
            self.main.saveGeometry(), self.main.windowState(), self.main.isVisible())
        self.agent_page = None
        self.original_section = None
        self.connection_dialog = None
        self.dialog = None
        self.closed = False
        ex.defer(self.close)

    # -- pacing ----------------------------------------------------------------------
    def hold(self, voice, beats):
        """Spread pointer stops over the current clip; fixed holds without speech."""
        if voice is None:
            return 1.2
        yield self.ex.wait(lambda: voice.audio.player.duration() > 0 or not voice.busy,
                           "Длительность реплики известна", 15)
        duration = voice.audio.player.duration() / 1000
        return max(1.0, duration / (beats + 1)) if duration > 0 else 1.2

    # -- Agent settings and the connection window ------------------------------------
    def open_agent_settings(self):
        index = next((i for i, spec in enumerate(self.main._page_specs)
                      if spec["attr"] == "agent_settings_tab"), -1)
        row = next((i for i, (_item, page_index) in enumerate(self.main._nav_items)
                    if page_index == index), -1)
        if index < 0 or row < 0:
            raise PrerequisiteUnavailable("The Agent settings page is unavailable")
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
        settings_index = tabs.indexOf(self.agent_page.settings_page)
        if tabs.currentIndex() != settings_index:
            tab_bar = tabs.tabBar()
            yield from self.ex.presentation.click(tab_bar, position=lambda: tab_bar.tabRect(settings_index).center())
        self.agent_page.settings_page.ensureWidgetVisible(self.agent_page.external_connection_button)

    def connection(self, voice):
        yield from self.open_agent_settings()
        yield from self.ex.presentation.click(self.agent_page.external_connection_button)
        yield self.ex.wait(lambda: self._connection_dialog() is not None, "Окно «Подключить агента» открыто", 10)
        dialog = self.connection_dialog = self._connection_dialog()
        dialog.raise_()
        dialog.activateWindow()
        self.ex.set_host(dialog)
        yield self.ex.wait(lambda: bool(dialog.details.toPlainText()), "Команда подключения показана", 60)
        hold = yield from self.hold(voice, 4)
        yield from self.ex.presentation.point(dialog.access_label)
        yield self.ex.settle(hold)
        # Nothing is written or opened: the settings of the agents on this computer belong to its user.
        for agent in ("codex", "other"):
            yield from self.ex.presentation.click(dialog.agent_buttons[agent])
            yield from self.ex.presentation.point(dialog.action_button)
            yield self.ex.settle(hold)
        close = dialog.buttons.button(QDialogButtonBox.StandardButton.Close)
        yield from self.ex.presentation.point(close)
        yield self.ex.settle(self.ex.presentation.timing.before_click)
        # The recorder samples its host on a timer and stops on a hidden host:
        # hand the recording to the main window before the dialog disappears.
        self.ex.set_host(self.main)
        QTimer.singleShot(0, lambda: QTest.mouseClick(close, Qt.MouseButton.LeftButton) if isValid(close) else None)
        yield self.ex.wait(lambda: not dialog.isVisible(), "Окно подключения закрыто", 5)

    def _connection_dialog(self):
        dialog = getattr(self.application, "_external_agent_connection_dialog", None)
        return dialog if isinstance(dialog, QWidget) and isValid(dialog) and dialog.isVisible() else None

    # -- Selector, the window «Агенты» and its menu ----------------------------------
    @property
    def button(self):
        return self.selector.agents_button

    @property
    def agents(self):
        return self.selector.ai_agent_workspace.views.history_panel.list

    def show_selector(self):
        self.selector.showMaximized()
        self.selector.raise_()
        self.selector.activateWindow()
        self.ex.set_host(self.selector)
        yield self.ex.settle(.3)

    def open_agents(self):
        yield from self.ex.presentation.click(self.button)
        yield self.ex.wait(lambda: getattr(self.selector, "ai_agent_workspace", None) is not None
                           and self.selector.ai_agent_workspace.isVisible(), "Окно «Агенты» открыто", 20)
        yield self.ex.wait(lambda: self._connected_row() is not None, "Подключённый агент виден в списке", 20)
        self.ex.set_host(self.selector.ai_agent_workspace)

    def close_agents(self):
        self.selector.ai_agent_workspace.close()
        yield from self.show_selector()

    def _connected_row(self):
        tree = self.agents.tree
        groups = (tree.topLevelItem(index) for index in range(tree.topLevelItemCount()))
        return next((group.child(index) for group in groups for index in range(group.childCount())
                     if str(group.child(index).data(0, Qt.ItemDataRole.UserRole)).startswith("agent:")), None)

    def point_agent(self):
        tree = self.agents.tree
        yield from self.ex.presentation.point(
            tree.viewport(), position=lambda: tree.visualItemRect(self._connected_row()).center())

    MENU_HOLD_MAX = 1.5

    def menu(self, *, point=(), choose=None, hold=1.2, voice=None):
        button, menu = self.agents.menu_button, self.agents.menu_button.menu()
        presentation, cursor = self.ex.presentation, self.ex.presentation.cursor
        hold = min(hold, self.MENU_HOLD_MAX)
        # A recorded run froze when a clip ended while this popup's nested loop
        # was running (Windows, media end inside the menu loop). Open the menu
        # only if the clip outlives it; otherwise let the clip finish first.
        if voice is not None and voice.busy:
            player = voice.audio.player
            needed = 2.5 + len(point) * (hold + 1.0) + (2.0 if choose is not None else 1.0)
            if (player.duration() - player.position()) / 1000 < needed:
                yield self.ex.wait(lambda: not voice.busy, "Реплика закончилась до открытия меню окна «Агенты»", 120)
        yield from presentation.point(button)
        yield self.ex.settle(presentation.timing.before_click)

        def open_menu():
            if not self.ex.done and not self.ex.cancel_requested and isValid(button) and button.isVisible():
                QTest.mouseClick(button, Qt.MouseButton.LeftButton)

        # QToolButton runs its popup in a nested loop: click outside the generator.
        QTimer.singleShot(0, open_menu)
        yield self.ex.wait(menu.isVisible, "Меню окна «Агенты» открыто", 10)
        previous = cursor.parentWidget()
        cursor.set_host(menu)
        try:
            for action in point:
                yield from self._point_action(menu, action)
                yield self.ex.settle(hold)
            if choose is not None:
                yield from self._point_action(menu, choose)
                menu.setActiveAction(choose)
                yield self.ex.settle(presentation.timing.before_click)
                done = []

                def activate():
                    try:
                        if isValid(menu) and menu.isVisible():
                            QTest.mouseClick(menu, Qt.MouseButton.LeftButton,
                                             pos=menu.actionGeometry(choose).center())
                    finally:
                        done.append(True)
                QTimer.singleShot(0, activate)
                yield self.ex.wait(lambda: bool(done) and not menu.isVisible(), "Пункт меню окна «Агенты» выбран", 10)
            else:
                QTimer.singleShot(0, lambda: QTest.keyClick(menu, Qt.Key.Key_Escape) if isValid(menu) else None)
                yield self.ex.wait(lambda: not menu.isVisible(), "Меню окна «Агенты» закрыто", 5)
        finally:
            if isValid(cursor) and isValid(previous):
                cursor.set_host(previous)
            if isValid(menu) and menu.isVisible():
                menu.close()

    def _point_action(self, menu, action):
        cursor = self.ex.presentation.cursor
        target = PositionedTarget(menu, lambda: menu.actionGeometry(action).center())
        seconds = cursor.point(lambda: VisibleTarget(target, menu, allow_disabled=True),
                               round(self.ex.presentation.timing.pointer_move * 1000),
                               reduced_motion=self.ex.parameters.get("reduced_motion", False)) / 1000
        yield self.ex.settle(seconds)
        cursor.finish_point()

    # -- Canvas -------------------------------------------------------------------
    def fit_canvas(self):
        self.selector.fit_image_action.trigger()
        yield self.ex.settle(.4)

    def point_canvas(self, box, *, click=False):
        view = self.selector.canvas_view
        center = QPointF(box[0] + box[2] / 2, box[1] + box[3] / 2)
        position = lambda: view.map_canvas_to_widget(center).toPoint()
        if click:
            yield from self.ex.presentation.click(view, position=position)
        else:
            yield from self.ex.presentation.point(view, position=position)

    def annotation_field(self):
        field = self.selector.findChild(QWidget, "MainAnnotationTextEdit")
        return field if field is not None and field.isVisible() else None

    # -- the multi-agent scheme ------------------------------------------------------
    def open_scheme(self, voice=None):
        from ai_agent.ui.mcp_practice import current_mcp_practice

        if current_mcp_practice() is not None:
            raise RuntimeError("The MCP scheme window was already open before the film")
        yield from self.open_agents()
        yield from self.menu(choose=self.agents.practice_action, voice=voice)
        yield self.ex.wait(lambda: current_mcp_practice() is not None and current_mcp_practice().isVisible(),
                           "Окно схемы открыто из окна «Агенты»", 10)
        dialog = self.dialog = current_mcp_practice()
        if dialog.view is None:
            raise PrerequisiteUnavailable("QtWebEngine is unavailable: the scheme shows only its text fallback")
        yield self.ex.wait(lambda: dialog.ready, "Страница схемы загружена", 30)
        yield from self.wait_true("window.mcpPractice && window.mcpPractice.ready === true", "Схема готова")
        locale = "ru" if str(self.ex.parameters.get("narration_locale", "ru-RU")).startswith("ru") else "en"
        dialog.run_script(f"window.mcpPractice.setLocale({json.dumps(locale)})")
        yield from self.wait_true(f"window.mcpPractice.getLocale() === {json.dumps(locale)}", "Язык схемы выбран")
        dialog.setGeometry(self.selector.geometry())
        dialog.raise_()
        dialog.activateWindow()
        self.ex.set_host(dialog)
        yield from self.wait_painted("Схема отрисована в новом размере окна")

    def show(self, surface, *, voice=None):
        dialog = self.dialog
        index = PAGE_SCENES.index(surface)
        dialog.run_script(f"window.mcpPractice.setStep({index})")
        yield from self.wait_true(f"window.mcpPractice.getStep() === {index}", "Сцена схемы выбрана: " + surface)
        yield self.ex.settle(.3)
        targets = yield from self.value("window.mcpPractice.targets().map(id => [id, window.mcpPractice.targetRect(id)])",
                                        "Объекты сцены найдены")
        view = dialog.view
        zoom = view.zoomFactor()
        points = []
        for target, rect in targets:
            if not rect or rect["width"] <= 0 or rect["height"] <= 0:
                raise AssertionError(f"Scene object is not drawn: {surface}/{target}")
            point = (round((rect["x"] + rect["width"] / 2) * zoom), round((rect["y"] + rect["height"] / 2) * zoom))
            if not view.rect().contains(*point):
                raise AssertionError(f"Scene object is outside the visible scheme: {surface}/{target}")
            points.append((target, point))
        hold = yield from self.hold(voice, len(points))
        for _target, (x, y) in points:
            from PySide6.QtCore import QPoint
            yield from self.ex.presentation.point(view, position=lambda x=x, y=y: QPoint(x, y))
            yield self.ex.settle(hold)
        self.ex.final_evidence.setdefault("pointed_objects", []).append(
            {"scene": surface, "targets": [target for target, _ in points]})

    def wait_painted(self, label):
        """QtWebEngine keeps an old frame after the first paint or a resize."""
        view = self.dialog.view
        background = yield from self.value(
            "getComputedStyle(document.body).backgroundColor.match(/\\d+/g).slice(0, 3).map(Number)",
            "Цвет фона схемы прочитан")

        def painted():
            image = view.grab().toImage()
            if image.isNull():
                return False
            ratio = image.devicePixelRatio() or 1
            if abs(image.width() / ratio - view.width()) > 2 or abs(image.height() / ratio - view.height()) > 2:
                return False
            corner = image.pixelColor(int(image.width() * .97), int(image.height() * .97))
            if max(abs(corner.red() - background[0]), abs(corner.green() - background[1]),
                   abs(corner.blue() - background[2])) > 6:
                return False
            colors = {image.pixel(image.width() * i // 16, image.height() * j // 12)
                      for i in range(1, 16) for j in range(1, 12)}
            return len(colors) >= 6
        yield self.ex.wait(painted, label, 30)

    def value(self, expression, label):
        state = {"pending": False, "done": False, "value": None}

        def answer(raw):
            # Qt 6.6 can return '' for JavaScript booleans: pass JSON strings.
            state.update(pending=False, done=True, value=json.loads(raw) if raw else None)

        def probe():
            if state["done"]:
                return True
            if not state["pending"]:
                state["pending"] = True
                self.dialog.run_script(f"JSON.stringify({expression})", answer)
            return False
        yield self.ex.wait(probe, label, 15)
        return state["value"]

    def wait_true(self, expression, label):
        state = {"pending": False, "value": False}

        def answer(raw):
            state.update(pending=False, value=raw == "true")

        def probe():
            if state["value"]:
                return True
            if not state["pending"]:
                state["pending"] = True
                self.dialog.run_script(f"JSON.stringify(Boolean({expression}))", answer)
            return False
        yield self.ex.wait(probe, label, 30)

    # -- restoration -------------------------------------------------------------------
    def close_scheme(self):
        if self.dialog is not None and isValid(self.dialog):
            self.dialog.close()

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.close_scheme()
        agents = getattr(self.selector, "ai_agent_workspace", None)
        if agents is not None and isValid(agents):
            agents.close()
        if self.connection_dialog is not None and isValid(self.connection_dialog):
            self.connection_dialog.close()
        if self.agent_page is not None and self.original_section is not None and isValid(self.agent_page):
            with QSignalBlocker(self.agent_page.tabs):
                self.agent_page.tabs.setCurrentIndex(self.original_section)
        if isValid(self.main):
            self.main.nav_list.setCurrentRow(self.row)
            self.main.restoreGeometry(self.geometry)
            self.main.setWindowState(self.window_state)
            self.main.setVisible(self.visible)
