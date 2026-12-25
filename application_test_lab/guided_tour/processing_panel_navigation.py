"""General settings and the native Canvas-to-processing handoff in the tour."""

from PySide6.QtWidgets import QCheckBox


class ProcessingPanelNavigation:
    def __init__(self, tour):
        self.t = tour
        self.window = tour.context.application.main_window
        self.settings = tour.context.application.settings_manager
        self.saved = dict(
            enabled=self.settings.get_setting("general.simplified_mode", expected_type=bool),
            visible=self.window.isVisible(), geometry=self.window.saveGeometry(),
            row=self.window.nav_list.currentRow(),
        )
        # Preparation and restoration are separate from the visible action.
        self.settings.set_setting("general.simplified_mode", False)

    def run(self, subject, restore_canvas):
        t, window = self.t, self.window
        yield from t.panel_focus.restore()
        window.showMaximized()
        window.raise_()
        window.activateWindow()
        t.set_host(window)
        yield t._settle(t.timing.feedback)
        page = next(index for index, spec in enumerate(window._page_specs)
                    if spec["attr"] == "settings_tab")
        row = next(index for index, (_item, target) in enumerate(window._nav_items) if target == page)
        item = window.nav_list.item(row)
        window.nav_list.scrollToItem(item)
        yield from t._click_widget(window.nav_list.viewport(),
                                  position=lambda: window.nav_list.visualItemRect(item).center())
        checkbox = window.findChild(QCheckBox, "general_simplified_mode")
        if checkbox is None:
            raise RuntimeError("General simplified-mode control is unavailable")
        if not checkbox.isChecked():
            yield from t._click_widget(checkbox)
        if not self.settings.get_setting("general.simplified_mode", expected_type=bool):
            raise AssertionError("The General setting did not reach Selector")
        t._add_evidence(simplified_mode_enabled=True, setting_route="general_checkbox")
        yield t._settle(t.timing.result_hold)

        t.set_host(t.selector)
        if not self.saved["visible"]:
            window.hide()
        t.selector.raise_()
        t.selector.activateWindow()
        yield t._settle(t.timing.feedback)
        # Start from another real ROI, then show the automatic handoff back to
        # the already configured primary area. No processing result is injected.
        yield from t._point_canvas(45, 35)
        yield from t._click_widget(t.scene.view, position=lambda: t.scene.point(45, 35))
        yield t._wait(lambda: t.scene.canvas.selection_subject != subject,
                     "Canvas did not select the secondary area", 5)
        yield from t.panel_focus.restore()
        dock = t.selector.capture_dock
        # The production dock intentionally has no Close action. Establish
        # the hidden-panel presentation context through the shared owner;
        # the scene demonstrates its automatic opening, not a disabled action.
        yield from t.panel_focus.present_canvas(restore_canvas)
        t._add_evidence(panel_hidden_as_presentation_precondition=True)
        yield t._wait(lambda: not dock.isVisible(), "The Canvas presentation did not hide the lower panel", 5)
        yield from t._point_canvas(400, 200)
        yield from t._click_widget(t.scene.view, position=lambda: t.scene.point(400, 200))
        yield t._wait(lambda: t.scene.canvas.selection_subject == subject
                     and dock.isVisible()
                     and t.selector.capture_tabs.currentWidget() is t.selector.cv_panel_scroll,
                     "Canvas selection did not open processing", 10)
        t._add_evidence(processing_tab_active=True, dock_opened_by_selection=True,
                        dock_height=dock.height())
        yield t._settle(2 * t.timing.result_hold)

    def close(self):
        self.settings.set_setting("general.simplified_mode", self.saved["enabled"])
        self.window.nav_list.setCurrentRow(self.saved["row"])
        self.window.restoreGeometry(self.saved["geometry"])
        self.window.setVisible(self.saved["visible"])
