from types import SimpleNamespace

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QLabel,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from screen_selector.capture.widget import ScreenCaptureWidget
from screen_selector.selector.ui.shell.capture_tabs_translation import (
    retranslate_capture_tabs,
)


_APP = QApplication.instance() or QApplication([])


class _DummyTranslationManager:
    def translate(self, text: str) -> str:
        return text

    def register_widget(self, widget) -> None:
        del widget


class _DummyView(QObject):
    storage_settings_clicked = Signal()

    def bind_clip_groups(self, _controller) -> None:
        return None


class _DummyController(QObject):
    frame_captured = Signal(object)
    frame_selected = Signal(int)
    media_import_state_changed = Signal(object)
    recording_started = Signal()
    recording_stopped = Signal()
    recording_paused = Signal()
    recording_resumed = Signal()
    export_finished = Signal(str)
    error_occurred = Signal(str)
    timeline_track_item_clicked = Signal(str, object)
    timeline_selection_changed = Signal()

    def __init__(self, parent, translation_manager, *, settings_manager=None):
        super().__init__(parent)
        del settings_manager
        self.parent_widget = parent
        self.translation_manager = translation_manager
        self.compact_mode_calls: list[bool] = []
        self.model = SimpleNamespace(frame_manager=object())
        # The widget binds clip groups and the storage settings button through the view.
        self.view = _DummyView(self)
        # Match the current close-admission snapshot of an idle Capture owner.
        self.recording_controller = SimpleNamespace(recording_state="idle")
        self.action_sequence_controller = SimpleNamespace(recording_state="idle")
        self.source_controller = SimpleNamespace(recording_state="idle", is_stream_active=False)
        self.export_controller = SimpleNamespace(is_exporting=False)
        self.action_cv_consumer_controller = SimpleNamespace(is_running=False)
        self._video_cut_jobs = SimpleNamespace(is_running=False)

    def retranslate_ui(self):
        return None

    def setup_ui(self, layout):
        container = QWidget()
        inner_layout = QVBoxLayout(container)
        for index in range(8):
            inner_layout.addWidget(QLabel(f"Row {index}", container))
        layout.addWidget(container)

    def set_compact_mode(self, enabled: bool = True) -> None:
        self.compact_mode_calls.append(bool(enabled))

    def refresh_timeline_implementation(self) -> None:
        return None

    def cleanup(self):
        return None


def test_screen_capture_widget_uses_internal_scroll_area_and_compact_mode(monkeypatch, qtbot):
    # This layout-only controller deliberately has no Capture owner authority.
    # Actual registration is exercised with real storage in test_capture_plugin_ports.
    monkeypatch.setattr("screen_selector.capture.plugin_host.install_capture_plugins", lambda owner: None)
    monkeypatch.setattr(
        "screen_selector.capture.widget.ScreenCaptureController",
        _DummyController,
    )

    widget = ScreenCaptureWidget(_DummyTranslationManager())
    qtbot.addWidget(widget)
    try:
        scroll_area = widget.findChild(QScrollArea)
        assert scroll_area is not None
        assert (
            scroll_area.horizontalScrollBarPolicy()
            == Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        assert (
            scroll_area.verticalScrollBarPolicy()
            == Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        assert widget.compact_mode is True
        assert widget.controller.compact_mode_calls == [True]
        with qtbot.waitSignal(widget.storage_settings_requested, timeout=1000):
            widget.controller.view.storage_settings_clicked.emit()
        assert widget.temporal_source_service is widget.temporal_source_service
        assert (
            widget.temporal_source_service._frame_manager
            is widget.controller.model.frame_manager
        )
    finally:
        widget.close()
        widget.deleteLater()
        _APP.processEvents()


class _FakeMainWindow:
    def tr(self, text: str) -> str:
        return text


def test_main_window_retranslate_keeps_capture_tab_named_capture(qtbot):
    capture_widget = QWidget()
    capture_tabs = QTabWidget()
    qtbot.addWidget(capture_tabs)
    capture_tabs.addTab(capture_widget, "Old")

    fake_main_window = _FakeMainWindow()
    fake_main_window.capture_tabs = capture_tabs
    fake_main_window.screen_capture_widget = capture_widget
    fake_main_window.tools_dock = None
    fake_main_window.info_dock = None
    fake_main_window.capture_dock = None
    fake_main_window.ui_manager = None

    retranslate_capture_tabs(fake_main_window)

    assert capture_tabs.tabText(0) == "Захват"


def test_capture_tabs_retranslate_delegates_to_feature_assets_review_widget(qtbot):
    feature_assets_review_widget = QWidget()
    calls = []
    feature_assets_review_widget.retranslate_ui = lambda: calls.append("feature-assets")
    capture_tabs = QTabWidget()
    qtbot.addWidget(capture_tabs)
    capture_tabs.addTab(feature_assets_review_widget, "Old")
    owner = SimpleNamespace(
        capture_tabs=capture_tabs,
        feature_assets_review_widget=feature_assets_review_widget,
    )

    retranslate_capture_tabs(owner)

    assert calls == ["feature-assets"]
    assert capture_tabs.tabText(0) == "Признаки"


def test_capture_tabs_retranslate_keeps_learning_workspace_tab_named(qtbot):
    learning_workspace_tab = QWidget()
    capture_tabs = QTabWidget()
    qtbot.addWidget(capture_tabs)
    capture_tabs.addTab(learning_workspace_tab, "Old")
    owner = SimpleNamespace(
        capture_tabs=capture_tabs,
        learning_workspace_tab=learning_workspace_tab,
    )

    retranslate_capture_tabs(owner)

    assert capture_tabs.tabText(0) == "Датасеты и обучение"
    assert "датасета" in capture_tabs.tabToolTip(0)
