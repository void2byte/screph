from pathlib import Path
from types import SimpleNamespace

from screen_selector.cv.panel.settings_access import (
    APPLY_TO_FULL_IMAGE_KEY,
    AUTO_APPLY_FUTURE_SELECTION_KEY,
    AUTO_RECALCULATE_RESULT_KEY,
    AUTO_COMPUTE_COST_KEY,
    CONTROL_VALUES_KEY,
    CONFIRM_METHOD_REPLACEMENT_KEY,
    LAST_MODE_KEY,
    METHOD_PARAMS_KEY,
    PER_SEGMENT_COLOR_KEY,
    PIPELINE_STEP_SETTINGS_WINDOW_KEY,
    SAVE_SEGMENTS_MODE_KEY,
    SEGMENT_GEOMETRY_KEY,
    SHOW_LLM_DEBUG_PANEL_KEY,
    CVPanelSettingsState,
    confirm_method_replacement_for_panel,
    save_confirm_method_replacement_for_panel,
    load_cv_panel_method_params_for_panel,
    load_cv_panel_step_settings_window_geometry_for_panel,
    save_cv_panel_control_values_for_panel,
    save_cv_panel_auto_recalculate_result_for_panel,
    save_cv_panel_auto_compute_cost_for_panel,
    save_cv_panel_last_mode_for_panel,
    save_cv_panel_method_params_for_panel,
    save_cv_panel_show_llm_debug_panel_for_panel,
    save_cv_panel_step_settings_window_geometry_for_panel,
)
from settings_core.issues import get_settings_issue_reporter


class _FakeSettingsManager:
    def __init__(self, values=None):
        self.values = dict(values or {})
        self.saved = {}

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value

    def set_setting(self, key, value):
        self.saved[key] = value
        self.values[key] = value
        return True


class _BrokenSettingsManager:
    def get_setting(self, *_args, **_kwargs):
        raise RuntimeError("settings read failed")


def test_cv_panel_settings_state_loads_typed_values():
    settings = CVPanelSettingsState.load(
        _FakeSettingsManager(
            {
                APPLY_TO_FULL_IMAGE_KEY: 1,
                AUTO_APPLY_FUTURE_SELECTION_KEY: 0,
                AUTO_RECALCULATE_RESULT_KEY: 0,
                SEGMENT_GEOMETRY_KEY: "polygon",
                SAVE_SEGMENTS_MODE_KEY: "mask_each",
                PER_SEGMENT_COLOR_KEY: 1,
                CONTROL_VALUES_KEY: {"alpha_slider": 128, "show_overlay_chk": False},
                LAST_MODE_KEY: {
                    "ui_mode": "single_method",
                    "single_method": "Edges",
                },
                SHOW_LLM_DEBUG_PANEL_KEY: 1,
            }
        )
    )

    assert settings.apply_to_full_image is True
    assert settings.auto_apply_future_selection is False
    assert settings.auto_recalculate_result is False
    assert settings.segment_geometry == "polygon"
    assert settings.save_segments_mode == "mask_each"
    assert settings.per_segment_color is True
    assert settings.control_values["alpha_slider"] == 128
    assert settings.last_mode == {
        "ui_mode": "single_method",
        "single_method": "Edges",
    }
    assert settings.show_llm_debug_panel is True


def test_cost_policy_defaults_on_and_persists_explicit_opt_out():
    from screen_selector.cv.settings_schema import get_cv_provider

    manager = _FakeSettingsManager()
    panel = SimpleNamespace(mw=SimpleNamespace(settings_manager=manager))
    assert CVPanelSettingsState.load(manager).auto_compute_cost is True
    assert save_cv_panel_auto_compute_cost_for_panel(panel, False)
    assert CVPanelSettingsState.load(manager).auto_compute_cost is False
    spec = next(item for item in get_cv_provider().specs if item.key == AUTO_COMPUTE_COST_KEY)
    assert spec.value_type is bool and spec.default is True


def test_replacement_confirmation_persists_and_reset_restores_prompt(tmp_path):
    from settings_core import JsonSettingsStore, SettingsRegistry, SettingsScope, SettingsService
    from screen_selector.cv.settings_schema import get_cv_provider

    registry = SettingsRegistry()
    registry.register_provider(get_cv_provider())
    spec = registry.get(CONFIRM_METHOD_REPLACEMENT_KEY)
    assert spec.scope == SettingsScope.USER
    store = JsonSettingsStore(tmp_path / "settings.json")
    service = SettingsService(registry, store)
    backend = SimpleNamespace(get_setting=service.get, set_setting=service.set)
    panel = SimpleNamespace(mw=SimpleNamespace(settings_manager=backend))
    assert confirm_method_replacement_for_panel(panel) is True
    assert save_confirm_method_replacement_for_panel(panel, False)
    reloaded = SettingsService(registry, JsonSettingsStore(store.path))
    backend.get_setting = reloaded.get
    backend.set_setting = reloaded.set
    assert confirm_method_replacement_for_panel(panel) is False
    reloaded.set(CONFIRM_METHOD_REPLACEMENT_KEY, spec.default)
    assert confirm_method_replacement_for_panel(panel) is True
    # Invalid persisted data is diagnosed and keeps confirmation enabled.
    store.save({"cv": {"panel": {"confirm_method_replacement": "invalid"}}})
    reporter = get_settings_issue_reporter()
    reporter.clear()
    reloaded.load()
    assert confirm_method_replacement_for_panel(panel) is True
    assert any(issue.key == CONFIRM_METHOD_REPLACEMENT_KEY for issue in reporter.issues())


def test_cursor_pick_last_mode_is_migrated_and_persisted_once():
    manager = _FakeSettingsManager(
        {
            LAST_MODE_KEY: {
                "ui_mode": "cursor_pick",
                "single_method": "Contours",
            }
        }
    )

    settings = CVPanelSettingsState.load(manager)

    expected = {
        "ui_mode": "single_method",
        "single_method": "Contours",
    }
    assert settings.last_mode == expected
    assert manager.saved[LAST_MODE_KEY] == expected

    manager.saved.clear()
    assert CVPanelSettingsState.load(manager).last_mode == expected
    assert LAST_MODE_KEY not in manager.saved


def test_legacy_cursor_pick_label_is_migrated_to_current_state_once():
    manager = _FakeSettingsManager({LAST_MODE_KEY: "Под курсором"})

    settings = CVPanelSettingsState.load(manager)

    expected = {
        "ui_mode": "single_method",
        "single_method": "",
    }
    assert settings.last_mode == expected
    assert manager.saved[LAST_MODE_KEY] == expected


def test_cv_panel_auto_apply_is_disabled_by_default():
    assert CVPanelSettingsState().auto_apply_future_selection is False
    assert CVPanelSettingsState().auto_recalculate_result is True


def test_cv_panel_settings_state_reports_broken_backend_before_defaults():
    reporter = get_settings_issue_reporter()
    reporter.clear()

    settings = CVPanelSettingsState.load(
        _BrokenSettingsManager(),
        context="unit broken cv panel state",
    )

    assert settings == CVPanelSettingsState()
    issue_keys = {issue.key for issue in reporter.issues()}
    assert APPLY_TO_FULL_IMAGE_KEY in issue_keys
    assert SHOW_LLM_DEBUG_PANEL_KEY in issue_keys


def test_cv_panel_settings_save_helpers_use_flat_keys():
    manager = _FakeSettingsManager()
    panel = SimpleNamespace(mw=SimpleNamespace(settings_manager=manager))

    assert save_cv_panel_control_values_for_panel(
        panel,
        {"alpha_slider": 99, "show_overlay_chk": True},
    )
    assert save_cv_panel_auto_recalculate_result_for_panel(panel, False)
    assert save_cv_panel_last_mode_for_panel(
        panel,
        {"ui_mode": "single_method", "single_method": "Color"},
    )
    assert save_cv_panel_show_llm_debug_panel_for_panel(panel, True)
    assert manager.saved[AUTO_RECALCULATE_RESULT_KEY] is False

    assert manager.saved[CONTROL_VALUES_KEY]["alpha_slider"] == 99
    assert manager.saved[LAST_MODE_KEY] == {
        "ui_mode": "single_method",
        "single_method": "Color",
    }
    assert manager.saved[SHOW_LLM_DEBUG_PANEL_KEY] is True


def test_panel_updates_stop_when_existing_entries_cannot_be_read():
    class Backend(_FakeSettingsManager):
        def get_setting(self, key, default=None, expected_type=None):
            reads.append((key, expected_type))
            if expected_type is not None:
                raise TypeError("cannot decode mapping")
            return default

    reads = []
    backend = Backend()
    panel = SimpleNamespace(mw=SimpleNamespace(settings_manager=backend))
    reporter = get_settings_issue_reporter()
    reporter.clear()
    try:
        assert save_cv_panel_method_params_for_panel(panel, "Edges", {"k": 3}) is False
        assert save_cv_panel_step_settings_window_geometry_for_panel(
            panel, "ocr", {"x": 30, "y": 40, "w": 520, "h": 520}
        ) is False
        assert reads == [(METHOD_PARAMS_KEY, dict), (PIPELINE_STEP_SETTINGS_WINDOW_KEY, dict)]
        assert backend.saved == {}
        assert [(issue.key, issue.reason) for issue in reporter.issues()] == [
            (METHOD_PARAMS_KEY, "read_failed"),
            (PIPELINE_STEP_SETTINGS_WINDOW_KEY, "read_failed"),
        ]
    finally:
        reporter.clear()


def test_cv_panel_method_params_helpers_use_root_mapping():
    manager = _FakeSettingsManager(
        {
            METHOD_PARAMS_KEY: {
                "Edges": {"threshold1": 50},
                "Color": {"tolerance": 10},
            }
        }
    )
    panel = SimpleNamespace(mw=SimpleNamespace(settings_manager=manager))

    assert load_cv_panel_method_params_for_panel(panel, "Edges") == {
        "threshold1": 50
    }
    assert save_cv_panel_method_params_for_panel(
        panel,
        "Text / OCR",
        {"language": "eng"},
    )

    assert manager.saved[METHOD_PARAMS_KEY]["Edges"] == {"threshold1": 50}
    assert manager.saved[METHOD_PARAMS_KEY]["Text / OCR"] == {"language": "eng"}


def test_cv_panel_step_settings_window_helpers_use_root_mapping():
    manager = _FakeSettingsManager(
        {
            PIPELINE_STEP_SETTINGS_WINDOW_KEY: {
                "edges": {"x": 10, "y": 20, "w": 640, "h": 480}
            }
        }
    )
    panel = SimpleNamespace(mw=SimpleNamespace(settings_manager=manager))

    assert load_cv_panel_step_settings_window_geometry_for_panel(
        panel,
        "edges",
    ) == {"x": 10, "y": 20, "w": 640, "h": 480}
    assert save_cv_panel_step_settings_window_geometry_for_panel(
        panel,
        "ocr",
        {"x": 30, "y": 40, "w": 520, "h": 520},
    )

    assert manager.saved[PIPELINE_STEP_SETTINGS_WINDOW_KEY]["edges"] == {
        "x": 10,
        "y": 20,
        "w": 640,
        "h": 480,
    }
    assert manager.saved[PIPELINE_STEP_SETTINGS_WINDOW_KEY]["ocr"] == {
        "x": 30,
        "y": 40,
        "w": 520,
        "h": 520,
    }


def test_cv_panel_runtime_files_use_settings_access_boundary():
    no_direct_settings_paths = [
        Path("screen_selector/cv/panel/state.py"),
        Path("screen_selector/cv/panel/params.py"),
        Path("screen_selector/cv/panel/tooltips.py"),
        Path("screen_selector/cv/panel/widget_setup.py"),
        Path("screen_selector/cv/segmentation/modes.py"),
        Path("screen_selector/cv/auto_tune/ui.py"),
        Path("screen_selector/cv/methods/core/params_store.py"),
        Path("screen_selector/cv/pipeline/ui/step_settings_dialog.py"),
        Path("screen_selector/selector/ui/cv_panel.py"),
    ]

    for path in no_direct_settings_paths:
        source = path.read_text(encoding="utf-8")
        assert "get_setting(" not in source
        assert "set_setting(" not in source
        assert '"cv_panel.' not in source
        assert "'cv_panel." not in source
        assert '"cv_show_llm_debug_panel' not in source
        assert "'cv_show_llm_debug_panel" not in source
        assert '"cv.panel.show_llm_debug_panel' not in source
        assert "'cv.panel.show_llm_debug_panel" not in source

    mode_source = Path("screen_selector/cv/panel/mode.py").read_text(
        encoding="utf-8"
    )
    assert '"cv_panel.' not in mode_source
    assert "'cv_panel." not in mode_source
    assert '"cv_show_llm_debug_panel' not in mode_source
    assert "'cv_show_llm_debug_panel" not in mode_source
    assert '"cv.panel.show_llm_debug_panel' not in mode_source
    assert "'cv.panel.show_llm_debug_panel" not in mode_source

    direct_leaf_keys = [
        "cv_panel.method_params.",
        "cv_panel.pipeline.step_settings_window.",
        "cv_panel.per_segment_color",
    ]
    for path in [
        Path("screen_selector/cv/methods/core/params_store.py"),
        Path("screen_selector/cv/pipeline/ui/step_settings_dialog.py"),
        Path("screen_selector/selector/ui/cv_panel.py"),
    ]:
        source = path.read_text(encoding="utf-8")
        for key in direct_leaf_keys:
            assert key not in source
