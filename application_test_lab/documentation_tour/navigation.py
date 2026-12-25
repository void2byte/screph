"""Bounded visits to real product windows and disposable authoring fixtures."""
from __future__ import annotations

from pathlib import Path
import os

from PySide6.QtCore import QCoreApplication, QPoint, QSignalBlocker
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QSplitter
from shiboken6 import isValid

from screen_selector.selector.domain.image_source import CanvasImageSource

from ..guided_tour.saved_project import BUNDLED, copy_snapshot
from ..demo_timing import emit_timing
from ..journeys.base import PrerequisiteUnavailable
from ..program_overview.navigation import OverviewNavigation
from .content import SCENES
from .interaction_mode import InteractionModeWalkthrough


def _project_media_crop(dialog) -> list[int]:
    """Return the visible project table and minimap in window source pixels."""
    splitter = dialog.tabs.parentWidget()
    if not isinstance(splitter, QSplitter) or not splitter.isVisible():
        raise RuntimeError("Основная область менеджера проектов не видна")
    origin = splitter.mapTo(dialog, QPoint(0, 0))
    dpr = dialog.devicePixelRatioF()
    left, top = round(origin.x() * dpr), round(origin.y() * dpr)
    right = round((origin.x() + splitter.width()) * dpr)
    bottom = round((origin.y() + splitter.height()) * dpr)
    if left < 0 or top < 0 or right <= left or bottom <= top:
        raise RuntimeError("Основная область менеджера проектов имеет неверную геометрию")
    return [left, top, right - left, bottom - top]


class DocumentationNavigation(OverviewNavigation):
    _SURFACES = tuple(scene.surface for scene in SCENES)

    def __init__(self, ex):
        self._project_dialog = None
        self._history_menu = None
        self._graph_original = None
        self._graph_mode_index = None
        self._graph_dialog = None
        self._interaction_mode = InteractionModeWalkthrough(self)
        super().__init__(ex)

    def show(self, surface):
        if surface not in self._SURFACES:
            raise ValueError(f"Unknown documentation surface: {surface}")
        yield from getattr(self, f"_show_{surface.replace('-', '_')}")()

    def prepare(self, surface):
        """Prepare this route's surfaces independently of overview speech cues."""
        yield from self.show(surface)
        self._prepared_surface = surface

    def _show_main_window(self):
        # Account cards can contain real profile data; the general page gives
        # the same shell and navigation without exposing an account.
        page = self._open_main_page("settings_tab")
        self._maximize_host(self.main_window)
        yield from self._point(self.main_window.nav_list)
        if not page.isVisible():
            raise RuntimeError("Главная страница настроек не видна")

    def _show_program_modes(self):
        page = self._open_main_page("settings_tab")
        page.focus_program_mode_section()
        self._maximize_host(self.main_window)
        yield from self._point(page.program_mode_tab)

    def _show_settings(self):
        self._open_main_page("settings_tab")
        self._maximize_host(self.main_window)
        yield from self._point(self.main_window.search_widget)
        yield from self._point(self.main_window.nav_list)

    def _show_simplified_mode(self):
        yield from self._interaction_mode.prepare()

    def _show_manual_control(self):
        yield from self._interaction_mode.prepare()

    def _show_projects(self):
        from screen_selector.selector.project_io.dialog import ProjectManagerDialog
        from screen_selector.selector.project_io.table_model import ENTRY_ROLE

        if self.descriptor is None:
            self.descriptor, _snapshot = copy_snapshot(
                BUNDLED, self.ex.output / "project"
            )
        if self.descriptor is None:
            raise RuntimeError("Учебный проект не подготовлен")
        self._activate_selector()
        if any(isinstance(widget, ProjectManagerDialog)
               for widget in QApplication.topLevelWidgets()):
            raise PrerequisiteUnavailable("Менеджер проектов уже открыт")
        handler = self.selector.action_handler
        original_root = handler.default_save_dir
        try:
            # The real manager accepts a path relative to the application cwd.
            # Show that valid path instead of exposing the developer's home and
            # checkout name in the public illustration.
            try:
                display_root = os.path.relpath(self.descriptor.parent, Path.cwd())
            except ValueError:  # A deliberately selected workspace on another drive.
                display_root = str(self.descriptor.parent)
            handler.default_save_dir = display_root
            yield from self.ex.presentation.click(self.selector.tools_panel.load_btn)
        finally:
            handler.default_save_dir = original_root
        dialog = next((widget for widget in QApplication.topLevelWidgets()
                       if isinstance(widget, ProjectManagerDialog)), None)
        if dialog is None:
            raise RuntimeError("Менеджер учебного проекта не создался")
        self._project_dialog = dialog
        self._own(dialog)
        yield self.ex.wait(lambda: dialog.isVisible(),
                           "Менеджер учебного проекта открыт", 8)
        self._maximize_host(dialog)
        model = dialog.projects_tree.model()

        def teaching_index():
            for row in range(model.rowCount()):
                index = model.index(row, 0)
                entry = index.data(ENTRY_ROLE)
                open_path = getattr(entry, "open_path", "")
                if (open_path and Path(open_path).resolve()
                        == self.descriptor.resolve()):
                    return index
            return None

        yield self.ex.wait(
            lambda: teaching_index() is not None,
            "Учебный проект показан в менеджере", 10,
        )
        index = teaching_index()
        dialog.projects_tree.setCurrentIndex(index)
        dialog.projects_tree.scrollTo(index)
        yield from self._point(dialog.projects_tree)
        yield self.ex.settle(0.05)
        emit_timing(self.ex, "action_complete", action="project_visible",
                    media_crop=_project_media_crop(dialog))

    def _show_history(self):
        self._close_project_dialog()
        self._activate_selector()
        scene = self.ex.scene
        image = QImage(str(self.descriptor.parent / "test-images" / "original.png"))
        if image.isNull():
            raise RuntimeError("Учебное изображение проекта не читается")
        scene.canvas.set_image_source(CanvasImageSource.from_qimage(image))
        viewport = self.selector.active_scroll_area.viewport()
        scene.view.set_scale_factor(0.9 * min(
            viewport.width() / image.width(), viewport.height() / image.height(),
        ))
        subject = scene.add("element", (75, 80, 165, 145), name="Учебная рамка")
        scene.tool("select")
        scene.click(120, 112)
        if scene.canvas.selection_subject != subject:
            raise RuntimeError("Учебная рамка не выбрана на Canvas")
        before = scene.history.stack.index()
        with scene.accept_geometry_change():
            scene.press(120, 112)
            scene.move(144, 128, held=True)
            scene.release(144, 128)
        yield self.ex.wait(
            lambda: scene.history.stack.index() == before + 1,
            "Перемещение учебной рамки появилось в истории", 8,
        )
        navigator = self.selector.history_navigator_widget
        if not navigator.history_button.isEnabled():
            raise RuntimeError("История Canvas не содержит доступных состояний")
        menu = navigator.history_menu
        self._history_menu = menu
        yield from self._point(navigator.history_button)
        # This scene presents the menu's states, not the mechanics of opening
        # a QToolButton. popup() is the non-blocking native menu API; InstantPopup
        # mouseClick enters a nested loop which can retain a live-journey tick.
        menu.popup(navigator.history_button.mapToGlobal(
            QPoint(0, navigator.history_button.height())))
        yield self.ex.wait(lambda: menu.isVisible() and len(menu.actions()) > 2,
                           "Список состояний Canvas открыт", 8)
        self.ex.set_host(menu)
        emit_timing(self.ex, "action_complete", target="selectorHistoryStateButton",
                    action="history_menu_open")

    def _show_processing_graph(self):
        from screen_selector.cv.panel.constants import MODE_KEY_ROLE, UI_MODE_PIPELINE_GRAPH
        from screen_selector.cv.panel.mode import update_visible_groups_for_mode
        from screen_selector.cv.pipeline.method_graph_ui.snippets import (
            build_method_flow_snippet_package,
        )
        from screen_selector.cv.pipeline.method_graph_ui.models import (
            GraphSpec, set_graph_node_layout_size,
        )

        self._close_history_menu()
        self._select_capture_page(self.selector.cv_panel_scroll)
        panel = self.selector.cv_panel_widget
        host = getattr(getattr(panel, "pipeline_editor", None), "graph_host", None)
        if host is None:
            raise PrerequisiteUnavailable("Редактор графа обработки недоступен")
        self._graph_original = host.get_graph_spec()
        self._graph_mode_index = panel.mode_box.currentIndex()
        graph_index = panel.mode_box.findData(UI_MODE_PIPELINE_GRAPH, MODE_KEY_ROLE)
        if graph_index < 0:
            raise PrerequisiteUnavailable("Режим графа обработки недоступен")
        with QSignalBlocker(panel.mode_box):
            panel.mode_box.setCurrentIndex(graph_index)
        update_visible_groups_for_mode(panel)
        package = build_method_flow_snippet_package("preprocess_canny_contours")
        if package is None:
            raise PrerequisiteUnavailable("Учебный фрагмент графа недоступен")
        # The reusable snippet's compact positions overlap expanded port cards.
        # Store the layout in the fixture through the graph's normal layout contract.
        titles = {
            'source_image': QCoreApplication.translate('ApplicationTestLabCatalog', 'Входное изображение'),
            'result_output': QCoreApplication.translate('ApplicationTestLabCatalog', 'Выход результата'),
        }
        for index, node in enumerate(package.nodes):
            if node.node_type in titles:
                node.title = titles[node.node_type]
            node.position = (index * 540.0, 0.0)
            set_graph_node_layout_size(node, (460.0, 300.0))
        # Present a complete temporary authored graph. Pasting a snippet into
        # the startup graph would reuse already connected source/result nodes.
        prepared = GraphSpec(nodes=list(package.nodes), edges=list(package.edges),
                             cv_mode=self._graph_original.cv_mode, execution_family="frame")
        # Keep persistence and automatic CV listeners out of this fixture.
        with QSignalBlocker(host):
            host.hydrate_graph_spec(prepared)
        graph = host.get_graph_spec()
        if not any(node.node_type == "canny" for node in graph.nodes) or not graph.edges:
            raise RuntimeError("Граф не содержит операцию Canny и связи")
        workspace = panel.pipeline_editor
        existing = getattr(panel, "_pipeline_stage_gallery_window", None)
        if existing is not None and isValid(existing) and existing.isVisible():
            raise PrerequisiteUnavailable("Полноразмерный редактор графа уже открыт")
        if existing is not None and isValid(existing):
            self._remember_window(existing)
        yield from self.ex.presentation.click(workspace.graph_stage_gallery_btn)
        dialog = getattr(panel, "_pipeline_stage_gallery_window", None)
        if dialog is None or not isValid(dialog):
            raise RuntimeError("Полноразмерный редактор графа не открылся")
        self._graph_dialog = dialog
        if dialog is not existing:
            self._own(dialog)
        self._maximize_host(dialog)
        previous = None

        def layout_ready():
            nonlocal previous
            viewport = host.graph_view.view.viewport()
            geometry = (viewport.size(), viewport.visibleRegion().boundingRect())
            ready = (dialog.isAncestorOf(host) and viewport.isVisible()
                     and viewport.visibleRegion().contains(viewport.rect())
                     and geometry == previous)
            previous = geometry
            return ready

        yield self.ex.wait(layout_ready, "Полноразмерный граф получил видимый viewport", 8)
        yield from self._point(host.graph_view.view)
        host.graph_view.fit_to_graph()
        yield self.ex.settle(0.2)
        self.assert_processing_graph_visible()

    def present(self, surface):
        if surface != self._prepared_surface:
            raise RuntimeError(f"Documentation scene was not prepared: {surface}")
        yield self.ex.settle(0.05)
        if surface in ("simplified-mode", "manual-control"):
            return (yield from self._interaction_mode.present(surface == "simplified-mode"))
        if surface == "projects":
            dialog = self._project_dialog
            return [{"target": dialog.projects_tree.objectName() or "projects_tree",
                     "action": "project_visible", "rows": dialog.projects_tree.model().rowCount()}]
        if surface == "history":
            return [{"target": "selectorHistoryStateButton", "action": "history_menu_open",
                     "states": self.selector.history_navigator_widget.model.rowCount()}]
        if surface == "processing-graph":
            host = self.selector.cv_panel_widget.pipeline_editor.graph_host
            host.graph_view.fit_to_graph()
            yield self.ex.settle(0.2)
            geometry = self.assert_processing_graph_visible()
            graph = host.get_graph_spec()
            return [{"target": "CVGraphAddMethod", "action": "authored_graph_visible",
                     "nodes": len(graph.nodes), "edges": len(graph.edges), **geometry}]
        return []

    def assert_processing_graph_visible(self):
        """Fail closed on the real mapped cards, including at final capture."""
        dialog = getattr(self, "_graph_dialog", None)
        if dialog is not None and (not dialog.isVisible() or self.ex.host is not dialog):
            raise RuntimeError("Полноразмерный граф не является текущим окном записи")
        graph = self.selector.cv_panel_widget.pipeline_editor.graph_host.graph_view
        view = graph.view
        viewport = view.viewport()
        bounds = graph.scene.itemsBoundingRect()
        mapped = view.mapFromScene(bounds).boundingRect()
        visible = viewport.visibleRegion()
        if (not bounds.isValid() or not viewport.isVisible() or mapped.isEmpty()
                or not visible.contains(mapped)):
            raise RuntimeError(f"Карточки графа обрезаны: mapped={mapped}, visible={visible.boundingRect()}")
        rect = lambda value: [value.x(), value.y(), value.width(), value.height()]
        return {"mapped_bounds": rect(mapped), "visible_bounds": rect(visible.boundingRect())}

    def _close_project_dialog(self):
        dialog = self._project_dialog
        self._project_dialog = None
        if dialog is not None and isValid(dialog):
            dialog.close()

    def _close_history_menu(self):
        menu = self._history_menu
        self._history_menu = None
        if menu is not None and isValid(menu):
            menu.close()

    def close(self):
        self._interaction_mode.close()
        self._close_history_menu()
        self._close_project_dialog()
        dialog = getattr(self, "_graph_dialog", None)
        if dialog is not None and isValid(dialog):
            dialog.close()  # The product restores its editor's original Qt parent.
        self._graph_dialog = None
        if isValid(self.selector) and self._graph_original is not None:
            from screen_selector.cv.panel.mode import update_visible_groups_for_mode

            panel = self.selector.cv_panel_widget
            host = panel.pipeline_editor.graph_host
            with QSignalBlocker(host):
                host.hydrate_graph_spec(self._graph_original)
            if self._graph_mode_index is not None:
                with QSignalBlocker(panel.mode_box):
                    panel.mode_box.setCurrentIndex(self._graph_mode_index)
                update_visible_groups_for_mode(panel)
            self._graph_original = None
        super().close()
