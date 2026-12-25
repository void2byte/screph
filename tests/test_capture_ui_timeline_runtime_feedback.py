from types import SimpleNamespace

from PySide6.QtWidgets import QApplication, QBoxLayout, QHBoxLayout, QWidget

from screen_selector.capture.ui.ui_components_manager import UIComponentsManager
from screen_selector.cv.timeline.adapters.error_timeline_adapter import ErrorTimelineAdapter
from screen_selector.cv.timeline.integration.validation import (
    TimelineRuntimeValidationIssue,
    TimelineRuntimeValidationReport,
)


_APP = QApplication.instance() or QApplication([])


class _DummyTranslationManager:
    def translate(self, text: str) -> str:
        return text

    def register_widget(self, widget) -> None:
        del widget


def _build_parent_widget() -> QWidget:
    widget = QWidget()
    widget.controller = SimpleNamespace(
        model=SimpleNamespace(
            capture_settings=SimpleNamespace(
                source_settings=SimpleNamespace(source_type="screen")
            )
        ),
        playback_controller=None,
    )
    return widget


def test_ui_components_manager_surfaces_timeline_validation_message(monkeypatch):
    report = TimelineRuntimeValidationReport(
        implementation="advanced",
        issues=(
            TimelineRuntimeValidationIssue(
                code="missing_pyqtgraph",
                message="Advanced timeline requires the optional dependency 'pyqtgraph'.",
            ),
        ),
    )

    def _create_capture_timeline(self, host, context):
        del self, context
        return ErrorTimelineAdapter(host, report)

    monkeypatch.setattr(
        "screen_selector.cv.timeline.integration.factory.TimelineImplementationFactory.create_capture_timeline",
        _create_capture_timeline,
    )

    parent = _build_parent_widget()
    manager = UIComponentsManager(parent, _DummyTranslationManager())
    layout = QHBoxLayout()

    manager.setup_ui(layout)

    assert manager.statistics_panel is not None
    assert manager.source_panel is not None
    assert "pyqtgraph" in manager.statistics_panel.info_label.text()
    assert "pyqtgraph" in manager.source_panel.group.toolTip()
    assert manager.source_panel.group.toolTip().startswith("<qt>")

    manager.set_compact_mode(True)
    assert manager._top_row.direction() == QBoxLayout.Direction.TopToBottom
    assert manager._bottom_row.direction() == QBoxLayout.Direction.TopToBottom

    manager.set_compact_mode(False)
    assert manager._top_row.direction() == QBoxLayout.Direction.LeftToRight
    assert manager._bottom_row.direction() == QBoxLayout.Direction.LeftToRight

    manager.set_source_type("screen")
    manager.set_recording_state("stopped")
    manager.set_playback_state("stopped")
    manager.update_timeline(0, 0)
