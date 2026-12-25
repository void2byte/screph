"""Pure chapter contracts. These are not tests of Windows capture or Qt signals."""
from datetime import datetime, timedelta
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace as NS
import ast
import importlib.util
import threading

import pytest

from application_test_lab.guided_tour.screen_capture import (
    ScreenCaptureChapter, acquisition_stopped, markers, matching_fixture_window,
    require_series, require_source, restore_window_selection, stop_reason,
)
from application_test_lab.guided_tour.screen_capture_story import document
from application_test_lab.guided_tour.scenario import select, validate
from screph_capture.contracts import PhysicalRect
from screph_capture.window_contracts import WindowInfo
from screph_capture.window_target import WindowReference
from window_capture_test_support import session_factory

TARGET = WindowInfo(WindowReference('win32', 'a' * 32, 'b' * 32, 123), 321,
                    'Only our window', 'QtFixture', True, False, PhysicalRect(5, 7, 640, 360), 1)
FIXTURE = dict(hwnd=123, process_id=321, title=TARGET.title)


def source():
    target = dict(kind='window', coordinate_space='screen_physical_px', rect=dict(x=5, y=7, w=640, h=360),
                  provider='win32', source_id=TARGET.reference.source_id, window_hint=TARGET.hint.to_dict(),
                  geometry_revision=2, sequence=7, captured_at_ns=123456)
    return dict(capture_provenance='native_capture_frame', capture_scope_mode='selected_window',
                capture_target=target, raw_size_px=dict(w=640, h=360), device_pixel_ratio=1.0,
                capture_origin=dict(x=5, y=7), captured_at_ns=123456)


def series():
    start = datetime(2026, 9, 19, 12)
    return [dict(index=i, stored_at=(start + timedelta(seconds=i / 4)).isoformat(),
                 observed_monotonic=100 + i / 4, sha256=f'{i:064x}', timeline_id='timeline-1',
                 timeline_revision=i + 2, native_sequence=i + 1) for i in range(12)]


def test_exact_source():
    require_source(source(), TARGET, (640, 360))


@pytest.mark.parametrize('fault', ['monitor', 'provider', 'source_id', 'class_name', 'title', 'pixels', 'mismatch',
                                 'geometry_revision', 'sequence', 'captured_at_ns', 'timestamp', 'origin', 'dpr', 'saved_hwnd'])
def test_wrong_source_is_not_success(fault):
    data = source()
    if fault == 'monitor': data['capture_scope_mode'] = 'selected_monitor'
    elif fault == 'pixels': data['raw_size_px']['w'] = 512
    elif fault == 'mismatch': data['capture_target_error'] = {'kind': 'window_rect_mismatch'}
    elif fault in {'class_name', 'title'}: data['capture_target']['window_hint'][fault] = 'another'
    elif fault in {'geometry_revision', 'sequence', 'captured_at_ns'}: data['capture_target'][fault] = 0
    elif fault == 'timestamp': data['captured_at_ns'] += 1
    elif fault == 'origin': data['capture_origin']['x'] += 1
    elif fault == 'dpr': data['device_pixel_ratio'] = 1.5
    elif fault == 'saved_hwnd': data['capture_target']['window_hwnd'] = FIXTURE['hwnd']
    else:
        data['capture_target'][fault] = 'another'
    with pytest.raises(AssertionError):
        require_source(data, TARGET, (640, 360))


def test_same_hwnd_and_labels_cannot_replace_the_accepted_claim():
    replaced = replace(TARGET, reference=replace(TARGET.reference, token='c' * 32))
    with pytest.raises(AssertionError):
        require_source(source(), replaced, (640, 360))


def test_geometry_revision_belongs_to_frame_not_earlier_catalogue():
    require_source(source(), replace(TARGET, rect=PhysicalRect(10, 20, 512, 288)), (640, 360))


def test_fixture_matches_only_actual_typed_catalogue_row():
    assert matching_fixture_window([None, TARGET.to_dict(), TARGET], FIXTURE) is TARGET
    for rows in ([TARGET.to_dict()], [replace(TARGET, process_id=322)], [TARGET, TARGET]):
        with pytest.raises(AssertionError):
            matching_fixture_window(rows, FIXTURE)


def test_recorded_series():
    result = require_series(series())
    assert result == dict(frames=12, stored_span_s=2.75, different_frames=12)


@pytest.mark.parametrize('fault', ['few', 'many', 'frozen', 'first_two', 'time', 'observer', 'timeline', 'ordinal', 'revision', 'sequence'])
def test_bad_series_fails(fault):
    rows = series()
    if fault == 'few': rows = rows[:7]
    elif fault == 'many': rows *= 5
    elif fault == 'frozen':
        for row in rows: row['sha256'] = rows[0]['sha256']
    elif fault == 'first_two': rows[1]['sha256'] = rows[0]['sha256']
    else:
        field = dict(time='stored_at', observer='observed_monotonic', timeline='timeline_id',
                     ordinal='index', revision='timeline_revision', sequence='native_sequence')[fault]
        rows[1][field] = 'other-timeline' if fault == 'timeline' else rows[0][field]
    with pytest.raises(AssertionError):
        require_series(rows)


def test_static_native_timestamp_does_not_invalidate_distinct_deliveries():
    rows = series()
    for row in rows:
        metadata = source()
        metadata['capture_target']['sequence'] = row['native_sequence']
        require_source(metadata, TARGET, (640, 360))
    assert require_series(rows)['frames'] == 12


def test_pause_and_wall_limit():
    assert stop_reason(4, None, True, 0) == ''  # Recording is not started between steps.
    assert stop_reason(4, 0, False, 16) == ''
    assert 'Пауза' in stop_reason(4, 0, True, 16)
    assert '10 секунд' in stop_reason(10, 0, False, 40)
    assert '48 кадров' in stop_reason(4, 0, False, 49)


def test_safety_stop_is_not_a_fake_ui_click():
    stopped = []
    rec = NS(recording_state='recording')
    def stop():
        stopped.append('owner')
        rec.recording_state = 'stopped'
    rec.stop_recording = stop
    chapter = NS(error='', rec=rec)
    ScreenCaptureChapter._abort(chapter, 'pause')
    ScreenCaptureChapter._abort(chapter, 'deadline')
    assert stopped == ['owner'] and chapter.error == 'pause'


def test_start_outside_live_step_is_rejected_before_backend():
    failures = []
    chapter = NS(armed=False, started=None, _abort=failures.append)
    ScreenCaptureChapter._starting(chapter)
    assert failures == ['Start вне разрешённого шага']


def test_nonce_markers_are_deterministic():
    token = '0123456789abcdef0123456789abcdef'
    assert markers(token) == markers(token)
    assert markers(token) != markers('f' * 32)
    assert all(40 <= component <= 215 for color in markers(token) for component in color)
    with pytest.raises(ValueError):
        markers('12')


def test_story_uses_existing_format():
    story = document()
    validate(story)
    for preset in ('chapter', 'screenshots', 'website'):
        steps, visible = select(story, preset, 'screen_capture', 'connected')
        assert [s['id'] for s in steps] == [f'GT-{n}' for n in range(301, 305)]
        assert len(visible) == 4
        assert all(s['duration_s'] == s['website_s'] for s in steps)
        assert all(len(s['narration']) < 240 for s in steps)


def test_adapter_never_injects_frames_or_starts_a_backend():
    path = Path(importlib.util.find_spec('application_test_lab.guided_tour.screen_capture').origin)
    tree = ast.parse(path.read_text(encoding='utf-8'))
    forbidden = {'add_frame', 'set_frames_from_list', 'capture_frame', 'capture_single_frame',
                 'start_recording', 'start_free_threaded', 'retry_capture', 'select_retry_backend',
                 'mouseClick', 'setCurrentIndex', 'setValue', 'sleep', 'qWait'}
    calls = {node.func.attr for node in ast.walk(tree)
             if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)}
    assert not (calls & forbidden)
    assert {'_click_widget', '_type_widget', '_choose_widget', '_settle', '_wait'} <= calls
    helpers = {node.func.id for node in ast.walk(tree)
               if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
    assert 'reveal_target' in helpers


def test_live_guard_stops_owner_even_while_tour_clock_paused():
    stopped = []
    rec = NS(recording_state='recording')
    def stop():
        stopped.append(True)
        rec.recording_state = 'stopped'
    rec.stop_recording = stop
    chapter = NS(closing=False, closed=False, started=0., stopped_at=None,
                 t=NS(clock=NS(paused=True), pause_pending=False, cancel_requested=False), rows=[], child=None,
                 rec=rec, error='')
    chapter._abort = lambda message: ScreenCaptureChapter._abort(chapter, message)
    ScreenCaptureChapter._guard(chapter)
    assert stopped == [True] and 'Пауза' in chapter.error


@pytest.mark.parametrize('users,pending,error,expected', [
    (0, False, '', True), (1, False, '', False),
    (0, True, '', False), (0, False, 'window_suspend_failed', False),
])
def test_owner_state_requires_released_acquisition_with_live_claim(users, pending, error, expected):
    session = NS(snapshot=lambda: {'state': 'active', 'selected_reference': TARGET.reference})
    chapter = NS(check=lambda: None,
        diagnostics=lambda: {'backend': {'state': 'active', 'selected': True, 'capture_pending': False,
            'acquisition': dict(users=users, suspend_pending=pending, suspend_error=error)}},
        c=NS(window_capture_session=session), target=TARGET,
        rec=NS(recording_state='stopped', _capture_timer=NS(isActive=lambda: False)))
    assert ScreenCaptureChapter.owner_stopped(chapter) is expected


def test_closed_session_or_lost_claim_cannot_prove_successful_stop():
    diagnostics = {'backend': {'state': 'closed', 'selected': False,
                              'acquisition': dict(users=0, suspend_pending=False, suspend_error='')}}
    session = NS(snapshot=lambda: {'state': 'closed', 'selected_reference': None})
    assert not acquisition_stopped(diagnostics, session, TARGET)


def test_original_live_selection_restoration_waits_for_provider_ack(qtbot, session_factory):
    from PySide6.QtCore import QObject
    session, native = session_factory('win32', selected=True)
    original = session.snapshot()
    other = native.make_window(native_id=999)
    native.windows += (other,)
    changed = session.select(other.reference)
    qtbot.waitUntil(lambda: changed.done)
    assert changed.poll().ok
    owner, evidence = QObject(), {}
    restore_window_selection(session, original, owner, evidence)
    qtbot.waitUntil(lambda: evidence['status'] != 'pending')
    assert evidence == dict(status='restored', error_code='', selected=True)
    assert session.snapshot()['selected_reference'] == original['selected_reference']


def test_unavailable_original_selection_stays_unbound_with_failure_evidence(qtbot, session_factory):
    from PySide6.QtCore import QObject
    session, native = session_factory('win32', selected=True)
    original = session.snapshot()
    native.windows = ()
    owner, evidence = QObject(), {}
    owner.context = NS(session_tainted=False)
    restore_window_selection(session, original, owner, evidence)
    qtbot.waitUntil(lambda: evidence['status'] != 'pending')
    assert evidence == dict(status='unbound', error_code='window_target_unavailable', selected=False)
    assert session.snapshot()['selected_reference'] is None
    assert owner.context.session_tainted


def test_late_restore_failure_cannot_clear_a_newer_selection(qtbot, session_factory):
    from PySide6.QtCore import QObject
    session, native = session_factory('win32', selected=True)
    original = session.snapshot()
    other = native.make_window(native_id=999)
    native.windows += (other,)
    entered, release = threading.Event(), threading.Event()
    resolve = native.resolve

    def delayed_original(reference, **options):
        if reference == original['selected_reference']:
            entered.set()
            assert release.wait(2)
        return resolve(reference, **options)

    native.resolve = delayed_original
    owner, evidence = QObject(), {}
    owner.context = NS(session_tainted=False)
    restore_window_selection(session, original, owner, evidence)
    try:
        qtbot.waitUntil(entered.is_set)
        newer = session.select(other.reference)
        release.set()
        qtbot.waitUntil(lambda: newer.done and evidence['status'] != 'pending')
        assert newer.poll().ok
        assert evidence['error_code'] == 'window_selection_changed'
        assert owner.context.session_tainted
        assert session.snapshot()['selected_reference'] == other.reference
    finally:
        release.set()


def test_changed_epoch_restore_does_not_invalidate_current_claim(qtbot, session_factory):
    from PySide6.QtCore import QObject
    session, native = session_factory('win32', selected=True)
    original = {**session.snapshot(), 'epoch': 0}
    owner, evidence = QObject(), {}
    owner.context = NS(session_tainted=False)
    restore_window_selection(session, original, owner, evidence)
    assert evidence == dict(status='unbound', error_code='window_epoch_changed', selected=True)
    assert owner.context.session_tainted
    assert session.snapshot()['selected_reference'] == native.window.reference
