"""Sequence as a regular tab of the existing bottom dock."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QDockWidget,
    QSizePolicy,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)


class SelectorSequenceDockTabBinder:
    """Keep Sequence's Canvas presentation aligned with bottom-tab visibility."""

    def __init__(
        self,
        *,
        tabs: QTabWidget,
        tab_page: QWidget,
        workspace: QWidget,
        capture_dock: QDockWidget,
    ) -> None:
        self._tabs = tabs
        self._tab_page = tab_page
        self._workspace = workspace
        self._capture_dock = capture_dock
        self._active: bool | None = None

    @property
    def is_active(self) -> bool:
        return bool(
            self._capture_dock.isVisible()
            and self._tabs.isVisibleTo(self._capture_dock)
            and self._tabs.currentWidget() is self._tab_page
        )

    @property
    def tab_page(self) -> QWidget:
        return self._tab_page

    def activate(self) -> None:
        """Show the existing dock and select its Sequence tab."""

        self._capture_dock.show()
        index = self._tabs.indexOf(self._tab_page)
        if index >= 0:
            self._tabs.setCurrentIndex(index)
        self.sync()

    def sync(self, *_args) -> None:
        active = self.is_active
        if active == self._active:
            return
        self._active = active

        set_canvas_enabled = getattr(
            self._workspace,
            "set_canvas_presentation_enabled",
            None,
        )
        if callable(set_canvas_enabled):
            set_canvas_enabled(active)

        if active:
            refresh = getattr(
                self._workspace,
                "schedule_refresh_from_host",
                None,
            )
            if callable(refresh):
                refresh()

def install_sequence_dock_tab(
    main_window,
) -> SelectorSequenceDockTabBinder | None:
    """Install Sequence without replacing or recomposing the bottom dock."""

    workspace = getattr(main_window, "sequence_workspace", None)
    tabs = getattr(main_window, "capture_tabs", None)
    capture_dock = getattr(main_window, "capture_dock", None)
    if (
        workspace is None
        or not isinstance(tabs, QTabWidget)
        or not isinstance(capture_dock, QDockWidget)
    ):
        return None

    existing = getattr(main_window, "sequence_dock_tab_binder", None)
    if existing is not None:
        return existing

    previous_index = tabs.indexOf(workspace)
    if previous_index >= 0:
        tabs.removeTab(previous_index)

    tab_page = QWidget(tabs)
    tab_page.setObjectName("sequence_workspace_tab_page")
    tab_page.setMinimumSize(0, 0)
    tab_page.setSizePolicy(
        QSizePolicy.Policy.Expanding,
        QSizePolicy.Policy.Ignored,
    )
    tab_layout = QVBoxLayout(tab_page)
    tab_layout.setContentsMargins(0, 0, 0, 0)
    tab_layout.setSpacing(0)
    tab_layout.addWidget(workspace)

    tab_index = tabs.addTab(
        tab_page,
        QCoreApplication.translate(
            "SelectorSequenceDockTab", "Последовательности кадров"
        ),
    )
    tabs.setTabToolTip(
        tab_index,
        QCoreApplication.translate(
            "SelectorSequenceDockTab",
            "Анализировать пары, окна и типизированные результаты "
            "текущего проекта",
        ),
    )

    binder = SelectorSequenceDockTabBinder(
        tabs=tabs,
        tab_page=tab_page,
        workspace=workspace,
        capture_dock=capture_dock,
    )
    main_window.sequence_workspace_tab_page = tab_page
    main_window.sequence_workspace_tab_index = tab_index
    main_window.sequence_dock_tab_binder = binder

    action = QAction(
        QCoreApplication.translate(
            "SelectorSequenceDockTab", "Открыть «Последовательности кадров»"
        ),
        main_window,
    )
    action.setObjectName("sequence_tab_action")
    action.setShortcut(QKeySequence("Ctrl+Shift+Q"))
    action.setToolTip(
        QCoreApplication.translate(
            "SelectorSequenceDockTab",
            "Показать панель «Работа с изображениями» и открыть вкладку "
            "«Последовательности кадров»",
        )
    )
    action.setStatusTip(action.toolTip())
    action.triggered.connect(lambda _checked=False: binder.activate())
    main_window.sequence_tab_action = action

    tabs.currentChanged.connect(binder.sync)
    capture_dock.visibilityChanged.connect(binder.sync)
    binder.sync()
    return binder


__all__ = [
    "SelectorSequenceDockTabBinder",
    "install_sequence_dock_tab",
]
