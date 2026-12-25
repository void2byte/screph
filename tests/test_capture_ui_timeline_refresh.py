from types import SimpleNamespace

from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QVBoxLayout,
    QWidget,
)

from screen_selector.capture.ui.ui_components_manager import UIComponentsManager


_APP = QApplication.instance() or QApplication([])


class _DummyTranslationManager:
    def translate(self, text: str) -> str:
        return text

    def register_widget(self, widget) -> None:
        del widget


class _FakeRefreshTimelineWidget(QWidget):
    def __init__(self, parent: QWidget | None = None, snapshot=None):
        super().__init__(parent)
        self.current_snapshot = snapshot
        self.applied_snapshots = []
        self.source_types = []
        self.recording_states = []
        self.playback_states = []
        self.retranslate_calls = 0
        self.timeline_plugins = {}
        self.controls_variants = []

    def set_controls_variant(self, variant: str) -> None:
        self.controls_variants.append(str(variant))

    def set_source_type(self, source_type: str) -> None:
        self.source_types.append(source_type)

    def set_recording_state(self, state: str) -> None:
        self.recording_states.append(state)

    def set_playback_state(self, state: str) -> None:
        self.playback_states.append(state)

    def get_interval_selection_snapshot(self):
        return self.current_snapshot

    def apply_interval_selection_snapshot(self, snapshot) -> None:
        self.current_snapshot = snapshot
        self.applied_snapshots.append(snapshot)

    def retranslate_ui(self) -> None:
        self.retranslate_calls += 1

    def register_timeline_plugin(self, plugin) -> None:
        self.timeline_plugins[plugin.plugin_id] = plugin

    def unregister_timeline_plugin(self, plugin_id: str) -> None:
        self.timeline_plugins.pop(plugin_id, None)

    def refresh_timeline_tracks(self) -> None:
        return None


class _FakeRefreshTimelineAdapter:
    def __init__(self, host: QWidget, snapshot=None):
        self._widget = _FakeRefreshTimelineWidget(host, snapshot=snapshot)
        self.bind_calls = 0
        self.sync_calls = 0
        self.cleanup_calls = 0

    def widget(self) -> QWidget:
        return self._widget

    def bind(self) -> None:
        self.bind_calls += 1

    def sync_from_backend(self) -> None:
        self.sync_calls += 1

    def cleanup(self) -> None:
        self.cleanup_calls += 1
        self._widget.setParent(None)
        self._widget.deleteLater()


class _DeletedTimelineLike:
    def update_timeline(self, *_args):
        raise RuntimeError(
            "Internal C++ object (CVAdvancedTimelineWidget) already deleted."
        )

    def unbind(self):
        return None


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


def test_ui_components_manager_restores_widget_selection_snapshot_after_refresh(
    monkeypatch,
):
    initial_snapshot = {"selection_id": "sel_001"}
    created_adapters = []

    def _create_capture_timeline(self, host, context):
        del self, context
        snapshot = initial_snapshot if not created_adapters else None
        adapter = _FakeRefreshTimelineAdapter(host, snapshot=snapshot)
        created_adapters.append(adapter)
        return adapter

    monkeypatch.setattr(
        "screen_selector.cv.timeline.integration.factory.TimelineImplementationFactory.create_capture_timeline",
        _create_capture_timeline,
    )

    parent = _build_parent_widget()
    manager = UIComponentsManager(parent, _DummyTranslationManager())
    layout = QHBoxLayout()
    manager.setup_ui(layout)

    assert manager.get_timeline_selection_snapshot() == initial_snapshot

    manager.refresh_timeline_implementation()

    first_adapter, second_adapter = created_adapters
    assert first_adapter.cleanup_calls == 1
    assert second_adapter.bind_calls == 1
    assert second_adapter.sync_calls == 1
    assert second_adapter._widget.applied_snapshots == [initial_snapshot]
    assert manager.capture_bar is second_adapter._widget


def test_ui_components_manager_drops_deleted_timeline_reference():
    parent = _build_parent_widget()
    manager = UIComponentsManager(parent, _DummyTranslationManager())
    manager.capture_bar = _DeletedTimelineLike()
    manager.capture_bar_adapter = _DeletedTimelineLike()

    manager.update_timeline(0, 0)

    assert manager.capture_bar is None
    assert manager.capture_bar_adapter is None


def test_ui_components_manager_refresh_preserves_host_level_timeline_state(
    monkeypatch,
):
    created_adapters = []
    host_snapshot = {"selection_id": "sel_host"}

    def _create_capture_timeline(self, host, context):
        del self, context
        adapter = _FakeRefreshTimelineAdapter(host, snapshot=None)
        created_adapters.append(adapter)
        return adapter

    monkeypatch.setattr(
        "screen_selector.cv.timeline.integration.factory.TimelineImplementationFactory.create_capture_timeline",
        _create_capture_timeline,
    )

    parent = _build_parent_widget()
    manager = UIComponentsManager(parent, _DummyTranslationManager())
    layout = QHBoxLayout()
    manager.setup_ui(layout)
    manager.set_source_type("camera")
    manager.set_recording_state("paused")
    manager.set_playback_state("playing")
    manager.apply_timeline_selection_snapshot(host_snapshot)

    manager.refresh_timeline_implementation()

    second_adapter = created_adapters[1]
    assert second_adapter._widget.source_types[-1] == "camera"
    assert second_adapter._widget.recording_states[-1] == "paused"
    assert second_adapter._widget.playback_states[-1] == "playing"
    assert second_adapter._widget.applied_snapshots[-1] == host_snapshot


def test_ui_components_manager_publishes_current_timeline_presentation_host(
    monkeypatch,
):
    created_adapters = []

    def _create_capture_timeline(self, host, context):
        del self, context
        adapter = _FakeRefreshTimelineAdapter(host)
        created_adapters.append(adapter)
        return adapter

    monkeypatch.setattr(
        "screen_selector.cv.timeline.integration.factory.TimelineImplementationFactory.create_capture_timeline",
        _create_capture_timeline,
    )

    parent = _build_parent_widget()
    manager = UIComponentsManager(parent, _DummyTranslationManager())
    hosts = []
    manager.timeline_presentation_host_changed.connect(hosts.append)
    layout = QHBoxLayout()

    manager.setup_ui(layout)
    manager.refresh_timeline_implementation()

    assert hosts == [
        created_adapters[0]._widget,
        created_adapters[1]._widget,
    ]
    assert (
        manager.get_timeline_presentation_host()
        is created_adapters[1]._widget
    )


def _layout_holds(layout, widget) -> bool:
    """The timeline shares a nested row with the frame actions."""
    for index in range(layout.count()):
        item = layout.itemAt(index)
        if item.widget() is widget:
            return True
        if item.layout() is not None and _layout_holds(item.layout(), widget):
            return True
    return False


def test_ui_components_manager_portals_one_timeline_and_restores_capture_slot(
    monkeypatch,
):
    created_adapters = []

    def _create_capture_timeline(self, host, context):
        del self, context
        adapter = _FakeRefreshTimelineAdapter(host)
        created_adapters.append(adapter)
        return adapter

    monkeypatch.setattr(
        "screen_selector.cv.timeline.integration.factory.TimelineImplementationFactory.create_capture_timeline",
        _create_capture_timeline,
    )

    parent = _build_parent_widget()
    manager = UIComponentsManager(parent, _DummyTranslationManager())
    manager.setup_ui(QHBoxLayout())
    external_host = QWidget()
    QVBoxLayout(external_host)

    mounted = manager.mount_timeline_presentation(external_host)

    assert mounted is manager.capture_bar
    assert mounted.parentWidget() is external_host
    assert _layout_holds(external_host.layout(), mounted)
    assert not _layout_holds(manager._timeline_slot_layout, mounted)
    assert mounted.controls_variants[-1] == "step_only"

    manager.refresh_timeline_implementation()

    refreshed = manager.capture_bar
    assert refreshed is created_adapters[1]._widget
    assert refreshed.parentWidget() is external_host
    assert _layout_holds(external_host.layout(), refreshed)
    assert refreshed.controls_variants[-1] == "step_only"

    manager.release_timeline_presentation(external_host)

    assert manager.capture_bar is refreshed
    assert _layout_holds(manager._timeline_slot_layout, refreshed)
    assert refreshed.parentWidget() is manager._timeline_slot
    assert refreshed.controls_variants[-1] == "full"

    external_host.setProperty("capture_timeline_controls_variant", "full")
    mounted = manager.mount_timeline_presentation(external_host)
    assert mounted is refreshed
    assert refreshed.controls_variants[-1] == "full"

    manager.refresh_timeline_implementation()

    refreshed = manager.capture_bar
    assert refreshed.parentWidget() is external_host
    assert _layout_holds(external_host.layout(), refreshed)
    assert refreshed.controls_variants[-1] == "full"

    manager.release_timeline_presentation(external_host)
