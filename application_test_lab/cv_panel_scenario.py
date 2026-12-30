"""Visual navigation evidence from the CV dock in the normally composed app."""
from __future__ import annotations

from application_test_lab.selector_readiness import selector_ready

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QAction
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QMenu, QScrollArea

from .cv_workflow_base import LiveCVWorkflowExecution


class CVPanelNavigationExecution(LiveCVWorkflowExecution):
    def __init__(self, context, parent=None):
        super().__init__(context, image_id="panel-navigation", parent=parent)
        self._restore = []
        self._layout_state = None

    def _workflow(self):
        from i18n.translation_manager import get_translation_manager
        from screen_selector.cv.panel.constants import (
            MODE_KEY_ROLE, get_current_algo_ui_mode, restore_algo_mode_selection,
        )

        self.selector = self.context.ensure_selector()
        self.panel = panel = self.selector.cv_panel_widget
        self._layout_state = panel.layout_controller.snapshot()
        panel.layout_controller.reset()
        self.selector.show()

        yield self._wait(
            lambda: selector_ready(self.selector),
            "Selector startup did not finish", 45,
        )
        self.dock = dock = self.selector.capture_dock
        tabs = self.selector.capture_tabs
        original_tab = tabs.currentIndex()
        original_dock_state = self.selector.saveState()
        original_size = dock.size()
        self._restore.append(lambda: self.selector.restoreState(original_dock_state))
        self._restore.append(lambda: dock.resize(original_size))
        self._restore.append(lambda: tabs.setCurrentIndex(original_tab))
        original_mode = get_current_algo_ui_mode(panel)
        original_method = panel.single_method_box.currentData(MODE_KEY_ROLE)
        self._restore.append(lambda: restore_algo_mode_selection(
            panel, {"ui_mode": original_mode, "single_method": original_method}))
        for checkbox in (panel.auto_recalculate_result_chk, panel.auto_apply_future_chk):
            checked = checkbox.isChecked()
            self._restore.append(lambda widget=checkbox, value=checked: widget.setChecked(value))
            checkbox.setChecked(False)

        main = self.context.application.main_window
        settings_index = next(i for i, spec in enumerate(main._page_specs)
                              if spec["attr"] == "settings_tab")
        main._ensure_page_widget(settings_index)
        theme = main.settings_tab.theme_combo
        original_theme = theme.currentIndex()
        manager = get_translation_manager()
        original_language = manager.get_current_language()
        self._restore.append(lambda: theme.setCurrentIndex(original_theme))
        self._restore.append(lambda: manager.change_language(original_language, persist=False))
        scroll = self.selector.cv_panel_scroll
        scroll_value = scroll.verticalScrollBar().value()
        self._restore.append(lambda: scroll.verticalScrollBar().setValue(scroll_value))

        tabs.setCurrentWidget(scroll)
        dock.setFloating(True)
        dock.show()
        for language, theme_index, width, height in (
            ("ru_RU", 1, 1280, 820), ("ru_RU", 1, 620, 680),
            ("ru_RU", 2, 1280, 820), ("en_US", 1, 900, 720),
            ("zh_CN", 1, 900, 720),
        ):
            manager.change_language(language, persist=False)
            theme.setCurrentIndex(theme_index)
            dock.resize(width, height)
            for mode in ("no_processing", "single_method", "pipeline_linear", "pipeline_graph"):
                restore_algo_mode_selection(panel, {"ui_mode": mode, "single_method": "Edges"})
                scroll.verticalScrollBar().setValue(0)
                yield self._settle(0.35)
                if get_current_algo_ui_mode(panel) != mode:
                    raise RuntimeError(f"CV mode selection did not reach {mode}")
                if not panel.mode_box.isHidden() or not panel.single_method_box.isVisible():
                    raise RuntimeError("The operation picker did not replace the mode selector")
                if panel.processing_view_tabs.isVisible() != (mode != "no_processing"):
                    raise RuntimeError("Processing view tabs have the wrong visibility")
                if panel.pipeline_stage.isVisible() != mode.startswith("pipeline_"):
                    raise RuntimeError("An inactive pipeline still occupies the CV page")
                if panel.apply_now_btn.visibleRegion().isEmpty():
                    raise RuntimeError("The calculation action is outside the initial viewport")
                if panel.apply_now_btn.width() < panel.apply_now_btn.minimumSizeHint().width():
                    raise RuntimeError("The calculation action is compressed")
                if mode == "pipeline_linear":
                    editor = panel.pipeline_linear_editor
                    for button in (editor.add_btn, editor.pipeline_vlm_btn, editor.step_llm_btn):
                        if button.width() < button.minimumSizeHint().width():
                            raise RuntimeError(f"A pipeline action is compressed: {button.text()}")
                        if not button.parentWidget().rect().contains(button.geometry()):
                            raise RuntimeError(f"A pipeline action overflows its pane: {button.text()}")
                tag = f"{language}-{theme_index}-{width}-{mode}"
                self.progress.emit(min(95, len(self.records) * 4), "Inspecting CV " + tag)
                screenshot = self.output / f"{tag}.png"
                if not dock.grab().save(str(screenshot)):
                    raise RuntimeError("Could not capture the CV dock")
                controls = {}
                for name in ("mode_box", "single_method_box", "processing_view_tabs", "apply_now_btn", "save_btn",
                             "preview", "pipeline_stage", "configuration_stage", "mode_tools_stage"):
                    widget = getattr(panel, name, None)
                    if widget is not None:
                        pos = widget.mapTo(scroll.viewport(), QPoint())
                        controls[name] = {"visible": widget.isVisible(),
                                          "rect": [pos.x(), pos.y(), widget.width(), widget.height()],
                                          "minimum_hint": widget.minimumSizeHint().toTuple()}
                self.records.append({
                    "language": language, "theme": theme_index, "mode": mode,
                    "requested_size": [width, height], "dock_size": dock.size().toTuple(),
                    "panel_size": panel.size().toTuple(), "controls": controls,
                    "screenshot": str(screenshot),
                    "scrolls": [{"name": area.objectName(),
                                 "viewport": area.viewport().size().toTuple(),
                                 "horizontal": area.horizontalScrollBar().maximum(),
                                 "vertical": area.verticalScrollBar().maximum()}
                                for area in (scroll, *panel.findChildren(QScrollArea)) if area.isVisible()],
                    "compressed_buttons": [button.objectName() or button.text()
                                           for button in panel.findChildren(QAbstractButton)
                                           if button.isVisible() and button.width() < button.minimumSizeHint().width()],
                })
                if language in ("en_US", "zh_CN") and mode == "single_method":
                    yield from self._inspect_parameter_locale(language, scroll, dock)
                    restore_algo_mode_selection(panel, {"ui_mode": mode, "single_method": "Edges"})
                if language == "ru_RU" and theme_index == 1 and width == 1280 and mode == "single_method":
                    panel.grab().save(str(self.output / "full-panel.png"))
                    controller = panel.layout_controller
                    for display in ("hidden", "collapsed", "open"):
                        controller.menu.popup(controller.button.mapToGlobal(QPoint(0, controller.button.height())))
                        yield self._settle(0.1)
                        submenu = controller.menu.findChild(QMenu, "cvBlockMenu_overlay")
                        submenu.popup(controller.menu.pos())
                        yield self._settle(0.1)
                        action = submenu.findChild(QAction, "cvBlockDisplay_overlay_" + display)
                        QTest.mouseClick(submenu, Qt.MouseButton.LeftButton,
                                         pos=submenu.actionGeometry(action).center())
                        controller.menu.close()
                        yield self._settle(0.1)
                        if panel.overlay_group.display_mode() != display:
                            raise RuntimeError("The View menu did not change overlay display")
                    self.final_evidence["view_menu_display_modes"] = ["hidden", "collapsed", "open"]
                    self.final_evidence["sections"] = []
                    for name in ("overlay_group", "secondary_controls_group", "automatic_section",
                                 "point_prompt_group", "mode_tools_section",
                                 "diagnostics_section"):
                        section = getattr(panel, name)
                        if section.isHidden():
                            continue
                        expanded = section.isExpanded()
                        self._restore.append(lambda widget=section, value=expanded: widget.setExpanded(value))
                        section.setExpanded(False)
                        yield self._settle(0.1)
                        scroll.ensureWidgetVisible(section._toggle)
                        QTest.mouseClick(section._toggle, Qt.MouseButton.LeftButton)
                        yield self._settle(0.25)
                        if not section.isExpanded():
                            raise RuntimeError(f"CV section did not open from its heading: {name}")
                        scroll.verticalScrollBar().setValue(section.mapTo(panel, QPoint()).y() - 10)
                        yield self._settle()
                        path = self.output / f"section-{name}.png"
                        if not dock.grab().save(str(path)):
                            raise RuntimeError(f"Could not capture {name}")
                        self.final_evidence["sections"].append({"name": name, "screenshot": str(path)})
                        section.setExpanded(expanded)
                        scroll.verticalScrollBar().setValue(0)
                        yield self._settle()
        self.final_evidence["surface_count"] = len(self.records)

    def _inspect_parameter_locale(self, language, scroll, dock):
        """Inspect real operation forms and record their translated result."""
        from screen_selector.cv.panel.constants import restore_algo_mode_selection
        expected = {
            "en_US": {"Contours": ("threshold1", "Threshold 1", "Contours"),
                      "Seg-GrabCut": ("close_k", "Close", "Segmentation (GrabCut)")},
            "zh_CN": {"Contours": ("threshold1", "阈值 1", "轮廓"),
                      "Seg-GrabCut": ("close_k", "闭运算", "分割（GrabCut）")},
        }
        for method, (parameter, label, title) in expected[language].items():
            restore_algo_mode_selection(self.panel, {"ui_mode": "single_method", "single_method": method})
            editor = self.panel.method_params_editor
            yield self._settle(.2)
            control = editor.parameter_widget(parameter)
            if control is None or control.accessibleName() != label:
                raise AssertionError(f"Untranslated {language} parameter {method}/{parameter}")
            if self.panel.single_method_box.currentText() != title:
                raise AssertionError(f"Untranslated {language} operation title: {method}")
            params = editor.get_params()
            labels = {p.name: p.label for p in editor._schema}
            if any(any("\u0400" <= c <= "\u04ff" for c in text) for text in labels.values()):
                raise AssertionError(f"Russian labels remain in {language} {method}")
            scroll.ensureWidgetVisible(editor)
            yield self._settle(.2)
            screenshot = self.output / f"parameters-{language}-{method}.png"
            if not dock.grab().save(str(screenshot)):
                raise RuntimeError("Could not capture translated parameters")
            if editor.get_params() != params:
                raise AssertionError("Presentation altered CV values")
            self.final_evidence.setdefault("parameter_locales", []).append({
                "language": language, "method_id": method, "title": title,
                "labels": labels, "parameters": params, "screenshot": str(screenshot),
            })

    def _cleanup(self):
        for restore in self._restore:
            restore()
        self._restore.clear()
        if self._layout_state is not None:
            self.panel.layout_controller.restore(self._layout_state, persist=True)
            self.panel.layout_controller.flush()
            self._layout_state = None
