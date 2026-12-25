import importlib


def test_capture_ui_and_legacy_timeline_import_without_cycle():
    ui_module = importlib.import_module(
        "screen_selector.capture.ui.ui_components_manager"
    )
    legacy_module = importlib.import_module(
        "screen_selector.cv.timeline.adapters.legacy_timeline_adapter"
    )

    assert hasattr(ui_module, "UIComponentsManager")
    assert hasattr(legacy_module, "LegacyTimelineAdapter")
