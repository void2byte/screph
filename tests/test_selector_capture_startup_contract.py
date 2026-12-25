from pathlib import Path


def test_selector_capture_and_cv_widgets_are_startup_invariants():
    dock_builder = Path(
        "screen_selector/selector/ui/shell/dock_builder.py"
    ).read_text(encoding="utf-8")
    setup = Path("screen_selector/selector/ui/shell/main_window_setup.py").read_text(
        encoding="utf-8"
    )

    assert "from screen_selector.capture.widget import ScreenCaptureWidget" in dock_builder
    assert "from screen_selector.selector.ui.cv_panel import CVPanel" in dock_builder
    assert "screen_capture_widget.temporal_source_service" in dock_builder
    assert "screen_capture_widget.model.frame_manager" not in dock_builder
    assert (
        "from screen_selector.cv.action_consumer.ui import ActionCvReviewPanel"
        in dock_builder
    )
    assert "def build_capture" not in dock_builder
    assert "DockBuilder().build_capture" not in setup
    assert "Capture UI was not created during selector startup." in setup
