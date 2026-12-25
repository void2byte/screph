"""Read-only setup-tour navigation in the user's existing Screph windows.

The normal setup tour uses an isolated Selector fixture through
``OverviewNavigation``.  This adapter deliberately never prepares that fixture:
it only visits already composed application surfaces and restores presentation
state when the tour ends.
"""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QSignalBlocker
from PySide6.QtWidgets import (
    QAbstractScrollArea,
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QDockWidget,
    QLineEdit,
    QPlainTextEdit,
    QSplitter,
    QTabWidget,
    QTextEdit,
    QWidget,
)
from shiboken6 import isValid

from .journeys.base import PrerequisiteUnavailable
from .live_setup_content import LIVE_SETUP_SCENES
from .setup_tour.navigation import SetupNavigation


class LiveSetupNavigation(SetupNavigation):
    """Show the setup catalog without changing the active project or settings."""

    _SURFACES = tuple(scene.surface for scene in LIVE_SETUP_SCENES)

    @staticmethod
    def availability(selector: object, main_window: object) -> tuple[bool, str]:
        """Inspect existing owners without creating a page or changing focus."""

        if not isinstance(selector, QWidget) or not isValid(selector):
            return False, QCoreApplication.translate("LiveSetupNavigation", "Окно Selector недоступно")
        if not isinstance(main_window, QWidget) or not isValid(main_window):
            return False, QCoreApplication.translate("LiveSetupNavigation", "Главное окно Screph недоступно")
        if QApplication.activeModalWidget() is not None or QApplication.activePopupWidget() is not None:
            return False, QCoreApplication.translate("LiveSetupNavigation", "Закройте открытый диалог или меню перед показом")
        focused = QApplication.focusWidget()
        if isinstance(focused, QLineEdit) and focused.isEnabled() and focused.isModified():
            return False, QCoreApplication.translate("LiveSetupNavigation", "Завершите редактирование поля перед показом")
        if isinstance(focused, (QPlainTextEdit, QTextEdit)) and focused.isEnabled():
            if focused.document().isModified():
                return False, QCoreApplication.translate("LiveSetupNavigation", "Завершите редактирование поля перед показом")
        if isinstance(focused, QAbstractSpinBox) and focused.isEnabled() and focused.hasFocus():
            return False, QCoreApplication.translate("LiveSetupNavigation", "Завершите редактирование поля перед показом")
        if isinstance(focused, QComboBox) and focused.isEditable() and focused.isEnabled():
            editor = focused.lineEdit()
            if editor is not None and editor.isModified():
                return False, QCoreApplication.translate("LiveSetupNavigation", "Завершите редактирование поля перед показом")
        specs = getattr(main_window, "_page_specs", ())
        attrs = {spec.get("attr") for spec in specs if isinstance(spec, dict)}
        required = {
            "runtime_dependencies_tab", "account_page", "llm_settings_tab",
            "yolo_models_tab", "ide_interaction_tab", "voice_recognition_tab",
            "cv_settings_tab",
        }
        if not required.issubset(attrs):
            return False, QCoreApplication.translate("LiveSetupNavigation", "В главном окне отсутствует страница настроек для показа")
        for name in ("nav_list", "_nav_items", "_page_widget_for_attr"):
            if getattr(main_window, name, None) is None:
                return False, QCoreApplication.translate("LiveSetupNavigation", "Навигация главного окна недоступна")
        for name in ("capture_tabs", "cv_panel_scroll", "active_canvas_view"):
            if not isinstance(getattr(selector, name, None), QWidget):
                return False, QCoreApplication.translate("LiveSetupNavigation", "Рабочая область Selector недоступна")
        return True, ""

    def __init__(self, ex):
        self.ex = ex
        self.selector = ex.selector
        application = ex.context.application
        self.main_window = getattr(application, "main_window", None)
        if self.main_window is None:
            self.main_window = getattr(getattr(application, "tray_app", None), "main_window", None)
        available, reason = self.availability(self.selector, self.main_window)
        if not available:
            raise PrerequisiteUnavailable(reason)

        self._expansion_state = {}
        self._echo_modes = {}
        self._tab_state: dict[QTabWidget, int] = {}
        self._scroll_state: dict[QAbstractScrollArea, tuple[int, int]] = {}
        self._splitter_state: dict[QSplitter, list[int]] = {}
        self._window_state: dict[QWidget, tuple[bool, object, object]] = {}
        self._dock_visibility = {
            dock: dock.isVisible() for dock in self.selector.findChildren(QDockWidget)
        }
        self._main_nav_row = self.main_window.nav_list.currentRow()
        account_page = getattr(self.main_window, "account_page", None)
        account_tabs = getattr(account_page, "tabs", None)
        self._account_section = (
            (account_tabs, account_tabs.currentIndex())
            if isinstance(account_tabs, QTabWidget) and isValid(account_tabs)
            else None
        )
        self._selector_state = self.selector.saveState()
        self._focus_widget = QApplication.focusWidget()
        self._active_window = QApplication.activeWindow()
        self._closed = False
        for window in (self.main_window, self.selector):
            self._remember_window(window)
            self._remember_tabs(window)
            self._remember_scrolls(window)
            self._remember_splitters(window)
        ex.defer(self.close)

    def _show_workspace(self):
        """CV setup may reference the current Canvas; never load a fixture."""

        self._activate_selector()
        view = self.selector.active_canvas_view
        if view.isVisible():
            yield from self._point(view)

    def _select_capture_page(self, page: QWidget) -> None:
        self._activate_selector()
        tabs = self.selector.capture_tabs
        if tabs.indexOf(page) < 0:
            raise PrerequisiteUnavailable(QCoreApplication.translate("LiveSetupNavigation", "Вкладка Selector недоступна"))
        self.selector.capture_dock.show()
        # Displaying a page must not invoke its normal project-switch handler.
        with QSignalBlocker(tabs):
            tabs.setCurrentWidget(page)

    def close(self) -> None:
        """Return the two existing windows to their prior presentation state."""

        if self._closed:
            return
        self._closed = True
        for widget, (kind, value) in self._expansion_state.items():
            if isValid(widget):
                if kind == "checked":
                    # These are presentation-only toggles. Their slots update
                    # child visibility and local model lists, so allow them to
                    # run when restoring the original checked state.
                    widget.setChecked(value)
                else:
                    widget.set_expanded(value)
        for edit, mode in self._echo_modes.items():
            if isValid(edit):
                edit.setEchoMode(mode)

        if not isValid(self.selector) or not isValid(self.main_window):
            return
        # Restore the main navigation first: it may show a lazily created page.
        if 0 <= self._main_nav_row < self.main_window.nav_list.count():
            self.main_window.nav_list.setCurrentRow(self._main_nav_row)
        if self._account_section is not None:
            tabs, index = self._account_section
            if isValid(tabs) and 0 <= index < tabs.count():
                with QSignalBlocker(tabs):
                    tabs.setCurrentIndex(index)
        for tabs, index in self._tab_state.items():
            if isValid(tabs) and 0 <= index < tabs.count():
                with QSignalBlocker(tabs):
                    tabs.setCurrentIndex(index)
        for splitter, sizes in self._splitter_state.items():
            if isValid(splitter):
                splitter.setSizes(sizes)
        for area, values in self._scroll_state.items():
            if isValid(area):
                area.horizontalScrollBar().setValue(values[0])
                area.verticalScrollBar().setValue(values[1])
        if isValid(self.selector):
            self.selector.restoreState(self._selector_state)
        for dock, visible in self._dock_visibility.items():
            if isValid(dock):
                dock.setVisible(visible)
        for window, (visible, geometry, state) in self._window_state.items():
            if not isValid(window):
                continue
            window.restoreGeometry(geometry)
            window.setWindowState(state)
            if visible:
                window.show()
            else:
                window.hide()
        if isinstance(self._active_window, QWidget) and isValid(self._active_window):
            if self._active_window.isVisible():
                self._active_window.raise_()
                self._active_window.activateWindow()
        if isinstance(self._focus_widget, QWidget) and isValid(self._focus_widget):
            if self._focus_widget.isVisible() and self._focus_widget.isEnabled():
                self._focus_widget.setFocus()


__all__ = ["LIVE_SETUP_SCENES", "LiveSetupNavigation"]
