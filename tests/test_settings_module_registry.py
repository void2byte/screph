from settings_core.stores import get_nested
from settings_modules.settings_registry import (
    build_settings_registry,
    provider_defaults,
)


def test_settings_registry_includes_screen_selector_provider_keys():
    registry = build_settings_registry()

    assert registry.get("ui.theme") is not None
    assert registry.get("ui.last_settings_page") is not None
    assert registry.get("updates.auto_check_on_startup") is not None
    assert registry.get("selection.geometry.auto_assign_parent") is None
    assert registry.get("selection.geometry.auto_pan_enabled") is not None
    assert registry.get("selection.geometry.auto_pan_speed_percent") is not None
    cursor_mode_spec = registry.get(
        "selection.geometry.cursor_guides_cursor_mode"
    )
    assert cursor_mode_spec is not None
    assert cursor_mode_spec.choices == ("system", "coupled")
    assert registry.get("selection.voice_microphone_prewarm_mode") is not None
    assert registry.get("selection.edges.focus_mode") is not None
    assert registry.get("magnifier.relative_zoom") is not None
    assert registry.get("magnifier.static_zoom_enabled") is not None
    assert registry.get("magnifier.static_zoom_factor") is not None
    assert registry.get("magnifier.relative_zoom_factor") is None
    assert registry.get("magnifier.zoom_factor") is None
    assert registry.get("magnifier.size") is None
    assert registry.get("magnifier.grid_enabled") is None
    assert registry.get("magnifier.grid_size") is None
    assert registry.get("ide.selected_ide") is not None
    assert registry.get("code.mode") is not None
    assert registry.get("agent_handoff.default_variant") is None
    assert registry.get("pearai.enabled") is not None
    assert registry.get("pearai.workspace") is not None
    assert registry.get("codex_vscode.enabled") is not None
    assert registry.get("codex_vscode.extra_args") is not None
    assert registry.get("codex_vscode.auto_send_pending") is None
    assert registry.get("codex_vscode.readiness_strategy") is not None
    assert registry.get("codex_vscode.readiness_uia_timeout_ms") is None
    assert registry.get("codex_vscode.readiness_cdp_port") is None
    assert registry.get("codegen.enabled") is not None
    assert registry.get("codegen.project_dir") is not None
    assert registry.get("codegen.output_dir") is not None
    assert registry.get("codegen.editor.theme_mode") is not None
    assert registry.get("codegen.editor.font_size") is not None
    assert registry.get("codegen.editor.tab_size") is not None
    assert registry.get("codegen.editor.insert_spaces") is not None
    assert registry.get("codegen.editor.word_wrap") is not None
    assert registry.get("codegen.editor.minimap_enabled") is not None
    assert registry.get("codegen.editor.render_whitespace") is not None
    assert registry.get("codegen.editor.bracket_pair_colorization") is not None
    assert registry.get("codegen.openhands.workspace_mode") is not None
    assert registry.get("codegen.openhands.remote_host") is not None
    assert registry.get("codegen.openhands.remote_working_dir") is not None
    assert registry.get("codegen.openhands.remote_api_key_secret_id") is not None
    assert registry.get("codegen.openhands.remote_read_timeout_s") is not None
    assert registry.get("codegen.prompt_template") is None
    removed_automation_prefix = "clicker" + "mann"
    assert registry.get(f"{removed_automation_prefix}.enabled") is None
    assert registry.get(
        f"{removed_automation_prefix}.diagnostics_policy"
    ) is None
    assert registry.get("trae.enabled") is not None
    assert registry.get("window_commander.enabled") is not None
    assert registry.get("window_commander.char_delay") is not None
    assert registry.get("window_commander.message_timeout_ms") is not None
    assert registry.get("capture.fps") is not None
    assert registry.get("capture.recording_strategy") is not None
    assert registry.get("capture.source.source_type") is not None
    assert registry.get("capture.scope.mode") is not None
    assert registry.get("capture.scope.window_hint") is not None
    assert registry.get("capture.scope.monitor_device_name") is not None
    assert registry.get("capture.scope.window_capture_cursor") is not None
    assert registry.get("capture.scope.window_hwnd") is None
    assert registry.get("capture.scope.window_draw_border") is None
    assert registry.get("capture.image_series.filename_template") is not None
    assert registry.get("capture.user_actions.enabled") is not None
    assert registry.get("capture.user_actions.summary_document") is not None
    assert registry.get("capture.user_actions.full_document") is not None
    assert registry.get("capture.user_actions.poll_interval_ms") is not None
    assert registry.get("capture.action_sequence.enabled") is not None
    assert registry.get("capture.action_sequence.capture_after_delay_ms") is not None
    assert registry.get("capture.action_sequence.ring_buffer_interval_ms") is not None
    assert registry.get("capture.action_sequence.capture_on_mouse_click") is not None
    assert registry.get("capture.action_sequence.mouse_click_max_duration_ms") is not None
    assert registry.get("capture.action_sequence.capture_on_key_click") is not None
    assert registry.get("capture.action_sequence.key_click_max_duration_ms") is not None
    assert registry.get("capture.automation_context.agent_export_mode") is not None
    assert registry.get("capture.timeline.show_action_track") is not None
    assert registry.get("capture.input_diagnostics.provider_fallback") is not None
    assert registry.get("capture.privacy.redaction_enabled") is not None
    assert registry.get("cv.panel.auto_recalculate_result") is not None
    replacement = registry.get("cv.panel.confirm_method_replacement")
    assert replacement is not None and replacement.value_type is bool and replacement.default is True
    assert registry.get("cv.autotune.mode") is not None
    assert registry.get("cv.autotune.llm.timeout") is not None
    assert registry.get("cv.ocr.language") is not None
    assert registry.get("yolo.use_gpu") is not None
    assert registry.get("voice_recognition.recognizer_type") is not None
    assert registry.get("voice_recognition.streaming.interim_results") is not None
    assert registry.get("voice_annotation.audio_quality") is not None
    assert registry.get("voice_annotation.keep_microphone_warm") is None


def test_cv_provider_does_not_redeclare_legacy_root_keys():
    registry = build_settings_registry()

    legacy_keys = (
        "cv_auto_recalculate_result",
        "cv_save_params_history",
        "cv_save_results_data",
        "cv_confirm_factory_reset",
        "cv_preview_max_size",
        "cv_default_overlay_alpha",
        "cv_default_overlay_color_r",
        "cv_default_overlay_color_g",
        "cv_default_overlay_color_b",
        "cv_show_metrics",
        "cv_show_llm_debug_panel",
        "cv_save_ocr_images",
        "ocr_tesseract_path",
        "ocr_language",
        "cv_system_prompt",
        "cv_algorithm_selector_prompt",
        "cv_combined_prompt",
        "cv_algorithm_contexts",
    )

    for key in legacy_keys:
        assert registry.get(key) is None


def test_provider_defaults_include_selector_missing_defaults():
    defaults = provider_defaults(build_settings_registry())

    assert get_nested(defaults, "ui.theme") == "system"
    assert get_nested(defaults, "ui.last_settings_page") == 0
    assert get_nested(defaults, "updates.auto_check_on_startup") is True
    assert get_nested(defaults, "ai_agent.enabled") is False
    assert get_nested(defaults, "ai_agent.activation_mode") == "button_only"
    assert get_nested(defaults, "selection.geometry.auto_pan_enabled") is True
    assert get_nested(defaults, "selection.geometry.auto_pan_speed_percent") == 100
    assert (
        get_nested(defaults, "selection.geometry.cursor_guides_cursor_mode")
        == "system"
    )
    assert (
        get_nested(defaults, "selection.voice_microphone_prewarm_mode")
        == "disabled"
    )
    assert get_nested(defaults, "selection.edges.focus_mode") is False
    assert get_nested(defaults, "magnifier.relative_zoom") == 4.0
    assert get_nested(defaults, "magnifier.static_zoom_enabled") is False
    assert get_nested(defaults, "magnifier.static_zoom_factor") == 8.0
    assert get_nested(defaults, "ide.selected_ide") == "trae"
    assert get_nested(defaults, "ide.send_format", None) is None
    assert get_nested(defaults, "code.mode") == "pearai"
    assert get_nested(defaults, "agent_handoff.default_variant", None) is None
    assert get_nested(defaults, "pearai.enabled") is True
    assert get_nested(defaults, "pearai.executable_path") == ""
    assert get_nested(defaults, "codex_vscode.enabled") is True
    assert get_nested(defaults, "codex_vscode.extra_args") == ""
    assert get_nested(defaults, "codex_vscode.auto_send_pending", None) is None
    assert get_nested(defaults, "codex_vscode.readiness_strategy") == "fixed_delay"
    assert get_nested(
        defaults, "codex_vscode.readiness_require_before_send", None
    ) is None
    assert get_nested(defaults, "codex_vscode.readiness_fixed_delay_ms") == 5000
    assert get_nested(defaults, "codex_vscode.readiness_uia_timeout_ms", None) is None
    assert get_nested(defaults, "codex_vscode.readiness_uia_stable_ms", None) is None
    assert get_nested(defaults, "codex_vscode.readiness_cdp_port", None) is None
    assert get_nested(defaults, "codex_vscode.readiness_cdp_timeout_ms", None) is None
    assert get_nested(defaults, "codegen.enabled") is True
    assert get_nested(defaults, "codegen.project_dir") != ""
    assert get_nested(defaults, "codegen.output_dir") != ""
    assert get_nested(defaults, "codegen.prompt_template", None) is None
    assert get_nested(defaults, "codegen.validation.max_line_length", None) is None
    assert get_nested(defaults, "codegen.code_style.docstring_style", None) is None
    assert get_nested(defaults, "codegen.generation.add_logging", None) is None
    assert get_nested(defaults, "codegen.editor.theme_mode") == "auto"
    assert get_nested(defaults, "codegen.editor.font_size") == 13
    assert get_nested(defaults, "codegen.editor.tab_size") == 4
    assert get_nested(defaults, "codegen.editor.insert_spaces") is True
    assert get_nested(defaults, "codegen.editor.word_wrap") == "off"
    assert get_nested(defaults, "codegen.editor.minimap_enabled") is False
    assert get_nested(defaults, "codegen.editor.render_whitespace") == "selection"
    assert (
        get_nested(defaults, "codegen.editor.bracket_pair_colorization")
        is True
    )
    assert get_nested(defaults, "codegen.openhands.workspace_mode") == "local"
    assert get_nested(defaults, "codegen.openhands.remote_host") == ""
    assert get_nested(defaults, "codegen.openhands.remote_working_dir") == "/workspace"
    assert (
        get_nested(defaults, "codegen.openhands.remote_api_key_secret_id")
        == "codegen.openhands.remote_api_key"
    )
    assert get_nested(defaults, "codegen.openhands.remote_read_timeout_s") == 600
    removed_automation_prefix = "clicker" + "mann"
    assert get_nested(
        defaults, f"{removed_automation_prefix}.enabled", None
    ) is None
    assert get_nested(
        defaults,
        f"{removed_automation_prefix}.diagnostics_policy",
        None,
    ) is None
    assert get_nested(
        defaults,
        f"{removed_automation_prefix}.runtime_fix_policy",
        None,
    ) is None
    assert get_nested(defaults, "trae.enabled") is True
    assert get_nested(defaults, "window_commander.enabled") is True
    assert get_nested(defaults, "window_commander.char_delay") == 10
    assert get_nested(defaults, "window_commander.message_timeout_ms") == 250
    assert get_nested(defaults, "capture.fps") == 4
    assert get_nested(defaults, "capture.mode", None) is None
    assert get_nested(defaults, "capture.buffer.size_mb") == 1024
    assert get_nested(defaults, "capture.buffer.auto_flush", None) is None
    assert get_nested(defaults, "capture.buffer.flush_threshold", None) is None
    assert get_nested(defaults, "capture.recording_strategy") == "timed"
    assert get_nested(defaults, "capture.scope.mode") == "selected_region"
    assert get_nested(defaults, "capture.scope.window_hint") is None
    assert get_nested(defaults, "capture.scope.monitor_device_name") == ""
    assert get_nested(defaults, "capture.scope.window_capture_cursor") is True
    assert "window_hwnd" not in defaults["capture"]["scope"]
    assert "window_draw_border" not in defaults["capture"]["scope"]
    assert get_nested(defaults, "capture.image_series.format") == "png"
    assert get_nested(defaults, "capture.user_actions.enabled") is True
    assert get_nested(defaults, "capture.user_actions.summary_document") is True
    assert get_nested(defaults, "capture.user_actions.full_document") is True
    assert get_nested(defaults, "capture.user_actions.poll_interval_ms") == 20
    assert get_nested(defaults, "capture.action_sequence.enabled") is True
    assert get_nested(defaults, "capture.action_sequence.capture_on_key_up") is False
    assert get_nested(defaults, "capture.action_sequence.capture_on_mouse_click") is True
    assert get_nested(defaults, "capture.action_sequence.capture_on_key_click") is True
    assert get_nested(defaults, "capture.action_sequence.classify_mouse_clicks") is True
    assert get_nested(defaults, "capture.action_sequence.mouse_click_max_duration_ms") == 250
    assert get_nested(defaults, "capture.action_sequence.classify_key_clicks") is True
    assert get_nested(defaults, "capture.action_sequence.key_click_max_duration_ms") == 250
    assert get_nested(defaults, "capture.action_sequence.group_text_input") is True
    assert get_nested(defaults, "capture.action_sequence.ring_buffer_interval_ms") == 100
    assert get_nested(defaults, "capture.action_sequence.ring_buffer_max_age_ms") == 1000
    assert get_nested(defaults, "capture.automation_context.enabled") is True
    assert get_nested(defaults, "capture.automation_context.agent_export_mode") == "disabled"
    assert get_nested(defaults, "capture.timeline.show_action_track") is True
    assert get_nested(defaults, "capture.timeline.show_derived_before") is True
    assert get_nested(defaults, "capture.input_diagnostics.provider_fallback") == "disabled"
    assert get_nested(defaults, "capture.privacy.redaction_enabled") is False
    assert get_nested(defaults, "cv.panel.auto_recalculate_result") is True
    assert get_nested(defaults, "cv.autotune.mode") == "llm_only"
    assert get_nested(defaults, "cv.autotune.llm.enabled") is True
    assert get_nested(defaults, "cv.autotune.llm.timeout") == 30.0
    assert get_nested(defaults, "cv.autotune.llm.retry_count") == 0
    assert get_nested(defaults, "cv_panel.apply_to_full_image") is False
    assert get_nested(defaults, "cv_panel.per_segment_color") is False
    assert get_nested(defaults, "cv.ocr.language") == "eng"
    assert get_nested(defaults, "yolo.use_gpu") is False
    assert get_nested(defaults, "voice_recognition.recognizer_type") == "vosk"
    assert get_nested(defaults, "voice_recognition.openai.language") == "auto"
    assert get_nested(defaults, "voice_recognition.streaming.interim_results") is True
    assert get_nested(defaults, "voice_annotation.audio_quality") == "medium"
    assert (
        get_nested(defaults, "voice_annotation.keep_microphone_warm", None)
        is None
    )


def test_gui_provider_rejects_invalid_theme():
    registry = build_settings_registry()
    spec = registry.get("ui.theme")

    assert spec is not None
    assert spec.validate("system") == "system"
    try:
        spec.validate("neon")
    except Exception as exc:
        assert "ui.theme" in str(exc)
    else:
        raise AssertionError("ui.theme accepted an invalid value")


def test_training_execution_provider_accepts_every_declared_default():
    registry = build_settings_registry()
    keys = (
        "training.execution.default_executor",
        "training.execution.local_lifecycle",
        "training.execution.ray.dashboard_url",
        "training.execution.ray.auth_token_path",
        "training.execution.ray.local_exchange_root",
        "training.execution.ray.cluster_exchange_root",
        "training.execution.ray.storage_path",
        "training.execution.ray.num_workers",
        "training.execution.ray.use_gpu",
    )

    for key in keys:
        spec = registry.get(key)
        assert spec is not None
        assert spec.validate(spec.default_value()) == spec.default_value()

    for key in keys[2:]:
        assert registry.get(key).choices is None


def test_cv_provider_rejects_invalid_model_threshold():
    registry = build_settings_registry()
    spec = registry.get("yolo.confidence_threshold")

    assert spec is not None
    assert spec.validate(0.75) == 0.75
    try:
        spec.validate(2.0)
    except Exception as exc:
        assert "yolo.confidence_threshold" in str(exc)
    else:
        raise AssertionError("yolo.confidence_threshold accepted an invalid value")


def test_selector_provider_rejects_invalid_ui_color_and_magnifier_zoom():
    registry = build_settings_registry()
    color_spec = registry.get("ui.highlight_color")
    relative_spec = registry.get("magnifier.relative_zoom")
    static_spec = registry.get("magnifier.static_zoom_factor")

    assert color_spec is not None
    assert relative_spec is not None
    assert static_spec is not None
    assert color_spec.validate("#A1b2C3") == "#A1b2C3"
    assert relative_spec.validate(4.0) == 4.0
    assert static_spec.validate(8.0) == 8.0
    try:
        color_spec.validate("red")
    except Exception as exc:
        assert "ui.highlight_color" in str(exc)
    else:
        raise AssertionError("ui.highlight_color accepted an invalid value")
    try:
        relative_spec.validate(0.5)
    except Exception as exc:
        assert "magnifier.relative_zoom" in str(exc)
    else:
        raise AssertionError("magnifier.relative_zoom accepted an invalid value")
    try:
        static_spec.validate(65.0)
    except Exception as exc:
        assert "magnifier.static_zoom_factor" in str(exc)
    else:
        raise AssertionError("magnifier.static_zoom_factor accepted an invalid value")


def test_selector_provider_rejects_invalid_file_quality():
    registry = build_settings_registry()
    quality_spec = registry.get("files.jpg_quality")

    assert quality_spec is not None
    assert quality_spec.validate(90) == 90
    try:
        quality_spec.validate(0)
    except Exception as exc:
        assert "files.jpg_quality" in str(exc)
    else:
        raise AssertionError("files.jpg_quality accepted an invalid value")


def test_capture_provider_rejects_invalid_source_and_fps():
    registry = build_settings_registry()
    fps_spec = registry.get("capture.fps")
    source_spec = registry.get("capture.source.source_type")
    strategy_spec = registry.get("capture.recording_strategy")
    scope_spec = registry.get("capture.scope.mode")
    export_mode_spec = registry.get("capture.automation_context.agent_export_mode")
    fallback_spec = registry.get("capture.input_diagnostics.provider_fallback")

    assert fps_spec is not None
    assert source_spec is not None
    assert strategy_spec is not None
    assert scope_spec is not None
    assert export_mode_spec is not None
    assert fallback_spec is not None
    assert fps_spec.validate(30) == 30
    assert source_spec.validate("camera") == "camera"
    assert strategy_spec.validate("action_sequence") == "action_sequence"
    assert scope_spec.validate("active_monitor") == "active_monitor"
    assert scope_spec.validate("selected_monitor") == "selected_monitor"
    assert scope_spec.validate("selected_window") == "selected_window"
    assert export_mode_spec.validate("redacted") == "redacted"
    assert fallback_spec.validate("disabled") == "disabled"
    try:
        fps_spec.validate(0)
    except Exception as exc:
        assert "capture.fps" in str(exc)
    else:
        raise AssertionError("capture.fps accepted an invalid value")
    try:
        source_spec.validate("clipboard")
    except Exception as exc:
        assert "capture.source.source_type" in str(exc)
    else:
        raise AssertionError("capture.source.source_type accepted an invalid value")
    try:
        strategy_spec.validate("macro")
    except Exception as exc:
        assert "capture.recording_strategy" in str(exc)
    else:
        raise AssertionError("capture.recording_strategy accepted an invalid value")
    try:
        scope_spec.validate("desktop")
    except Exception as exc:
        assert "capture.scope.mode" in str(exc)
    else:
        raise AssertionError("capture.scope.mode accepted an invalid value")


def test_capture_window_hint_is_nullable_description_without_live_authority():
    registry = build_settings_registry()
    spec = registry.get("capture.scope.window_hint")
    hint = {"provider": "x11", "title": "Editor", "class_name": "EditorClass"}
    assert spec.validate(None) is None
    assert spec.validate(hint) == hint
    for invalid in ({**hint, "native_id": 123}, {**hint, "authority": "a" * 32},
                    {"window_hwnd": 123}, {**hint, "title": "a" * 513}):
        try:
            spec.validate(invalid)
        except Exception as exc:
            assert "capture.scope.window_hint" in str(exc)
        else:
            raise AssertionError("capture.scope.window_hint accepted live authority or malformed description")


def test_cv_provider_rejects_invalid_auto_tune_mode_and_threshold():
    registry = build_settings_registry()
    mode_spec = registry.get("cv.autotune.mode")
    threshold_spec = registry.get(
        "cv.autotune.llm.algorithm_selection_confidence_threshold"
    )

    assert mode_spec is not None
    assert threshold_spec is not None
    assert mode_spec.validate("llm_only") == "llm_only"
    assert mode_spec.validate("heuristic") == "heuristic"
    try:
        mode_spec.validate("llm_assisted")
    except Exception as exc:
        assert "cv.autotune.mode" in str(exc)
    else:
        raise AssertionError("cv.autotune.mode accepted a disabled legacy value")
    assert threshold_spec.validate(0.75) == 0.75
    try:
        mode_spec.validate("magic")
    except Exception as exc:
        assert "cv.autotune.mode" in str(exc)
    else:
        raise AssertionError("cv.autotune.mode accepted an invalid value")
    try:
        threshold_spec.validate(1.5)
    except Exception as exc:
        assert "cv.autotune.llm.algorithm_selection_confidence_threshold" in str(exc)
    else:
        raise AssertionError(
            "cv.autotune.llm.algorithm_selection_confidence_threshold "
            "accepted an invalid value"
        )


def test_ide_provider_has_no_removed_selection_send_format():
    registry = build_settings_registry()
    assert registry.get("ide.send_format") is None


def test_ide_provider_rejects_invalid_window_commander_timeout():
    registry = build_settings_registry()
    spec = registry.get("window_commander.message_timeout_ms")

    assert spec is not None
    assert spec.validate(250) == 250
    try:
        spec.validate(9)
    except Exception as exc:
        assert "window_commander.message_timeout_ms" in str(exc)
    else:
        raise AssertionError(
            "window_commander.message_timeout_ms accepted an invalid value"
        )


def test_voice_provider_rejects_invalid_recognizer_type():
    registry = build_settings_registry()
    spec = registry.get("voice_recognition.recognizer_type")

    assert spec is not None
    assert spec.validate("google") == "google"
    try:
        spec.validate("google_web")
    except Exception as exc:
        assert "voice_recognition.recognizer_type" in str(exc)
    else:
        raise AssertionError(
            "voice_recognition.recognizer_type accepted an invalid value"
        )
