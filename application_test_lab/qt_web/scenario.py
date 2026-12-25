"""Capture allowlisted real settings pages through the managed main.py process."""
from __future__ import annotations

from collections import deque
import json
from pathlib import Path
import traceback
from uuid import uuid4

from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QScrollArea, QStyle, QStyleOptionButton

from application_test_lab.execution import ScenarioExecution
from .exporter import WidgetExporter


class QtWebExportExecution(ScenarioExecution):
    def __init__(self, context, parent=None, *, parameters=None):
        super().__init__(parent)
        self.context, self.window = context, context.application.main_window
        self.parameters = parameters or {}
        self.output = context.workspace_root / "qt-web-export" / uuid4().hex[:12]
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._advance)
        self.pending = deque()
        self.records = []
        self.original = None
        self.theme = None
        self.done = False
        self.current = None
        self.phase = "select"
        self.checkbox_original = None
        self.roundtrip_checkbox = None
        self.scroll_positions = {}
        self.selection_tab = None
        self.selection_checked = False

    def start(self):
        if self.parameters.get("surface") == "canvas":
            from application_test_lab.journeys.base import LiveJourneyExecution
            from .canvas_paint import canvas_paint_journey
            self.canvas_execution = LiveJourneyExecution(self.context, scenario_id="app.ui-web-export",
                parameters={}, journey=canvas_paint_journey, parent=self)
            self.canvas_execution.completed.connect(self.completed)
            self.canvas_execution.failed.connect(self.failed)
            self.canvas_execution.progress.connect(self.progress)
            self.canvas_execution.start()
            return
        try:
            self.output.mkdir(parents=True)
            self.original = (self.window.nav_list.currentRow(), self.window.size(), self.window.windowState(), self.window.isVisible())
            self.window.showNormal()
            self._select("settings_tab")
            self.theme = self.window.settings_tab.theme_combo.currentIndex()
            selected = self.parameters.get("surface", "all")
            surfaces = ("general", "selection") if selected == "all" else (selected,)
            theme = self.parameters.get("theme", "both")
            themes = ("light", "dark") if theme == "both" else (theme,)
            for appearance in themes:
                for width, height in ((900, 650), (1280, 900)):
                    for surface in surfaces:
                        self.pending.append((surface, appearance, width, height))
            self.timer.start(0)
        except Exception as error:
            self._finish(str(error), traceback.format_exc())

    def _select(self, attribute):
        row = next(row for row, (_item, page) in enumerate(self.window._nav_items)
                   if page is not None and self.window._page_specs[page]["attr"] == attribute)
        self.window.nav_list.setCurrentRow(row)
        page = getattr(self.window, attribute)
        if self.window.pages.currentWidget() is not page:
            raise RuntimeError("Normal settings navigation did not open " + attribute)
        return page

    def _advance(self):
        if self.done:
            return
        try:
            if self.phase == "select":
                if not self.pending:
                    self._finish()
                    return
                self.current = self.pending.popleft()
                surface, theme, width, height = self.current
                self.window.settings_tab.theme_combo.setCurrentIndex(1 if theme == "light" else 2)
                self.window.resize(width, height)
                if surface == "general":
                    self.page = self._select("settings_tab")
                else:
                    owner = self._select("selector_settings_widget")
                    if self.selection_tab is None:
                        self.selection_tab = (owner.tab_widget, owner.tab_widget.currentIndex())
                    owner.tab_widget.setCurrentWidget(owner.selection_tab)
                    self.page = owner.selection_tab
                for scroll in self.page.findChildren(QScrollArea):
                    self.scroll_positions.setdefault(scroll, (scroll.horizontalScrollBar().value(), scroll.verticalScrollBar().value()))
                    scroll.horizontalScrollBar().setValue(0)
                    scroll.verticalScrollBar().setValue(0)
                self.phase = "capture"
                # Permit the real theme/layout events to settle before reading geometry.
                self.timer.start(250)
                return
            if self.phase == "capture":
                if self.current == ("selection", "light", 900, 650):
                    self._check_selection_controls()
                self._capture()
                if self.current == ("selection", "light", 900, 650):
                    checkbox = self.page.auto_pan_enabled_checkbox
                    self.roundtrip_checkbox = checkbox
                    self.checkbox_original = checkbox.isChecked()
                    self.page.findChild(QScrollArea).ensureWidgetVisible(checkbox)
                    self._click_checkbox(checkbox)
                    if checkbox.isChecked() == self.checkbox_original:
                        raise RuntimeError("Real checkbox click did not change state")
                    self.phase = "changed"
                    self.timer.start(100)
                    return
            elif self.phase == "changed":
                self._capture("-changed")
                checkbox = self.roundtrip_checkbox
                self._click_checkbox(checkbox)
                if checkbox.isChecked() != self.checkbox_original:
                    raise RuntimeError("Checkbox restoration failed")
                self.checkbox_original = None
            self.phase = "select"
            self.timer.start(0)
        except Exception as error:
            self._finish(str(error), traceback.format_exc())

    def _capture(self, suffix=""):
        surface, theme, width, height = self.current
        scene = f"{surface}-{theme}-{width}x{height}{suffix}"
        exporter = WidgetExporter(self.output, source_root=Path(__file__).resolve().parents[2])
        language = str(self.window.settings_tab.language_combo.currentData() or "und")
        data = exporter.write(self.page, scene + ".json", scene_id=scene, theme=theme, language=language)
        if surface == "selection":
            from .selection import selection_relations

            data["relations"] = selection_relations(self.page, exporter)
            data["assets"] = list(exporter._assets.values())
            (self.output / (scene + ".json")).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        self.records.append({"id": scene, "file": scene + ".json", "reference": data["scene"]["reference"],
                             "size": data["scene"]["size"], "diagnostics": data["diagnostics"]})
        self.progress.emit(min(95, len(self.records) * 10), "Qt → web: " + scene)

    @staticmethod
    def _click_checkbox(checkbox):
        # An expanding QCheckBox can be much wider than its clickable label.
        option = QStyleOptionButton()
        checkbox.initStyleOption(option)
        indicator = checkbox.style().subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, option, checkbox)
        QTest.mouseClick(checkbox, Qt.MouseButton.LeftButton, pos=indicator.center())

    def _check_selection_controls(self):
        page = self.page
        scroll = page.findChild(QScrollArea)
        width, height = page.min_width_spin.value(), page.min_height_spin.value()
        linked = page.link_sizes_btn.isChecked()
        darkening = page.darkening_slider.value()
        auto_pan = page.auto_pan_enabled_checkbox.isChecked()
        guides = page.cursor_guides_enabled_checkbox.isChecked()
        try:
            scroll.ensureWidgetVisible(page.min_width_spin)
            if not linked: page.link_sizes_btn.click()
            page.min_width_spin.setFocus()
            QTest.keyClick(page.min_width_spin, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
            QTest.keyClicks(page.min_width_spin, "17")
            QTest.keyClick(page.min_width_spin, Qt.Key.Key_Return)
            if page.min_height_spin.value() != 17:
                raise RuntimeError("Qt linked dimensions did not follow keyboard input")
            page.link_sizes_btn.click()
            page.min_height_spin.setValue(23)
            if page.min_width_spin.value() != 17:
                raise RuntimeError("Qt unlinked dimensions still move together")
            scroll.ensureWidgetVisible(page.darkening_slider)
            QTest.keyClick(page.darkening_slider, Qt.Key.Key_Right)
            if page.darkening_value_label.text() != f"{page.darkening_slider.value()}%":
                raise RuntimeError("Qt slider label did not update")
            for checkbox, dependent in ((page.auto_pan_enabled_checkbox, page.auto_pan_speed_slider),
                                        (page.cursor_guides_enabled_checkbox, page.cursor_guides_opacity_slider)):
                scroll.ensureWidgetVisible(checkbox)
                self._click_checkbox(checkbox)
                if dependent.isEnabled() != checkbox.isChecked():
                    raise RuntimeError("Qt dependent control state diverged")
            self.selection_checked = True
        finally:
            page.link_sizes_btn.setChecked(False)
            page.min_width_spin.setValue(width); page.min_height_spin.setValue(height)
            page.link_sizes_btn.setChecked(linked)
            page.darkening_slider.setValue(darkening)
            page.auto_pan_enabled_checkbox.setChecked(auto_pan)
            page.cursor_guides_enabled_checkbox.setChecked(guides)
            scroll.verticalScrollBar().setValue(0)

    def cancel(self):
        if hasattr(self, "canvas_execution"):
            self.canvas_execution.cancel()
            return
        if not self.done:
            self._finish("Qt web export cancelled")

    def _finish(self, error="", details=""):
        if self.done:
            return
        self.done = True
        self.timer.stop()
        try:
            if self.checkbox_original is not None:
                self.roundtrip_checkbox.setChecked(self.checkbox_original)
            if self.theme is not None:
                self.window.settings_tab.theme_combo.setCurrentIndex(self.theme)
            if self.selection_tab is not None:
                self.selection_tab[0].setCurrentIndex(self.selection_tab[1])
            for scroll, (x, y) in self.scroll_positions.items():
                scroll.horizontalScrollBar().setValue(x)
                scroll.verticalScrollBar().setValue(y)
            if self.original:
                row, size, state, visible = self.original
                self.window.nav_list.setCurrentRow(row)
                self.window.resize(size)
                self.window.setWindowState(state)
                self.window.setVisible(visible)
            manifest = {"format": "screph.qt-web-export.v1", "status": "failed" if error else "passed", "scenes": self.records}
            (self.output / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as restore_error:
            error = error or str(restore_error)
            details += traceback.format_exc()
        if error:
            self.failed.emit(error, details)
        else:
            self.completed.emit({"manifest": str(self.output / "manifest.json"), "scene_count": len(self.records),
                                 "selection_ui_roundtrip": self.selection_checked,
                                 "real_checkbox_roundtrip": any(r["id"].endswith("-changed") for r in self.records)})
