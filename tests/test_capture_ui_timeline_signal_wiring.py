from types import SimpleNamespace

import pytest
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QApplication, QHBoxLayout, QPushButton, QWidget

from screen_selector.capture.ui.capture_timeline_record_bar import (
    CaptureTimelineRecordBar,
)
from screen_selector.capture.ui.ui_components_manager import UIComponentsManager
_APP = QApplication.instance() or QApplication([])


@pytest.fixture
def owned_timeline_manager(qtbot):
    managers = []

    def own(parent, manager):
        qtbot.addWidget(parent)
        managers.append(manager)

    yield own
    for manager in reversed(managers):
        manager.cleanup()


class _DummyTranslationManager:
    def translate(self, text: str) -> str:
        return text

    def register_widget(self, widget) -> None:
        del widget


class _PlaybackBackendSpy:
    def __init__(self) -> None:
        self.start_calls = 0
        self.toggle_calls = 0
        self.prev_calls = 0
        self.next_calls = 0

    def start_playback(self) -> None:
        self.start_calls += 1

    def toggle_playback(self) -> None:
        self.toggle_calls += 1

    def prev_frame(self) -> None:
        self.prev_calls += 1

    def next_frame(self) -> None:
        self.next_calls += 1


class _FakeAdvancedTimelineWidget(QWidget):
    play_clicked = Signal()
    prev_frame_clicked = Signal()
    next_frame_clicked = Signal()
    first_frame_clicked = Signal()
    last_frame_clicked = Signal()
    timeline_changed = Signal(int)
    playback_speed_changed = Signal(float)
    loop_toggled = Signal(bool)
    record_clicked = Signal()
    pause_clicked = Signal()
    stop_clicked = Signal()
    play_requested = Signal()
    previous_frame_requested = Signal()
    next_frame_requested = Signal()
    track_item_clicked = Signal(str, object)
    timeline_clip_reorder_requested = Signal(object)
    timeline_media_clear_requested = Signal()
    delete_selected_frames_requested = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.transport_bar = SimpleNamespace(
            play_button=QPushButton("Play", self),
            next_button=QPushButton("Next", self),
            previous_button=QPushButton("Prev", self),
        )
        self.transport_bar.play_button.clicked.connect(self.play_requested.emit)
        self.transport_bar.play_button.clicked.connect(self.play_clicked.emit)
        self.transport_bar.next_button.clicked.connect(self.next_frame_requested.emit)
        self.transport_bar.next_button.clicked.connect(self.next_frame_clicked.emit)
        self.transport_bar.previous_button.clicked.connect(
            self.previous_frame_requested.emit
        )
        self.transport_bar.previous_button.clicked.connect(
            self.prev_frame_clicked.emit
        )

    def set_source_type(self, source_type: str) -> None:
        del source_type

    def set_recording_state(self, state: str) -> None:
        del state

    def set_playback_state(self, state: str) -> None:
        del state

    def set_playback_speed(self, speed: float) -> None:
        del speed

    def set_loop_enabled(self, enabled: bool) -> None:
        del enabled

    def update_timeline(self, current_frame: int, total_frames: int) -> None:
        enabled = total_frames > 0
        del current_frame
        self.transport_bar.play_button.setEnabled(enabled)
        self.transport_bar.next_button.setEnabled(enabled)
        self.transport_bar.previous_button.setEnabled(enabled)

    def update_timeline_position(self, frame_index: int) -> None:
        del frame_index

    def retranslate_ui(self) -> None:
        return None


class _FakeAdvancedAdapter:
    def __init__(self, host: QWidget, backend: _PlaybackBackendSpy):
        self._widget = _FakeAdvancedTimelineWidget(host)
        self._backend = backend

    def widget(self) -> QWidget:
        return self._widget

    def bind(self) -> None:
        self._widget.play_requested.connect(self._backend.start_playback)
        self._widget.previous_frame_requested.connect(self._backend.prev_frame)
        self._widget.next_frame_requested.connect(self._backend.next_frame)

    def unbind(self) -> None:
        return None

    def sync_from_backend(self) -> None:
        self._widget.set_source_type("screen")

    def cleanup(self) -> None:
        self._widget.setParent(None)
        self._widget.deleteLater()


class _FakeLegacyAdapter:
    def __init__(self, host: QWidget, backend: _PlaybackBackendSpy):
        self._widget = CaptureTimelineRecordBar(_DummyTranslationManager(), host)
        self._backend = backend

    def widget(self) -> QWidget:
        return self._widget

    def bind(self) -> None:
        self._widget.play_clicked.connect(self._backend.toggle_playback)
        self._widget.next_frame_clicked.connect(self._backend.next_frame)
        self._widget.prev_frame_clicked.connect(self._backend.prev_frame)

    def unbind(self) -> None:
        return None

    def sync_from_backend(self) -> None:
        self._widget.set_source_type("screen")

    def cleanup(self) -> None:
        self._widget.setParent(None)
        self._widget.deleteLater()


def _build_parent_widget(playback_backend=None) -> QWidget:
    widget = QWidget()
    QHBoxLayout(widget)
    widget.controller = SimpleNamespace(
        model=SimpleNamespace(
            capture_settings=SimpleNamespace(
                source_settings=SimpleNamespace(source_type="screen")
            )
        ),
        playback_controller=playback_backend,
    )
    return widget


def test_advanced_timeline_does_not_relay_playback_actions_to_legacy_controller(
    monkeypatch, owned_timeline_manager,
):
    backend = _PlaybackBackendSpy()

    def _create_capture_timeline(self, host, context):
        del self, context
        return _FakeAdvancedAdapter(host, backend)

    monkeypatch.setattr(
        "screen_selector.cv.timeline.integration.factory.TimelineImplementationFactory.create_capture_timeline",
        _create_capture_timeline,
    )

    parent = _build_parent_widget(backend)
    manager = UIComponentsManager(parent, _DummyTranslationManager())
    owned_timeline_manager(parent, manager)
    layout = parent.layout()
    manager.setup_ui(layout)
    manager.set_source_type("screen")
    manager.update_timeline(0, 5)

    relayed_calls = {
        "play": 0,
        "prev": 0,
        "next": 0,
    }
    manager.play_clicked.connect(
        lambda: relayed_calls.__setitem__("play", relayed_calls["play"] + 1)
    )
    manager.prev_frame_clicked.connect(
        lambda: relayed_calls.__setitem__("prev", relayed_calls["prev"] + 1)
    )
    manager.next_frame_clicked.connect(
        lambda: relayed_calls.__setitem__("next", relayed_calls["next"] + 1)
    )

    widget = manager.capture_bar
    assert isinstance(widget, _FakeAdvancedTimelineWidget)

    widget.transport_bar.play_button.click()
    widget.transport_bar.next_button.click()
    widget.transport_bar.previous_button.click()

    assert backend.start_calls == 1
    assert backend.toggle_calls == 0
    assert backend.next_calls == 1
    assert backend.prev_calls == 1
    assert relayed_calls == {"play": 0, "prev": 0, "next": 0}


def test_advanced_timeline_track_item_click_payload_reaches_capture_manager(
    monkeypatch, owned_timeline_manager,
):
    backend = _PlaybackBackendSpy()

    def _create_capture_timeline(self, host, context):
        del self, context
        return _FakeAdvancedAdapter(host, backend)

    monkeypatch.setattr(
        "screen_selector.cv.timeline.integration.factory.TimelineImplementationFactory.create_capture_timeline",
        _create_capture_timeline,
    )

    parent = _build_parent_widget(backend)
    manager = UIComponentsManager(parent, _DummyTranslationManager())
    owned_timeline_manager(parent, manager)
    layout = parent.layout()
    manager.setup_ui(layout)
    received: list[tuple[str, object]] = []
    manager.timeline_track_item_clicked.connect(
        lambda track_id, payload: received.append((track_id, payload))
    )

    widget = manager.capture_bar
    assert isinstance(widget, _FakeAdvancedTimelineWidget)

    widget.track_item_clicked.emit(
        "builtin.action_sequence",
        {"kind": "action_cv", "action_id": "act_000001"},
    )

    assert received == [
        (
            "builtin.action_sequence",
            {"kind": "action_cv", "action_id": "act_000001"},
        )
    ]


def test_advanced_timeline_clip_reorder_reaches_capture_manager(
    monkeypatch, owned_timeline_manager,
):
    backend = _PlaybackBackendSpy()

    def _create_capture_timeline(self, host, context):
        del self, context
        return _FakeAdvancedAdapter(host, backend)

    monkeypatch.setattr(
        "screen_selector.cv.timeline.integration.factory.TimelineImplementationFactory.create_capture_timeline",
        _create_capture_timeline,
    )

    parent = _build_parent_widget(backend)
    manager = UIComponentsManager(parent, _DummyTranslationManager())
    owned_timeline_manager(parent, manager)
    layout = parent.layout()
    manager.setup_ui(layout)
    received: list[object] = []
    manager.timeline_clip_reorder_requested.connect(received.append)

    widget = manager.capture_bar
    assert isinstance(widget, _FakeAdvancedTimelineWidget)

    widget.timeline_clip_reorder_requested.emit(
        {"kind": "media_clip", "clip_id": "media_clip_000001", "target_index": 0}
    )

    assert received == [
        {"kind": "media_clip", "clip_id": "media_clip_000001", "target_index": 0}
    ]


def test_advanced_timeline_clear_media_reaches_capture_manager(
    monkeypatch, owned_timeline_manager,
):
    backend = _PlaybackBackendSpy()

    def _create_capture_timeline(self, host, context):
        del self, context
        return _FakeAdvancedAdapter(host, backend)

    monkeypatch.setattr(
        "screen_selector.cv.timeline.integration.factory.TimelineImplementationFactory.create_capture_timeline",
        _create_capture_timeline,
    )

    parent = _build_parent_widget(backend)
    manager = UIComponentsManager(parent, _DummyTranslationManager())
    owned_timeline_manager(parent, manager)
    layout = parent.layout()
    manager.setup_ui(layout)
    received: list[bool] = []
    manager.timeline_media_clear_requested.connect(lambda: received.append(True))

    widget = manager.capture_bar
    assert isinstance(widget, _FakeAdvancedTimelineWidget)

    widget.timeline_media_clear_requested.emit()

    assert received == [True]


def test_advanced_timeline_delete_selection_reaches_capture_manager(
    monkeypatch, owned_timeline_manager,
):
    backend = _PlaybackBackendSpy()

    def _create_capture_timeline(self, host, context):
        del self, context
        return _FakeAdvancedAdapter(host, backend)

    monkeypatch.setattr(
        "screen_selector.cv.timeline.integration.factory.TimelineImplementationFactory.create_capture_timeline",
        _create_capture_timeline,
    )

    parent = _build_parent_widget(backend)
    manager = UIComponentsManager(parent, _DummyTranslationManager())
    owned_timeline_manager(parent, manager)
    layout = parent.layout()
    manager.setup_ui(layout)
    received: list[bool] = []
    manager.delete_selected_frames_requested.connect(lambda: received.append(True))

    widget = manager.capture_bar
    assert isinstance(widget, _FakeAdvancedTimelineWidget)

    widget.delete_selected_frames_requested.emit()

    assert received == [True]


def test_legacy_timeline_does_not_relay_playback_actions_twice(
    monkeypatch, owned_timeline_manager,
):
    backend = _PlaybackBackendSpy()

    def _create_capture_timeline(self, host, context):
        del self, context
        return _FakeLegacyAdapter(host, backend)

    monkeypatch.setattr(
        "screen_selector.cv.timeline.integration.factory.TimelineImplementationFactory.create_capture_timeline",
        _create_capture_timeline,
    )

    parent = _build_parent_widget()
    manager = UIComponentsManager(parent, _DummyTranslationManager())
    owned_timeline_manager(parent, manager)
    layout = parent.layout()
    manager.setup_ui(layout)
    manager.set_source_type("screen")
    manager.update_timeline(0, 5)

    calls = {
        "play": 0,
        "next": 0,
        "prev": 0,
    }
    manager.play_clicked.connect(lambda: calls.__setitem__("play", calls["play"] + 1))
    manager.next_frame_clicked.connect(
        lambda: calls.__setitem__("next", calls["next"] + 1)
    )
    manager.prev_frame_clicked.connect(
        lambda: calls.__setitem__("prev", calls["prev"] + 1)
    )

    widget = manager.capture_bar
    assert isinstance(widget, CaptureTimelineRecordBar)

    widget.play_btn.click()
    widget.next_frame_btn.click()
    widget.prev_frame_btn.click()

    assert backend.toggle_calls == 1
    assert backend.next_calls == 1
    assert backend.prev_calls == 1
    assert calls == {"play": 0, "next": 0, "prev": 0}
