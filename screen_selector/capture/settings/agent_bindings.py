"""Explicit Capture editor projection shared by all settings surfaces."""

from dataclasses import fields
from settings_modules.control_bindings import ControlBinding, ViewModelBinding, control


class TimelineBinding(ControlBinding):
    def __init__(self, editor):
        self.editor = editor
        super().__init__(
            editor,
            {
                "timeline_module.implementation": (
                    lambda: (
                        "legacy"
                        if editor.timeline_legacy_chk.isChecked()
                        else "advanced"
                    ),
                    lambda value: editor.timeline_legacy_chk.setChecked(
                        value == "legacy"
                    ),
                    editor.timeline_legacy_chk,
                    lambda _: None,
                )
            },
            after_sync=self.project_committed,
        )

    def stored_values(self):
        from screen_selector.cv.timeline.settings import load_timeline_settings_strict

        return {
            "timeline_module.implementation": load_timeline_settings_strict().implementation
        }

    def project_committed(self, _changed):
        from screen_selector.cv.timeline.settings import load_timeline_settings_strict

        self.editor.timeline_settings = load_timeline_settings_strict()
        self.editor._refresh_runtime_timeline_implementation()


def bind_capture(editor):
    attrs = {
        "capture.fps": "fps_spin",
        "capture.export.auto_save": "auto_save_chk",
        "capture.playback.speed": "playback_speed_spin",
        "capture.playback.loop": "loop_playback_chk",
        "capture.source.source_type": "source_type_combo",
        "capture.source.backend": "backend_combo",
        "capture.source.camera_index": "camera_index_spin",
        "capture.source.source_path": "source_path_edit",
        "capture.source.stream_url": "stream_url_edit",
        "capture.source.auto_start_stream": "auto_start_stream_chk",
    }
    attrs["capture.recording_strategy"] = "recording_strategy_combo"
    result = [
        ControlBinding(
            editor,
            {k: control(getattr(editor, a)) for k, a in attrs.items()},
            after_sync=lambda _: editor._sync_source_dependent_controls(),
        )
    ]
    for prefix, attr in {
        "image_series": "image_series_settings",
        "action_sequence": "action_sequence_settings",
        "automation_context": "automation_context_settings",
        "user_actions": "user_action_settings",
        "privacy": "privacy_settings",
        "action_cv": "action_cv_consumer_settings",
        "timeline": "action_timeline_settings",
        "input_diagnostics": "input_diagnostics_settings",
    }.items():
        widget = getattr(editor, attr)
        model = widget.get_settings()
        result.append(
            ViewModelBinding(
                widget,
                {"capture." + prefix + "." + f.name: f.name for f in fields(model)},
                read_model=widget.get_settings,
                apply_model=widget.set_settings,
            )
        )
    scope = editor.capture_scope_settings

    def monitor_index(value):
        for index in range(scope.monitor_combo.count()):
            data = scope.monitor_combo.itemData(index)
            if isinstance(data, dict) and str(data.get("device_name") or "") == value:
                return index
        return -1

    def validate_monitor(value):
        from settings_modules.agent_settings import AgentSettingError

        if monitor_index(value) < 0:
            raise AgentSettingError("ui_value_unavailable")

    controls = {
        "capture.scope.mode": control(scope.scope_combo),
        "capture.scope.window_capture_cursor": control(scope.window_cursor_checkbox),
        "capture.scope.monitor_device_name": (
            lambda: str(
                (scope.monitor_combo.currentData() or {}).get("device_name") or ""
            ),
            lambda v: scope.monitor_combo.setCurrentIndex(monitor_index(v)),
            scope.monitor_combo,
            validate_monitor,
        ),
    }
    # Preserve the separate manual window-choice transaction and its OS lease.
    result.append(
        ControlBinding(
            scope, controls, after_sync=lambda _: scope._sync_target_controls()
        )
    )

    result.append(TimelineBinding(editor))
    return result
