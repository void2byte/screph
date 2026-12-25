"""Application-owned shortcut, tray, logging and runtime policy projections."""

from copy import deepcopy
from settings_modules.control_bindings import ControlBinding, control
from settings_modules.agent_settings import AgentSettingError


def bind_tray(page):
    return ControlBinding(
        page,
        page.settings_control_accessors(),
        after_sync=page.preferences_applied,
    )


def bind_logging(page):
    attrs = {
        "logging.level": "root_level_combo",
        "logging.to_file": "log_to_file_checkbox",
        "logging.console_enabled": "console_enabled_checkbox",
        "logging.crash_reports.enabled": "crash_enabled_checkbox",
        "logging.crash_reports.detailed_enabled": "detailed_crash_checkbox",
        "logging.crash_reports.auto_send": "crash_auto_send_checkbox",
        "logging.crash_reports.native_enabled": "native_crash_checkbox",
        "logging.crash_reports.all_threads": "all_threads_checkbox",
        "logging.crash_reports.session_log_enabled": "session_log_checkbox",
        "logging.crash_reports.offer_send_on_startup": "startup_prompt_checkbox",
        "logging.crash_reports.keep_reports": "keep_reports_spin",
    }
    if page._codegen_enabled:
        attrs["logging.module_levels.codegen"] = "codegen_level_combo"
    controls = {key: control(getattr(page, attr)) for key, attr in attrs.items()}
    controls.update(
        {
            "logging.module_flags." + key: control(widget)
            for key, widget in page._flag_checks.items()
        }
    )

    def apply_runtime(_changed):
        payload = page.logging_settings.load_effective(
            root_level_default=page._root_level_default()
        )
        page.logging_settings.apply_runtime(payload)
        from gui.crash_diagnostics import sync_gui_crash_diagnostics

        sync_gui_crash_diagnostics(page.settings_manager)
        page._refresh_crash_status()

    return ControlBinding(page, controls, after_sync=apply_runtime)


class ShortcutBinding(ControlBinding):
    def __init__(self, page):
        super().__init__(
            page,
            {
                "shortcuts.bindings": (page.editor.bindings, self.project, page.editor),
                "shortcuts.global_enabled": (
                    page.editor.global_enabled.isChecked,
                    self.project_enabled,
                    page.editor.global_enabled,
                ),
            },
        )

    def stored_values(self):
        service = self.page.shortcut_service
        bindings = dict(service.defaults)
        bindings.update(self.page.settings_manager.get_setting("shortcuts.bindings", {}, expected_type=dict))
        bindings, _issues = service.validate(bindings)
        return {
            "shortcuts.bindings": bindings,
            "shortcuts.global_enabled": self.page.settings_manager.get_setting(
                "shortcuts.global_enabled", True, expected_type=bool
            ),
        }

    def project(self, values):
        enabled_draft = self.page.editor.global_enabled.isChecked()
        self._reload_service()
        self.page._loaded = self.page.shortcut_service.bindings()
        self.page.editor.set_bindings(self.page._loaded)
        self.page.editor.set_global_enabled(enabled_draft)
        self.page._stale = False
        self.page._refresh()

    def _reload_service(self):
        applying = self.page._applying
        self.page._applying = True
        try:
            self.page.shortcut_service.reload()
        finally:
            self.page._applying = applying

    def project_enabled(self, value):
        """Synchronize the addressed switch while preserving a bindings draft."""
        draft = self.page.editor.bindings()
        loaded = dict(self.page._loaded)
        self._reload_service()
        self.page.editor.set_bindings(draft)
        self.page._loaded = loaded
        self.page._loaded_enabled = value
        self.page.editor.set_global_enabled(value)
        self.page._refresh()

    def validate_projection(self, patch):
        if "shortcuts.bindings" in patch:
            _, issues = self.page.shortcut_service.validate(patch["shortcuts.bindings"])
            if issues:
                raise AgentSettingError("shortcut_bindings_invalid")


def bind_runtime(page):
    controls = {
        "runtime_dependencies.advanced_mode_enabled": control(page.advanced_checkbox)
    }
    for key, attr in {
        "runtime_dependencies.ml_runtime_pack_download_url": "_ml_pack_download_url_edit",
        "runtime_dependencies.ml_runtime_pack_expected_signer_thumbprint": "_ml_pack_signer_thumbprint_edit",
        "runtime_dependencies.ml_runtime_pack_require_trusted_chain": "_ml_pack_trusted_chain_checkbox",
    }.items():
        widget = getattr(page, attr, None)
        if widget is not None:
            # Table controls can be rebuilt; resolve the current local owner each time.
            initial = control(widget)
            controls[key] = (
                lambda a=attr: control(getattr(page, a))[0](),
                lambda v, a=attr: control(getattr(page, a))[1](v),
                lambda a=attr: getattr(page, a),
            )

    def component_values():
        values = deepcopy(page._service.load_policy())
        for name, edit in page._external_payload_edits.items():
            values.setdefault(name, {})["external_payload_path"] = edit.text().strip()
        return values

    def project_components(_value):
        drafts = {
            key: accessor[0]()
            for key, accessor in controls.items()
            if key != "runtime_dependencies.components"
        }
        page._load_snapshot(refresh=False)
        from PySide6.QtCore import QSignalBlocker
        from PySide6.QtWidgets import QWidget

        blockers = [QSignalBlocker(w) for w in page.findChildren(QWidget)]
        try:
            for key, value in drafts.items():
                controls[key][1](value)
        finally:
            del blockers

    controls["runtime_dependencies.components"] = (
        component_values,
        project_components,
        page.dependencies_table,
    )
    return ControlBinding(
        page,
        controls,
        after_sync=lambda _: page.diagnostics_button.setVisible(
            page.advanced_checkbox.isChecked()
        ),
    )


from PySide6.QtCore import QSignalBlocker


class GeneralBinding:
    fields = {"ui.theme": "theme", "language": "language", "general.simplified_mode": "simplified_mode"}

    def __init__(self, page):
        self.page = page
        self.baseline = self.values()

    def values(self):
        return {
            "ui.theme": ("system", "light", "dark")[
                self.page.theme_combo.currentIndex()
            ],
            "language": self.page.language_combo.currentData(),
            "general.simplified_mode": self.page.simplified_mode_checkbox.isChecked(),
        }

    def sync(self, patch):
        if "general.simplified_mode" in patch:
            value = patch["general.simplified_mode"]
            with QSignalBlocker(self.page.simplified_mode_checkbox):
                self.page.simplified_mode_checkbox.setChecked(value)
            self.page.simplified_mode_changed.emit(value)
        if "ui.theme" in patch:
            value = patch["ui.theme"]
            with QSignalBlocker(self.page.theme_combo):
                self.page.theme_combo.setCurrentIndex(
                    self.page._theme_index_for_mode(value)
                )
            self.page._view_model = self.page._view_model.with_theme(value)
            self.page._apply_color_scheme(value)
        if "language" in patch:
            self.page.translation_manager.change_language(
                patch["language"], persist=False
            )
        self.baseline.update(
            {key: value for key, value in patch.items() if key in self.fields}
        )

    def target(self, key):
        if key == "general.simplified_mode":
            return self.page.simplified_mode_checkbox
        return self.page.theme_combo if key == "ui.theme" else self.page.language_combo
