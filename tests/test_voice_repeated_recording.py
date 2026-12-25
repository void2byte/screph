"""The record button keeps a repeated recording attached to its Selector request."""

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QWidget

from screen_selector.selector.integrations.voice.voice_annotation_adapter import (
    VoiceAnnotationHandler,
)
from tests.selector_voice_support import add_voice_target, install_voice_project
from tests.test_voice_mode_rotation import _Runtime, _Settings


@pytest.fixture
def handler(qtbot):
    window = QWidget()
    qtbot.addWidget(window)
    install_voice_project(window)
    settings = _Settings()
    instance = VoiceAnnotationHandler(
        window, settings, voice_session_runtime=_Runtime(settings)
    )
    yield instance
    instance.cleanup_resources()
    instance.deleteLater()


def test_done_during_repeated_recording_saves_both_parts(handler):
    updates = []
    handler.annotation_updated.connect(lambda delivery: updates.append(delivery.text))
    target = add_voice_target(handler.main_window_ref, 1, description="")
    handler.start_annotation(target, QPoint())
    view = handler.widget.view
    handles = handler.voice_session_runtime.handles

    view.record_button.click()
    QTest.qWait(30)
    assert handler.widget.get_annotation_text() == "первая часть"
    assert updates == []

    view.record_button.click()
    assert len(handles) == 2
    assert (
        handles[1].request.consumer_request_id
        == handles[0].request.consumer_request_id
    )
    view.done_button.click()
    QTest.qWait(30)

    assert handles[1].finish_calls == 1
    assert updates == ["первая часть вторая часть"]


def test_accepting_another_target_stops_the_repeated_recording(handler):
    updates = []
    handler.annotation_updated.connect(lambda delivery: updates.append(delivery.text))
    target = add_voice_target(handler.main_window_ref, 1, description="")
    handler.start_annotation(target, QPoint())
    record_button = handler.widget.view.record_button
    record_button.click()
    QTest.qWait(30)
    record_button.click()

    assert handler.force_finalize_annotation() is True
    QTest.qWait(30)

    assert handler.voice_session_runtime.handles[1].finish_calls == 1
    assert updates == ["первая часть вторая часть"]
