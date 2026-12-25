"""Native General-setting demonstration with one temporary state owner."""

from shiboken6 import isValid

from ..guided_tour.visibility import clipped_rect, target_rect


class InteractionModeWalkthrough:
    def __init__(self, navigation):
        self.navigation = navigation
        self.page = self.settings = None
        self.original = None
        self.original_info_open = False

    def prepare(self):
        nav = self.navigation
        page = nav._open_main_page("settings_tab")
        if self.page is None:
            self.page, self.settings = page, page.settings_manager
            self.original = self.settings.get_setting("general.simplified_mode", expected_type=bool)
            self.original_info_open = page.simplified_mode_info.popup.isVisible()
        nav._maximize_host(nav.main_window)
        page.simplified_mode_info.popup.hide()
        yield from nav._point(page.interaction_group)
        yield from nav._point(page.simplified_mode_checkbox)
        yield from nav._point(page.simplified_mode_info)
        self._assert_visible()

    def _assert_visible(self, *, explanation_open=False):
        for widget in (self.page.simplified_mode_checkbox, self.page.simplified_mode_info):
            if not clipped_rect(widget, self.navigation.ex.host).contains(target_rect(widget)):
                raise RuntimeError("The simplified-mode control and information button are not fully visible")
        popup = self.page.simplified_mode_info.popup
        if explanation_open and (not popup.isVisible() or not popup.browser.toPlainText().strip()):
            raise RuntimeError("The simplified-mode explanation is not open")

    def present(self, enabled):
        if self.page is None:
            raise RuntimeError("The General setting was not prepared")
        nav, control = self.navigation, self.page.simplified_mode_checkbox
        info = self.page.simplified_mode_info
        info.popup.hide()
        changed = control.isChecked() != enabled
        if changed:
            yield from nav.ex.presentation.click(control)
        else:
            yield from nav._point(control)
        yield nav.ex.wait(
            lambda: control.isChecked() == enabled
            and self.settings.get_setting("general.simplified_mode", expected_type=bool) == enabled,
            "The General setting applied immediately", 5,
        )
        yield from nav.ex.presentation.click(info)
        yield nav.ex.wait(
            info.popup.isVisible, "The simplified-mode explanation is open", 5,
        )
        self._assert_visible(explanation_open=True)
        yield nav.ex.settle(nav.ex.presentation.timing.result_hold)
        return [{"target": control.objectName(), "action": "interaction_mode_changed",
                 "setting": "general.simplified_mode", "enabled": enabled,
                 "native_click": changed, "control_and_explanation_visible": True,
                 "explanation_target": info.objectName(), "explanation_visible": True}]

    def close(self):
        if self.original is None:
            return
        if isValid(self.page):
            info = self.page.simplified_mode_info
            info.popup.hide()
            self.page.simplified_mode_checkbox.setChecked(self.original)
            if self.original_info_open:
                info.click()
        else:
            self.settings.set_setting("general.simplified_mode", self.original)
        if self.settings.get_setting("general.simplified_mode", expected_type=bool) != self.original:
            raise RuntimeError("The original interaction mode was not restored")
        self.page = self.settings = self.original = None
        self.original_info_open = False
