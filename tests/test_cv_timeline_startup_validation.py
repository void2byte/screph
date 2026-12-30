from importlib.machinery import ModuleSpec

import pytest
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


def _context(parent: QWidget | None, *, settings_provider) -> TimelineHostContext:
    return TimelineHostContext(
        host_id="test-host",
        source_type="screen",
        parent_widget=parent,
        playback_backend=None,
        frame_source=None,
        settings_provider=settings_provider,
    )


def test_validate_advanced_timeline_runtime_reports_missing_pyqtgraph(monkeypatch):
    monkeypatch.setattr(
        "screen_selector.cv.timeline.integration.validation.find_spec",
        lambda name: None if name == "pyqtgraph" else ModuleSpec(name, loader=None),
    )

    settings = TimelineModuleSettings()
    report = validate_advanced_timeline_runtime(
        _context(QWidget(), settings_provider=settings), settings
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
        _context(host, settings_provider=TimelineModuleSettings()),
    )

    widget = adapter.widget()
    assert isinstance(widget, TimelineInitializationErrorWidget)
    assert "pyqtgraph" in widget.validation_report.summary


@pytest.mark.parametrize("implementation", ["legacy", "advanced"])
def test_factory_creates_selected_timeline(qtbot, tmp_path, monkeypatch, implementation):
    from screen_selector.cv.timeline import settings
    from screen_selector.cv.timeline.adapters.advanced_timeline_adapter import (
        AdvancedTimelineAdapter,
    )
    from screen_selector.cv.timeline.adapters.legacy_timeline_adapter import (
        LegacyTimelineAdapter,
    )

    path = tmp_path / "timeline_settings.json"
    monkeypatch.setattr(settings, "timeline_settings_path", lambda: path)
    host = QWidget()
    qtbot.addWidget(host)
    context = _context(
        host, settings_provider={"implementation": implementation, "advanced_enabled": False}
    )
    adapter = TimelineImplementationFactory().create_capture_timeline(host, context)

    expected = LegacyTimelineAdapter if implementation == "legacy" else AdvancedTimelineAdapter
    assert isinstance(adapter, expected)
    assert not path.exists()
    adapter.cleanup()


def test_advanced_initialization_error_is_reported_without_switching_to_legacy(qtbot, monkeypatch):
    from screen_selector.cv.timeline.adapters import advanced_timeline_adapter

    def fail_startup(*args, **kwargs):
        raise RuntimeError("timeline startup failure")

    monkeypatch.setattr(advanced_timeline_adapter, "AdvancedTimelineAdapter", fail_startup)
    host = QWidget()
    qtbot.addWidget(host)
    adapter = TimelineImplementationFactory().create_capture_timeline(
        host, _context(host, settings_provider=TimelineModuleSettings())
    )

    widget = adapter.widget()
    assert isinstance(widget, TimelineInitializationErrorWidget)
    assert widget.validation_report.issues[0].code == "advanced_timeline_startup_failed"
    assert "timeline startup failure" in widget.validation_report.details_text()
