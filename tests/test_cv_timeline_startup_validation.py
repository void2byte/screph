from importlib.machinery import ModuleSpec

from PySide6.QtWidgets import QApplication, QWidget

from screen_selector.cv.timeline.adapters.error_timeline_adapter import (
    TimelineInitializationErrorWidget,
)
from screen_selector.cv.timeline.integration.factory import TimelineImplementationFactory
from screen_selector.cv.timeline.integration.host_context import TimelineHostContext
from screen_selector.cv.timeline.integration.validation import (
    validate_advanced_timeline_runtime,
)
from screen_selector.cv.timeline.settings import TimelineModuleSettings


_APP = QApplication.instance() or QApplication([])


def _advanced_context(parent: QWidget | None) -> TimelineHostContext:
    return TimelineHostContext(
        host_id="test-host",
        source_type="screen",
        parent_widget=parent,
        playback_backend=None,
        frame_source=None,
        settings_provider=TimelineModuleSettings(implementation="advanced"),
    )


def test_validate_advanced_timeline_runtime_reports_missing_pyqtgraph(monkeypatch):
    monkeypatch.setattr(
        "screen_selector.cv.timeline.integration.validation.find_spec",
        lambda name: None if name == "pyqtgraph" else ModuleSpec(name, loader=None),
    )

    report = validate_advanced_timeline_runtime(
        _advanced_context(QWidget()),
        TimelineModuleSettings(implementation="advanced"),
    )

    assert report.is_valid is False
    assert report.issues
    assert report.issues[0].code == "missing_pyqtgraph"
    assert "pyqtgraph" in report.summary


def test_factory_returns_error_adapter_when_advanced_validation_fails(monkeypatch):
    monkeypatch.setattr(
        "screen_selector.cv.timeline.integration.validation.find_spec",
        lambda name: None if name == "pyqtgraph" else ModuleSpec(name, loader=None),
    )

    host = QWidget()
    adapter = TimelineImplementationFactory().create_capture_timeline(
        host,
        _advanced_context(host),
    )

    widget = adapter.widget()
    assert isinstance(widget, TimelineInitializationErrorWidget)
    assert "pyqtgraph" in widget.validation_report.summary
