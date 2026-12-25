"""Keep frame-only scenarios independent of a preceding CV draft."""

from copy import deepcopy

from screen_selector.cv.panel.constants import (
    MODE_KEY_ROLE, UI_MODE_NO_PROCESSING, set_current_algo_mode,
    get_current_algo_mode_key,
)


class CanvasCVFixture:
    def __init__(self, panel):
        from .cv_dirty_scope import CVParameterDirtyScope
        self.panel = panel
        self.mode = get_current_algo_mode_key(panel)
        self.params = deepcopy(panel.method_params_editor.get_params())
        self.dirty_scope = CVParameterDirtyScope(panel)
        self.checks = {name: getattr(panel, name).isChecked() for name in (
            "auto_recalculate_result_chk", "auto_apply_future_chk",
        )}

    def prepare(self):
        for name in self.checks:
            getattr(self.panel, name).setChecked(False)
        index = self.panel.mode_box.findData(UI_MODE_NO_PROCESSING, MODE_KEY_ROLE)
        if index < 0:
            raise RuntimeError("CV no-processing mode is unavailable")
        self.panel.mode_box.setCurrentIndex(index)
        self.panel.automatic_compute.invalidate()
        self.panel._params_dirty = False

    def close(self):
        panel = self.panel
        restoring = bool(getattr(panel, "_restoring_selection_analysis_state", False))
        panel._restoring_selection_analysis_state = True
        try:
            set_current_algo_mode(panel, self.mode)
            panel.method_params_editor.apply_external_params(self.params)
            for name, value in self.checks.items():
                getattr(panel, name).setChecked(value)
        finally:
            panel._restoring_selection_analysis_state = restoring
            panel.automatic_compute.invalidate()
            self.dirty_scope.restore()
