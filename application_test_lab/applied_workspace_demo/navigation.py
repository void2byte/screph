"""Read-only product settings, tool dialogs and a concrete local help article."""
from hashlib import sha256
from shutil import copyfile

from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QTabWidget, QWidget
from shiboken6 import isValid

from ..applied_cv_demo.assets import load_photo
from ..guided_tour.panel_focus import FullSourceFraming
from ..guided_tour.recording import image_digest
from ..journeys.base import PrerequisiteUnavailable
from ..program_overview.navigation import OverviewNavigation
from .content import SCENES


PAGE_ATTRS = {
    "workspace.hotkeys": "hotkeys_settings_tab",
    "workspace.tray": "tray_app_tab",
    "workspace.input": "input_emulation_tab",
    "workspace.logging": "logging_settings_tab",
    "workspace.authoring": "selector_settings_widget",
    "workspace.training": "training_execution_settings_tab",
    "workspace.voice": "voice_recognition_tab",
    "workspace.help": "documentation_tab",
}
TOOL_ACTIONS = {
    "workspace.history": ("settings_history_action", "_settings_history_dialog", "history_tree"),
    "workspace.privacy": ("data_privacy_center_action", "_data_privacy_center_window", "data_table"),
}
HELP_PAGE_KEY = "capture_manual"


def selected_voice_evidence(main_window, settings_page):
    """Observe the existing owner; never create a service or export config/secrets."""
    provider = str(settings_page.recognizer_type_combo.currentData() or "")
    evidence = {"provider": provider, "recognized": False, "audio_sessions": 0,
                "action": "settings_overview", "readiness": []}
    runtime = main_window.voice_session_runtime
    if runtime is None or not provider:
        evidence["readiness_observed"] = False
        return evidence
    # Passive owner evidence contains paths/reasons. Only enum codes and flags
    # are written into this shareable presentation's evidence.
    readiness = runtime.probe_capability_readiness(provider)
    evidence["readiness_observed"] = True
    evidence["readiness"] = [
        {"capability_id": item.capability_id, "available": item.available,
         "code": item.code, "stale": item.stale}
        for item in readiness if item.capability_id.startswith(f"voice.{provider}.")
    ]
    return evidence


class _MenuActionTarget:
    """Native popup coordinates, following the shared menu presentation pattern."""
    def __init__(self, widget, action):
        self.widget, self.action = widget, action

    def isVisible(self):
        return self.widget.isVisible()

    def rect(self):
        return self.widget.actionGeometry(self.action)

    def mapTo(self, parent, point):
        return self.widget.mapTo(parent, point)


class WorkspaceNavigation(OverviewNavigation):
    def __init__(self, ex):
        super().__init__(ex)
        self.page = None
        self._docs_state = None
        self._closed = False
        self._photo_ready = False
        self._framing = None
        self._menu = self.main_window.data_privacy_tools_menu
        self.ex.final_evidence["workspace"] = {"model_requests": 0,
                                                "settings_actions": "navigation_only"}

    def prepare(self, surface):
        if surface not in {item.surface for item in SCENES}:
            raise ValueError("Неизвестная сцена рабочего окружения")
        self._prepared_surface = surface
        if surface in PAGE_ATTRS:
            self._maximize_host(self.main_window)
            self.page = self._open_main_page(PAGE_ATTRS[surface])
            if surface == "workspace.authoring":
                self.page.tab_widget.setCurrentWidget(self.page.selection_tab)
            elif surface == "workspace.voice":
                # The settings page does not allocate the lazy recognition test.
                self.page.setCurrentWidget(self.main_window.voice_recognition_settings)
            elif surface == "workspace.help" and self._docs_state is None:
                self._docs_state = (self.page, self.page._current_page_key,
                                    self.page._current_anchor)
        elif surface in TOOL_ACTIONS:
            self._maximize_host(self.main_window)
        else:
            self._activate_selector()
        yield self.ex.settle(self.ex.presentation.timing.feedback)

    def present(self, surface):
        if surface != self._prepared_surface:
            raise RuntimeError("Сцена рабочего окружения не подготовлена")
        if surface == "workspace.source":
            return (yield from self._source())
        if surface in TOOL_ACTIONS:
            return (yield from self._tool_dialog(surface))
        if surface == "workspace.help":
            return (yield from self._help())
        if surface == "workspace.voice":
            page = self.main_window.voice_recognition_settings
            yield from self._point(page.recognizer_type_combo)
            provider = str(page.recognizer_type_combo.currentData() or "")
            selected = page.settings_widgets.get(provider)
            # Point to readiness already rendered by the selected owner page;
            # avoid allocating the lazy recognition test or starting a session.
            for name in ("runtime_dependency_status_label", "model_status_label"):
                label = getattr(selected, name, None)
                if isinstance(label, QWidget) and label.isVisible():
                    yield from self._point(label)
            evidence = selected_voice_evidence(self.main_window, page)
            self.ex.final_evidence["workspace"]["voice"] = evidence
            return [evidence]
        if surface == "workspace.return":
            if not self._photo_ready:
                raise RuntimeError("Рабочая фотография не была открыта")
            yield from self._point(self.ex.scene.view)
            return [{"action": "return_to_photo", "asset": "document"}]
        targets = {
            "workspace.hotkeys": lambda: (self.page.editor.search, self.page.editor.tree),
            "workspace.tray": lambda: (self.page.login_startup_checkbox, self.page.startup_surface_combo),
            "workspace.input": lambda: (getattr(self.page, "connection_mode_combo", self.page),),
            "workspace.logging": lambda: (self.page.root_level_combo, self.page.log_to_file_checkbox),
            "workspace.authoring": lambda: (self.page.tab_widget, self.page.selection_tab.min_width_spin),
            "workspace.training": lambda: (self.page.executor_combo, self.page.lifecycle_combo),
        }
        evidence = []
        for widget in targets[surface]():
            yield from self._point(widget, allow_disabled=True)
            evidence.append({"action": "point", "page": PAGE_ATTRS[surface],
                             "target": widget.objectName() or type(widget).__name__})
        return evidence

    def _source(self):
        ex, selector = self.ex, self.selector
        selector.ensure_capture_ui(show=True)
        capture_widget = selector.screen_capture_widget
        from ..applied_cv_demo.capture_scope import OwnedPhotoCaptureScope
        self.capture_scope = OwnedPhotoCaptureScope(ex, audit_name="workspace_capture")
        capture = capture_widget.controller
        asset = load_photo("document")
        path = ex.output / asset.path.name
        copyfile(asset.path, path)
        if not self.capture_scope.replace_photo(path):
            raise RuntimeError("Захват отклонил фотографию контрольного листа")
        yield ex.wait(lambda: capture.model.get_frame_count() == 1
                      and not capture.source_controller.is_media_update_pending,
                      "Захват импортировал контрольный лист", 35)
        capture_widget.go_to_frame(0)
        expected = image_digest(asset.image)

        def ready():
            source = ex.scene.canvas.image_source
            return (source is not None and bool(source.source_ref) and bool(source.frame_ref)
                    and image_digest(source.image) == expected)

        yield ex.wait(ready, "Canvas получил фотографию контрольного листа", 25)
        ex.panel_focus = ex.presentation.panel_focus
        self._framing = FullSourceFraming(ex, (asset.image.width(), asset.image.height()))
        # Detach the resize callback before the timeline cleanup clears pixels.
        ex.defer(self._framing.close)
        self._framing.fit()
        self._framing.install()
        self.capture_scope.set_framing(self._framing)
        yield ex.wait(self._framing.visible, "Контрольный лист целиком виден на Canvas", 10)
        self._photo_ready = True
        yield from self._point(ex.scene.view)
        source = ex.scene.canvas.image_source
        evidence = {"action": "import_photo", "asset": "document",
                    "file_sha256": asset.provenance["sha256"], "source_ref": source.source_ref,
                    "frame_ref": source.frame_ref,
                    "source_image_sha256": source.context.source_image_sha256}
        ex.final_evidence["workspace"]["photo"] = evidence
        return [evidence]

    def _tool_dialog(self, surface):
        ex, main, menu = self.ex, self.main_window, self._menu
        action_attr, window_attr, target_attr = TOOL_ACTIONS[surface]
        action = getattr(main, action_attr, None)
        if action is None or not action.isEnabled():
            raise PrerequisiteUnavailable("Команда меню рабочего окружения недоступна")
        existing = getattr(main, window_attr, None)
        if isinstance(existing, QWidget) and isValid(existing):
            self._remember_window(existing)
            self._remember_tabs(existing)
            self._remember_scrolls(existing)
            self._remember_splitters(existing)
        try:
            bar = main.menuBar()
            position = lambda: bar.actionGeometry(menu.menuAction()).center()
            yield from ex.presentation.point(bar, position=position)
            yield ex.settle(ex.presentation.timing.before_click)
            # QMenu can enter a nested event loop on mouse press. Schedule the
            # native click as the established profile-menu journey does.
            def open_menu():
                if not ex.done and not ex.cancel_requested and isValid(bar):
                    QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=position())
            QTimer.singleShot(0, open_menu)
            yield ex.wait(menu.isVisible, "Меню Инструменты открыто", 5)
            target = _MenuActionTarget(menu, action)
            duration = ex.cursor.point(lambda: target,
                                       round(ex.presentation.timing.pointer_move * 1000),
                                       reduced_motion=ex.parameters.get("reduced_motion", False),
                                       adaptive=True) / 1000
            yield ex.settle(duration)
            menu.setActiveAction(action)
            clicked, errors = [], []

            def activate():
                try:
                    if not ex.done and not ex.cancel_requested and isValid(menu) and menu.isVisible():
                        QTest.mouseClick(menu, Qt.MouseButton.LeftButton,
                                         pos=menu.actionGeometry(action).center())
                except Exception as error:
                    errors.append(error)
                finally:
                    # Register the newly opened product-owned window before any
                    # cancellation can unwind its surrounding generator.
                    window = getattr(main, window_attr, None)
                    if isinstance(window, QWidget) and isValid(window) and window is not existing:
                        self._own(window)
                    clicked.append(True)

            QTimer.singleShot(0, activate)
            yield ex.wait(lambda: bool(clicked), "Команда меню выполнена", 10)
            if errors:
                raise errors[0]
            window = getattr(main, window_attr, None)
            if not isinstance(window, QWidget) or not isValid(window):
                raise RuntimeError("Штатное окно рабочего окружения не открылось")
            self._maximize_host(window)
            if surface == "workspace.privacy":
                tabs = window.centralWidget()
                if not isinstance(tabs, QTabWidget) or tabs.count() < 2:
                    raise RuntimeError("Вкладка данных и приватности недоступна")
                tabs.setCurrentIndex(1)
            yield from self._point(getattr(window, target_attr))
            return [{"action": "open_tool_dialog", "command": action_attr,
                     "borrowed": window is existing, "data_contents_exported": False,
                     "mutations": 0}]
        finally:
            if isValid(menu):
                menu.close()

    def _help(self):
        page, ex = self.page, self.ex
        self._select_saved_help(page)
        item = page._tree_items.get((HELP_PAGE_KEY, None))
        if item is None:
            raise PrerequisiteUnavailable("Статья о захвате отсутствует во встроенной справке")
        tree = page.nav_tree
        tree.scrollToItem(item)
        yield ex.settle(ex.presentation.timing.feedback)
        yield from ex.presentation.click(tree.viewport(), position=lambda: tree.visualItemRect(item).center())
        yield ex.wait(lambda: page._current_page_key == HELP_PAGE_KEY
                      and bool(page.browser.toPlainText().strip()),
                      "Встроенная справка открыла статью о захвате", 10)
        yield from self._point(page.browser)
        evidence = {"action": "open_help_article", "page_key": page._current_page_key,
                    "anchor": page._current_anchor,
                    "text_sha256": sha256(page.browser.toPlainText().encode("utf-8")).hexdigest(),
                    "refresh_requested": False, "search_available": False}
        ex.final_evidence["workspace"]["help"] = evidence
        return [evidence]

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            if self._framing is not None:
                self._framing.close()
            if isValid(self._menu):
                self._menu.close()
            if self._docs_state is not None:
                page, key, anchor = self._docs_state
                if isValid(page):
                    page._open_target(key, anchor, sync_tree=True)
        finally:
            super().close()
