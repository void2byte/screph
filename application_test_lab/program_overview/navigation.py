"""Bounded navigation through the real UI surfaces used by the program overview."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QCoreApplication, QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QAbstractScrollArea,
    QApplication,
    QMainWindow,
    QSplitter,
    QTabWidget,
    QWidget,
)
from shiboken6 import isValid

from ..guided_tour.saved_project import BUNDLED, copy_snapshot
from ..journeys.base import PrerequisiteUnavailable
from ..journeys.save_context import preserve_save_context


class OverviewNavigation:
    """Present product-owned surfaces and the shared lighting exercise."""

    _SURFACES = (
        "workspace",
        "capture",
        "canvas",
        "relations",
        "processing",
        "features",
        "inspector",
        "sequences",
        "datasets",
        "training",
        "agent",
        "code",
        "runtime",
        "voice",
        "help",
        "conclusion",
    )

    def __init__(self, ex):
        self._lighting = None
        self.ex = ex
        self.selector = ex.selector
        self.main_window = ex.context.application.main_window
        if self.main_window is None:
            raise PrerequisiteUnavailable("Главное окно Screph недоступно")

        self.descriptor: Path | None = None
        self._owned_windows: list[QWidget] = []
        self._window_state: dict[QWidget, tuple[bool, object, object]] = {}
        self._tab_state: dict[QTabWidget, int] = {}
        self._help_mode_state: dict[QWidget, bool] = {}
        self._scroll_state: dict[QAbstractScrollArea, tuple[int, int]] = {}
        self._splitter_state: dict[QSplitter, list[int]] = {}
        self._main_nav_row = self.main_window.nav_list.currentRow()
        self._selector_state = self.selector.saveState()
        self._learning_active = bool(self.selector.learning_workspace.active)
        self._prepared_surface: str | None = None
        self._agent_window: QWidget | None = None
        self._agent_window_borrowed = False
        self._tools_expanded = None
        self._capture_source_type = None
        self.capture_scope = None

        # The normal project loader updates Canvas identity and DataManager's
        # durable destination/artifact context. Preserve that complete owner
        # state so a following demonstration cannot inherit our copied project.
        preserve_save_context(ex)
        self._remember_window(self.main_window)
        self._remember_tabs(self.selector)
        self._remember_scrolls(self.selector)
        self._remember_splitters(self.selector)
        ex.defer(self.close)

    def show(self, surface: str):
        """Navigate to one allowlisted surface and yield cooperative waits."""

        if surface not in self._SURFACES:
            raise ValueError(f"Неизвестная поверхность обзора: {surface}")
        handler = getattr(self, f"_show_{surface}")
        yield from handler()

    def prepare(self, surface: str):
        """Open the real surface before narration; leave its details for speech."""
        from ..lighting_demo.content import SCENES as LIGHTING_SCENES
        if surface in {scene.surface for scene in LIGHTING_SCENES}:
            if self._lighting is None:
                from ..lighting_demo.navigation import LightingWalkthrough
                self._lighting = LightingWalkthrough(self)
            yield from self._lighting.prepare(surface)
            self._prepared_surface = surface
            return
        if self._lighting is not None and self._lighting.finished:
            self._lighting.close()
        if surface == "processing":
            # Populate the result gallery before the short comparison clip.
            from .saved_mask import saved_mask_preview
            yield from saved_mask_preview(self)
        yield from self.show(surface)
        if surface == "features":
            from .feature_metadata import feature_metadata
            yield from feature_metadata(self, "owner")
            yield from self.show(surface)
        # Reveal the first narrated control before starting the clip. Dock
        # expansion and scrolling must not consume its opening sentence.
        from .cues import CUES
        from .targets import resolve_target
        from ..guided_tour.visibility import reveal_target
        target = yield from resolve_target(self, CUES[surface][0][1])
        if target is None:
            raise RuntimeError(QCoreApplication.translate(
                "ApplicationTestLabCatalog", "Первый элемент сцены обзора недоступен: {scene}").format(scene=surface))
        yield from reveal_target(self.ex.presentation, target, allow_disabled=True)
        self._prepared_surface = surface

    def present(self, surface: str):
        if surface != self._prepared_surface:
            raise RuntimeError(f"Overview scene was not prepared: {surface}")
        if surface.startswith("lighting_") and self._lighting is not None:
            return (yield from self._lighting.present(surface))
        from .cues import present_cues
        return (yield from present_cues(self, surface))

    def _show_workspace(self):
        if self.descriptor is None:
            self.descriptor, _snapshot = copy_snapshot(
                BUNDLED, self.ex.output / "project"
            )
            from .capture_scope import ProjectCaptureScope
            self.capture_scope = ProjectCaptureScope(self.ex)
            if not self.capture_scope.load_project(self.descriptor):
                raise RuntimeError("Сохранённый проект Canvas не загрузился")
            yield self.ex.wait(
                lambda: self.ex.canvas.image_source is not None
                and bool(self.ex.canvas.elements_map)
                and bool(self.ex.canvas.features_map),
                "Canvas загрузил изображение, разметку и признаки обзорного проекта",
                20,
            )
        self._activate_selector()
        yield from self._fit_canvas()

    def _show_capture(self):
        self._select_capture_page(self.selector.screen_capture_widget)
        yield self.ex.settle(.2)

    def show_capture_scope(self):
        """Select the screen source before presenting its scope controls."""
        from ..demo_choices import choose_combo
        capture = self.selector.screen_capture_widget.controller
        source = capture.source_controller
        if (capture.is_recording() or capture.is_paused()
                or capture.playback_controller.is_playing or source.is_stream_active
                or source.has_active_media_import() or source.is_media_update_pending):
            raise PrerequisiteUnavailable(QCoreApplication.translate(
                "ApplicationTestLabCatalog", "Обзор области захвата требует неактивный источник"))
        settings = capture.model.capture_settings
        if self._capture_source_type is None:
            self._capture_source_type = settings.source_settings.source_type
        panel = capture.view.ui_manager.source_panel
        if settings.source_settings.source_type != "screen":
            yield from choose_combo(self.ex.presentation, panel.source_type_combo,
                                    "screen", move=self.ex.presentation.point)
        yield self.ex.wait(lambda: panel.scope_picker.scope_combo.isVisible(),
                           QCoreApplication.translate("ApplicationTestLabCatalog",
                                                      "Показана область экранного захвата"), 8)

    def restore_capture_source(self):
        if self._capture_source_type is not None:
            settings = self.selector.screen_capture_widget.controller.model.capture_settings
            original = self._capture_source_type
            settings.update_source_settings(source_type=original)
            self._capture_source_type = None

    def _show_canvas(self):
        self._activate_selector()
        self.selector.capture_dock.hide()
        yield from self._fit_canvas()

    def _show_relations(self):
        self._activate_selector()
        info = self.selector.info_panel_widget
        info.tabs.setCurrentWidget(info.elements_tab)
        info.element_tree_tabs.setCurrentWidget(info.graph_block)
        self.selector.info_dock_tabs.show_information()
        yield self.ex.settle(.2)

    def _show_processing(self):
        self._select_capture_page(self.selector.cv_panel_scroll)
        yield self.ex.settle(.2)

    def _show_features(self):
        self._select_capture_page(self.selector.feature_assets_review_widget)
        yield self.ex.settle(.2)

    def _show_inspector(self):
        inspector = self.selector.image_analysis_widget
        self._select_capture_page(inspector)
        inspector.show_tone_profile()
        yield self.ex.settle(.2)

    def _show_sequences(self):
        self._activate_selector()
        binder = self.selector.sequence_dock_tab_binder
        if binder is None:
            raise PrerequisiteUnavailable("Модуль последовательностей кадров недоступен")
        binder.activate()
        yield self.ex.wait(
            lambda: binder.is_active,
            "Открыта вкладка последовательностей кадров",
            10,
        )

    def _show_datasets(self):
        workspace = self._show_learning_page()
        sizes = workspace.learning_splitter.sizes()
        total = max(2, sum(sizes))
        workspace.learning_splitter.setSizes([total * 2 // 3, total // 3])
        yield self.ex.settle(.2)

    def _show_training(self):
        workspace = self._show_learning_page()
        sizes = workspace.learning_splitter.sizes()
        total = max(2, sum(sizes))
        workspace.learning_splitter.setSizes([total // 3, total * 2 // 3])
        yield self.ex.settle(.2)

    def _show_agent(self):
        from ai_agent.ui.selector_integration import open_selector_agent_workspace
        from ai_agent.ui.workspace import AgentWorkspaceWindow

        existing = getattr(self.selector, "ai_agent_workspace", None)
        if isinstance(existing, AgentWorkspaceWindow) and isValid(existing):
            if existing.docked:
                existing.chat_tab.settle()  # Out of the right panel, still hidden.
            self._remember_window(existing)
            # A borrowed workspace may contain a live conversation and its own
            # invocation context. Display it without rebinding that state.
            window = existing
            self._agent_window_borrowed = True
        else:
            self.ex.preserve_setting("ai_agent.enabled", True)
            window = open_selector_agent_workspace(self.selector)
            self._agent_window_borrowed = False
        if window is None:
            raise RuntimeError("Штатное окно агента не открылось")
        if window is not existing:
            self._own(window)
        self._agent_window = window
        self._remember_tabs(window)
        self._remember_scrolls(window)
        # Selecting a view does not rebind a borrowed conversation. Restore the
        # original tab on close, and point at its real model/composer controls.
        views = window.views
        for index in range(views.tabs.count()):
            if views.tabs.widget(index).isAncestorOf(views.task_edit):
                views.tabs.setCurrentIndex(index)
                break
        self._maximize_host(window)
        yield self.ex.settle(.2)

    def _present_agent(self):
        from ai_agent.chat.transient_images import AgentImageError
        from ..agent_composer import activate_composer_action

        window = self._agent_window
        if window is None:
            raise RuntimeError("Окно агента не подготовлено")
        attachment = window.views.frame_attachment
        if not attachment.isVisible():
            return [{"target": "agentAttachCanvasFrame", "action": "unavailable"}]
        yield from self._point(window.views.composer_menu_button)
        evidence = [{"target": "agentAttachCanvasFrame", "action": "point"}]
        if self._agent_window_borrowed or attachment.frame is not None:
            # Never overwrite a user's pending attachment or conversation.
            if attachment.description.isVisible():
                yield from self._point(attachment.description)
            evidence.append({"target": "agentAttachCanvasFrame", "action": "borrowed_state_preserved"})
            return evidence
        try:
            window.runtime._require_canvas_image_policy()
        except AgentImageError:
            evidence.append({"target": "agentAttachCanvasFrame", "action": "policy_unavailable"})
            return evidence
        yield from activate_composer_action(self.ex, window, attachment.capture_action, present=True)
        if attachment.frame is None:
            yield from self._point(attachment.description)
            evidence.append({"target": "agentAttachCanvasFrame", "action": "frame_unavailable"})
            return evidence
        yield from self._point(attachment.thumbnail)
        yield from self._point(attachment.description)
        evidence.append({"target": "agentAttachCanvasFrame", "action": "local_preview"})
        return evidence

    def _show_code(self):
        from ide_interaction.codegen.editor_host.monaco_widget import (
            inspect_monaco_widget_prerequisites,
        )
        from ide_interaction.codegen.workspace_entry import open_codegen_workspace_file

        prerequisites = inspect_monaco_widget_prerequisites()
        if not prerequisites.ready_for_runtime:
            raise PrerequisiteUnavailable(
                "Screph Code требует готовые QtWebEngine и ресурсы Monaco"
            )
        if self.descriptor is None:
            raise RuntimeError("Проект обзора ещё не подготовлен")
        root = self.descriptor.parent
        window = open_codegen_workspace_file(
            root,
            self.descriptor,
            project_json=self.descriptor,
            settings_manager=self.selector.settings_manager,
        )
        self._own(window)
        self._maximize_host(window)
        editor = window.codegen_widget.editor_session_controller
        yield self.ex.wait(
            lambda: editor.host.bridge.is_ready
            and editor.host.bridge.applied_configuration
            and editor.is_bound_to_path(self.descriptor),
            "Screph Code открыл descriptor обзорного проекта",
            45,
        )

    def _show_runtime(self):
        from screen_selector.selector.application import external_tool_service

        existing = getattr(self.selector, "_run_inspection_window", None)
        if isinstance(existing, QMainWindow) and isValid(existing):
            self._remember_window(existing)
            # The product opener may close a borrowed window whose script or
            # project differs from this copied example. Preserve that session.
            window = existing
        else:
            external_tool_service.open_run_inspection(self.selector.action_handler)
            window = getattr(self.selector, "_run_inspection_window", None)
        if not isinstance(window, QMainWindow):
            raise PrerequisiteUnavailable("Окно запуска и проверки недоступно")
        if window is not existing:
            self._own(window)
        self._maximize_host(window)
        yield self.ex.settle(.2)

    def _show_voice(self):
        self._activate_selector()
        panel = self.selector.tools_panel
        targets = (panel.voice_annotate_btn, panel.agent_voice_task_btn)
        if not all(target.isVisible() for target in targets):
            raise PrerequisiteUnavailable("Кнопки голосовой работы скрыты настройками")
        yield self.ex.settle(.2)

    def _show_help(self):
        docs = self._open_main_page("documentation_tab")
        self._maximize_host(self.main_window)
        yield self.ex.wait(
            lambda: bool(docs._tree_items)
            and docs.nav_tree.topLevelItemCount() > 0,
            "Главная страница документации готова",
            10,
        )

    def _show_conclusion(self):
        yield from self._show_canvas()

    def _fit_canvas(self):
        yield self.ex.settle(0.2)
        image = self.ex.canvas.image_source.image
        viewport = self.selector.active_scroll_area.viewport()
        scale = 0.92 * min(viewport.width() / image.width(),
                           viewport.height() / image.height())
        self.ex.scene.view.set_scale_factor(scale)

    def _select_capture_page(self, page: QWidget) -> None:
        self._activate_selector()
        tabs = self.selector.capture_tabs
        if tabs.indexOf(page) < 0:
            raise PrerequisiteUnavailable(
                f"Модуль {page.objectName() or type(page).__name__} не зарегистрирован"
            )
        self.selector.capture_dock.show()
        tabs.setCurrentWidget(page)

    def _show_learning_page(self):
        self._activate_selector()
        workspace = self.selector.learning_workspace
        page = workspace.learning_page
        tabs = self.selector.capture_tabs
        if tabs.indexOf(page) < 0:
            raise PrerequisiteUnavailable("Модуль датасетов и обучения недоступен")
        self.selector.capture_dock.show()
        # The overview shows the composed module without opening a dataset or
        # starting its project-scope lifecycle.
        with QSignalBlocker(tabs):
            tabs.setCurrentWidget(page)
        binder = getattr(self.selector, "sequence_dock_tab_binder", None)
        if binder is not None:
            binder.sync()
        return workspace

    def _open_main_page(self, attr: str) -> QWidget:
        page_index = next(
            (index for index, spec in enumerate(self.main_window._page_specs)
             if spec["attr"] == attr),
            -1,
        )
        if page_index < 0:
            raise PrerequisiteUnavailable(f"Страница главного окна недоступна: {attr}")
        row = next(
            (row for row, (_item, index) in enumerate(self.main_window._nav_items)
             if index == page_index),
            -1,
        )
        if row < 0:
            raise RuntimeError(f"Страница не включена в навигацию: {attr}")
        self.main_window.nav_list.scrollToItem(self.main_window.nav_list.item(row))
        self.main_window.nav_list.setCurrentRow(row)
        page = self.main_window._page_widget_for_attr(attr)
        if not isinstance(page, QWidget):
            raise RuntimeError(f"Главное окно не создало страницу: {attr}")
        self._remember_tabs(page)
        self._remember_scrolls(page)
        if attr == "documentation_tab":
            self._select_saved_help(page)
            page.content_tabs.setCurrentWidget(page.help_page)
        return page

    def _select_saved_help(self, page) -> None:
        self._help_mode_state.setdefault(page, page.interactive_button.isChecked())
        page.saved_button.click()

    def _restore_help_modes(self) -> None:
        for page, online in self._help_mode_state.items():
            if isValid(page):
                (page.interactive_button if online else page.saved_button).click()
        self._help_mode_state.clear()

    def _activate_selector(self) -> None:
        self._hide_previous_auxiliary_host(self.selector)
        self.ex.set_host(self.selector)
        self.selector.showMaximized()
        self.selector.raise_()
        self.selector.activateWindow()

    def _maximize_host(self, window: QWidget) -> None:
        self._hide_previous_auxiliary_host(window)
        self.ex.set_host(window)
        window.showMaximized()
        window.raise_()
        window.activateWindow()

    def _hide_previous_auxiliary_host(self, next_host: QWidget) -> None:
        previous = getattr(self.ex, "host", None)
        if (not isinstance(previous, QWidget) or not isValid(previous)
                or previous in (next_host, self.selector, self.main_window)):
            return
        if previous in self._owned_windows or previous in self._window_state:
            # A top-level Qt child remains above its parent after raise_().
            # Borrowed windows are restored from _window_state in close().
            previous.hide()

    def _point(self, widget: QWidget, *, allow_disabled=False):
        yield self.ex.settle(0.25)
        target = widget
        if not allow_disabled:
            while target is not None and not target.isEnabled():
                target = target.parentWidget()
        if target is None:
            raise RuntimeError(
                "Поверхность обзора отключена и не имеет видимого контейнера: "
                + (widget.objectName() or type(widget).__name__)
            )
        if allow_disabled:
            yield from self.ex.presentation.point(target, allow_disabled=True)
        else:
            yield from self.ex.presentation.point(target)
        if not widget.isVisible():
            raise RuntimeError(
                "Поверхность обзора не появилась в кадре: "
                + (widget.objectName() or type(widget).__name__)
            )
        yield self.ex.settle(0.2)

    def _own(self, window: QWidget) -> None:
        if window not in self._owned_windows:
            self._owned_windows.append(window)

    def expand_tools(self):
        """Show the real compact toolbar's controls without saving preferences."""
        from screen_selector.selector.ui.tools.panel_components import compact
        panel = self.selector.tools_panel
        if self._tools_expanded is None:
            self._tools_expanded = panel.tool_preferences.expanded
        panel.tool_preferences.expanded = True
        compact.refresh(panel)

    def _remember_window(self, window: QWidget) -> None:
        if window not in self._window_state:
            self._window_state[window] = (
                window.isVisible(),
                window.saveGeometry(),
                window.windowState(),
            )

    def _remember_tabs(self, root: QWidget) -> None:
        widgets = [root] if isinstance(root, QTabWidget) else root.findChildren(QTabWidget)
        for tabs in widgets:
            self._tab_state.setdefault(tabs, tabs.currentIndex())

    def _remember_scrolls(self, root: QWidget) -> None:
        for area in root.findChildren(QAbstractScrollArea):
            self._scroll_state.setdefault(
                area,
                (area.horizontalScrollBar().value(), area.verticalScrollBar().value()),
            )

    def _remember_splitters(self, root: QWidget) -> None:
        for splitter in root.findChildren(QSplitter):
            self._splitter_state.setdefault(splitter, splitter.sizes())

    def close(self) -> None:
        """Restore presentation state and close only auxiliary windows we created."""

        self._restore_help_modes()
        if not isValid(self.selector):
            return
        self.restore_capture_source()
        if getattr(self, "_tools_expanded", None) is not None:
            from screen_selector.selector.ui.tools.panel_components import compact
            panel = self.selector.tools_panel
            panel.tool_preferences.expanded = self._tools_expanded
            compact.refresh(panel)
            self._tools_expanded = None
        self.ex.set_host(self.selector)
        for window in reversed(self._owned_windows):
            if isValid(window):
                window.close()
        self._owned_windows.clear()
        # Flush pending native maximize/hide notifications before restoring
        # borrowed windows; otherwise a late notification can overwrite state.
        QApplication.processEvents()

        for tabs, index in self._tab_state.items():
            if isValid(tabs) and 0 <= index < tabs.count():
                tabs.setCurrentIndex(index)
        binder = getattr(self.selector, "sequence_dock_tab_binder", None)
        if binder is not None:
            binder.sync()
        learning = self.selector.learning_workspace
        if self._learning_active and not learning.active:
            learning.activate(open_canvas_sample=False)
        elif not self._learning_active and learning.active:
            learning.deactivate()
        for splitter, sizes in self._splitter_state.items():
            if isValid(splitter):
                splitter.setSizes(sizes)
        for area, values in self._scroll_state.items():
            if isValid(area):
                area.horizontalScrollBar().setValue(values[0])
                area.verticalScrollBar().setValue(values[1])

        self.selector.restoreState(self._selector_state)
        if 0 <= self._main_nav_row < self.main_window.nav_list.count():
            self.main_window.nav_list.setCurrentRow(self._main_nav_row)
        for window, (visible, geometry, state) in self._window_state.items():
            if not isValid(window):
                continue
            window.restoreGeometry(geometry)
            window.setWindowState(state)
            if visible:
                # A hidden formerly-maximized top-level can reinstate its old
                # native state on show(). Use the explicit original show mode.
                if state & Qt.WindowState.WindowFullScreen:
                    window.showFullScreen()
                elif state & Qt.WindowState.WindowMaximized:
                    window.showMaximized()
                elif state & Qt.WindowState.WindowMinimized:
                    window.showMinimized()
                else:
                    window.showNormal()
            else:
                window.hide()
        QApplication.processEvents()


__all__ = ["OverviewNavigation"]
