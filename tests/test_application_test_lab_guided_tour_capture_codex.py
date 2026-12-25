"""Checks of a foreign source and bounded writing with the tour clock stopped."""
from copy import deepcopy
import json
from types import SimpleNamespace as NS

import pytest
from PySide6.QtCore import QObject

from application_test_lab.guided_tour.screen_capture_codex import (
    CaptureWallGuard, ScreenCaptureCodexChapter, verify_frame_source,
)
from application_test_lab.journeys.base import PrerequisiteUnavailable
from screph_capture.contracts import PhysicalRect
from screph_capture.window_contracts import WindowInfo
from screph_capture.window_target import WindowReference


TARGET = WindowInfo(WindowReference('win32', 'a' * 32, 'b' * 32, 123), 456,
                    'Screph Tour Target test', 'QtFixture', True, False, PhysicalRect(5, 7, 640, 360), 1)
META = dict(capture_provenance='native_capture_frame', capture_scope_mode='selected_window',
            capture_target=dict(kind='window', coordinate_space='screen_physical_px', provider='win32',
                                source_id=TARGET.reference.source_id, window_hint=TARGET.hint.to_dict(),
                                rect=dict(x=5, y=7, w=640, h=360), geometry_revision=1, sequence=1, captured_at_ns=123456),
            raw_size_px=dict(w=640, h=360), capture_origin=dict(x=5, y=7), device_pixel_ratio=1.0, captured_at_ns=123456)


@pytest.mark.parametrize('occupied', [
    'frames', 'sources', 'recording', 'paused', 'playback', 'stream',
    'pending_import', 'pending_update', 'active_import', 'auto_start', 'camera',
])
def test_rejected_capture_chapter_does_not_claim_or_clear_existing_owner(monkeypatch, occupied):
    monkeypatch.setattr('application_test_lab.guided_tour.screen_capture_codex.sys.platform', 'win32')
    calls = []
    widget = occupied_capture_widget(occupied, calls)
    selector = NS(screen_capture_widget=widget, ensure_capture_ui=lambda **_: calls.append('reveal'))
    chapter = ScreenCaptureCodexChapter(NS(selector=selector))
    with pytest.raises(PrerequisiteUnavailable):
        next(chapter.prepare())
    chapter.close()
    assert chapter.capture is None and chapter.settings_snapshot is None
    assert calls == []


def occupied_capture_widget(occupied, calls):
    source = NS(is_stream_active=occupied == 'stream',
                is_media_update_pending=occupied == 'pending_update',
                has_active_media_import=lambda: occupied == 'active_import')
    settings = NS(source_type='camera' if occupied == 'camera' else 'screen',
                  auto_start_stream=occupied == 'auto_start')
    capture = NS(
        model=NS(frame_manager=NS(get_timeline_media_source_specs=lambda:
                                 ['existing-source'] if occupied == 'sources' else []),
                 capture_settings=NS(source_settings=settings)),
        source_controller=source, is_recording=lambda: occupied == 'recording',
        is_paused=lambda: occupied == 'paused',
        playback_controller=NS(is_playing=occupied == 'playback'),
    )
    widget = NS(controller=capture, get_frame_count=lambda: 3 if occupied == 'frames' else 0,
                has_pending_media_import=lambda: occupied == 'pending_import',
                clear_project_timeline=lambda: calls.append('clear'))
    return widget


@pytest.mark.parametrize('occupied', ['frames', 'pending_import', 'stream'])
def test_complete_tour_rejects_capture_before_setup_and_cleanup_can_clear_it(qapp, tmp_path, monkeypatch, occupied):
    from application_test_lab.guided_tour.execution import GuidedTourExecution

    calls = []
    widget = occupied_capture_widget(occupied, calls)
    before = (widget.get_frame_count(), widget.controller.source_controller.is_stream_active,
              widget.has_pending_media_import())
    selector = NS(screen_capture_widget=widget)
    context = NS(workspace_root=tmp_path, ensure_selector=lambda: selector)
    (tmp_path / '.screph-tour-workspace.json').write_text(json.dumps({
        'format': 'screph.tour-workspace.v1', 'workspace': str(tmp_path)}), encoding='utf-8')
    ex = GuidedTourExecution(context, parameters={'chapter': 'screen_capture_codex'})
    monkeypatch.setattr(ex, '_metadata', lambda: {})
    monkeypatch.setattr(ex, '_write_tour_report', lambda status: calls.append(('report', status)))
    try:
        with pytest.raises(PrerequisiteUnavailable):
            next(ex._setup())
        ex.finish_status = 'blocked'
        ex._cleanup()
        assert not hasattr(ex, 'scene') and not hasattr(ex, 'cv_fixture')
        assert not ex.cleanup_errors
        assert calls == [('report', 'blocked')]
        assert before == (widget.get_frame_count(), widget.controller.source_controller.is_stream_active,
                          widget.has_pending_media_import())
    finally:
        ex.deleteLater()


@pytest.mark.parametrize('step', ['GT-403', 'GT-404'])
def test_dependent_capture_scenes_preserve_the_original_window_selection_blocker(step):
    selector = object()
    calls = []
    chapter = ScreenCaptureCodexChapter(NS(selector=selector, set_host=calls.append))
    chapter.recover_scene(PrerequisiteUnavailable('win32_timeout'))
    with pytest.raises(PrerequisiteUnavailable, match='^win32_timeout$'):
        next(chapter.run(step))
    chapter.close()
    assert calls == [selector]


def test_own_window_metadata_accepted():
    verify_frame_source(META, TARGET)


@pytest.mark.parametrize('field,value', [('source_id', 'another-claim'), ('provider', 'x11'),
    ('window_hint', dict(provider='win32', title='Unrelated window', class_name='QtFixture')), ('kind', 'monitor')])
def test_other_target_rejected(field, value):
    metadata = deepcopy(META)
    metadata['capture_target'][field] = value
    with pytest.raises(AssertionError):
        verify_frame_source(metadata, TARGET)


@pytest.mark.parametrize('change', [dict(capture_target_error='window_rect_mismatch'),
    dict(capture_scope_mode='selected_monitor'), dict(capture_provenance='imported_file'),
    dict(capture_target={}), dict(raw_size_px=dict(w=320, h=240)), dict(captured_at_ns=0)])
def test_fallback_and_missing_identity_rejected(change):
    with pytest.raises(AssertionError):
        verify_frame_source({**META, **change}, TARGET)


class Capture:
    def __init__(self):
        self.recording_controller = NS(recording_state='recording')
        self.calls = []

    def pause_recording(self):
        self.calls.append('pause')
        self.recording_controller.recording_state = 'paused'

    def resume_recording(self):
        self.calls.append('resume')
        self.recording_controller.recording_state = 'recording'

    def stop_recording(self):
        self.calls.append('stop')
        self.recording_controller.recording_state = 'stopped'


def test_pause_resume_and_wall_deadline_are_independent_of_tour_clock(qapp):
    tour = QObject()
    tour.clock = NS(paused=False)
    capture = Capture()
    time = [100.0]
    guard = CaptureWallGuard(tour, capture, now=lambda: time[0])
    try:
        guard.arm()
        tour.clock.paused = True
        guard.tick()
        guard.tick()
        assert capture.calls == ['pause']
        tour.clock.paused = False
        guard.tick()
        assert capture.calls == ['pause', 'resume']
        tour.clock.paused = True
        guard.tick()
        time[0] = 120.01
        guard.tick()
        assert capture.calls == ['pause', 'resume', 'pause', 'stop']
        assert guard.error and not guard.timer.isActive()
        guard.tick()
        assert capture.calls.count('stop') == 1
    finally:
        guard.disarm()


def test_disarmed_guard_has_no_late_owner_call(qapp):
    tour = QObject()
    tour.clock = NS(paused=False)
    capture = Capture()
    time = [0]
    guard = CaptureWallGuard(tour, capture, now=lambda: time[0])
    guard.arm()
    guard.disarm()
    time[0] = 100
    guard.tick()
    assert capture.calls == [] and not guard.error
