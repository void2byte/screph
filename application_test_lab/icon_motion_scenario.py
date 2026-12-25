"""Live icon-motion checks through the normal main.py composition."""

from __future__ import annotations

import traceback

from PySide6.QtCore import QEvent, QPointF, QTimer, Qt
from PySide6.QtGui import QEnterEvent, QMouseEvent
from PySide6.QtWidgets import QAbstractButton, QApplication

from .execution import ScenarioExecution


class IconMotionExecution(ScenarioExecution):
    """Prove that every settings icon and a real Selector tool render SVG frames."""

    def __init__(self, context, parent=None):
        super().__init__(parent)
        self.context = context
        self.window = context.application.main_window
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._advance)
        self.phase = "main-hover"
        self.done = False
        self.output = context.workspace_root / "icon-motion"
        self.evidence = {}
        self._main_items = []
        self._main_index = 0
        self._main_evidence = []
        self._main_item = None
        self._main_base_key = 0
        self._selector_button = None
        self._selector_base_key = 0
        self._original_row = self.window.nav_list.currentRow()

    def start(self):
        try:
            self.output.mkdir(parents=True, exist_ok=True)
            self.window.showNormal()
            self.window.raise_()
            self._main_items = [
                (item, self.window._page_specs[page_index]["attr"])
                for item, page_index in self.window._nav_items
                if page_index is not None
            ]
            if not self._main_items:
                raise RuntimeError("Settings navigation has no icon items")
            self._start_main_hover()
        except Exception as error:
            self._finish(str(error), traceback.format_exc())

    def cancel(self):
        if not self.done:
            self._finish("Icon motion check cancelled")

    def _navigation_item(self, page_attr):
        for item, page_index in self.window._nav_items:
            if page_index is None:
                continue
            if self.window._page_specs[page_index]["attr"] == page_attr:
                return item
        raise RuntimeError(f"Navigation item is absent for {page_attr}")

    def _start_main_hover(self):
        self._main_item, page_attr = self._main_items[self._main_index]
        self.window.nav_list.scrollToItem(self._main_item)
        QApplication.processEvents()
        rect = self.window.nav_list.visualItemRect(self._main_item)
        if rect.isEmpty():
            raise RuntimeError(f"Navigation item has no visible geometry: {page_attr}")
        # A prior journey may have left the pointer over this row. The motion
        # filter ignores a second MouseMove for an already-hovered item, so
        # start each observation from its restored icon and a fresh transition.
        QApplication.sendEvent(
            self.window.nav_list.viewport(), QEvent(QEvent.Type.Leave)
        )
        self._main_base_key = int(self._main_item.icon().cacheKey())
        local = QPointF(rect.center())
        global_pos = QPointF(
            self.window.nav_list.viewport().mapToGlobal(rect.center())
        )
        QApplication.sendEvent(
            self.window.nav_list.viewport(),
            QMouseEvent(
                QEvent.Type.MouseMove,
                local,
                global_pos,
                Qt.MouseButton.NoButton,
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
            ),
        )
        progress = 10 + round(40 * (self._main_index + 1) / len(self._main_items))
        self.progress.emit(progress, f"Animating settings icon: {page_attr}")
        self.timer.start(180)

    def _advance(self):
        if self.done:
            return
        try:
            if self.phase == "main-hover":
                _item, page_attr = self._main_items[self._main_index]
                changed_key = int(self._main_item.icon().cacheKey())
                if changed_key == self._main_base_key:
                    raise RuntimeError(
                        f"Settings icon did not render a hover frame: {page_attr}"
                    )
                row = {
                    "item": self._main_item.text(),
                    "page_attr": page_attr,
                    "base_cache_key": self._main_base_key,
                    "animated_cache_key": changed_key,
                    "logical_icon_size": self.window.nav_list.iconSize().toTuple(),
                }
                self._main_evidence.append(row)
                if page_attr == "llm_settings_tab":
                    screenshot = self.output / "settings-llm-hover.png"
                    if not self.window.grab().save(str(screenshot)):
                        raise RuntimeError("Could not save Settings icon-motion evidence")
                    row["screenshot"] = str(screenshot)
                    self.evidence["settings_navigation"] = dict(row)
                QApplication.sendEvent(
                    self.window.nav_list.viewport(), QEvent(QEvent.Type.Leave)
                )
                self._main_index += 1
                if self._main_index < len(self._main_items):
                    self._start_main_hover()
                    return
                self.evidence["main_navigation"] = self._main_evidence
                selector = self.context.ensure_selector()
                selector.show()
                selector.raise_()
                button = selector.findChild(
                    QAbstractButton, "ToolsPanelShapeButton_polygon"
                )
                if button is None:
                    raise RuntimeError("Selector polygon tool button is absent")
                self._selector_button = button
                self._selector_base_key = int(button.icon().cacheKey())
                QApplication.sendEvent(
                    button,
                    QEnterEvent(
                        QPointF(button.rect().center()),
                        QPointF(button.rect().center()),
                        QPointF(button.mapToGlobal(button.rect().center())),
                    ),
                )
                self.phase = "selector-hover"
                self.progress.emit(65, "Animating Selector polygon tool icon")
                self.timer.start(220)
                return

            changed_key = int(self._selector_button.icon().cacheKey())
            if changed_key == self._selector_base_key:
                raise RuntimeError("Selector polygon icon did not render a hover frame")
            selector = self.context.selector
            screenshot = self.output / "selector-polygon-hover.png"
            if not selector.grab().save(str(screenshot)):
                raise RuntimeError("Could not save Selector icon-motion evidence")
            self.evidence["selector_polygon"] = {
                "object_name": self._selector_button.objectName(),
                "base_cache_key": self._selector_base_key,
                "animated_cache_key": changed_key,
                "screenshot": str(screenshot),
                "logical_icon_size": self._selector_button.iconSize().toTuple(),
            }
            QApplication.sendEvent(
                self._selector_button, QEvent(QEvent.Type.Leave)
            )
            self._finish()
        except Exception as error:
            self._finish(str(error), traceback.format_exc())

    def _finish(self, error="", details=""):
        if self.done:
            return
        self.done = True
        self.timer.stop()
        if self._main_item is not None:
            QApplication.sendEvent(
                self.window.nav_list.viewport(), QEvent(QEvent.Type.Leave)
            )
        if self._selector_button is not None:
            QApplication.sendEvent(
                self._selector_button, QEvent(QEvent.Type.Leave)
            )
        self.window.nav_list.setCurrentRow(self._original_row)
        if error:
            self.failed.emit(error, details)
        else:
            self.completed.emit(self.evidence)
