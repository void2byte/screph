"""Owned-window setup uses provider tickets; no live desktop qualification here."""
import os
import threading
from types import SimpleNamespace

import pytest

from application_test_lab.journeys.single_shot import _select_owned_window
from application_test_lab.journeys.base import PrerequisiteUnavailable
from window_capture_test_support import session_factory


def _execution():
    return SimpleNamespace(wait=lambda predicate, label: SimpleNamespace(predicate=predicate, label=label))


def _finish(flow, qtbot):
    while True:
        try:
            condition = next(flow)
        except StopIteration as result:
            return result.value
        qtbot.waitUntil(condition.predicate)


def test_own_process_window_is_selected_from_same_session_catalogue(qtbot, session_factory):
    session, native = session_factory('win32')
    native.window = native.make_window(process_id=os.getpid(), title='Owned fixture')
    native.windows = (native.window,)
    enumerations = []
    original = native.enumerate_windows

    def enumerate_windows(exclude_process_id=None, **options):
        enumerations.append(exclude_process_id)
        return original(exclude_process_id, **options)

    native.enumerate_windows = enumerate_windows
    fixture = dict(hwnd=native.window.reference.native_id, process_id=os.getpid(), title='Owned fixture')
    selected = _finish(_select_owned_window(_execution(), session, fixture), qtbot)
    assert selected is native.window
    assert enumerations == [None]
    assert session.snapshot()['selected_reference'] == selected.reference


def test_owned_selection_does_not_finish_before_native_ack(qtbot, session_factory):
    session, native = session_factory('win32')
    fixture = dict(hwnd=native.window.reference.native_id, process_id=native.window.process_id,
                   title=native.window.title)
    entered, release = threading.Event(), threading.Event()
    resolve = native.resolve

    def delayed_resolve(reference, **options):
        entered.set()
        assert release.wait(2)
        return resolve(reference, **options)

    native.resolve = delayed_resolve
    flow = _select_owned_window(_execution(), session, fixture)
    try:
        ready = next(flow)
        assert ready.predicate()
        catalogue = next(flow)
        qtbot.waitUntil(catalogue.predicate)
        selected = next(flow)
        qtbot.waitUntil(entered.is_set)
        assert not selected.predicate()
        assert session.snapshot()['selected_reference'] is None
        release.set()
        qtbot.waitUntil(selected.predicate)
        with pytest.raises(StopIteration) as completed:
            next(flow)
        assert completed.value.value is native.window
    finally:
        release.set()
        flow.close()


def test_mismatched_owned_receipt_does_not_adopt_any_claim(qtbot, session_factory):
    session, native = session_factory('win32')
    fixture = dict(hwnd=native.window.reference.native_id, process_id=native.window.process_id + 1,
                   title=native.window.title)
    with pytest.raises(AssertionError, match='учебное окно'):
        _finish(_select_owned_window(_execution(), session, fixture), qtbot)
    assert session.snapshot()['selected_reference'] is None


def test_rejected_provider_selection_has_no_success_receipt(qtbot, session_factory):
    session, native = session_factory('win32')
    fixture = dict(hwnd=native.window.reference.native_id, process_id=native.window.process_id,
                   title=native.window.title)
    flow = _select_owned_window(_execution(), session, fixture)
    ready = next(flow)
    qtbot.waitUntil(ready.predicate)
    catalogue = next(flow)
    qtbot.waitUntil(catalogue.predicate)
    native.windows = ()
    selected = next(flow)
    qtbot.waitUntil(selected.predicate)
    with pytest.raises(PrerequisiteUnavailable, match='window_target_unavailable'):
        next(flow)
    assert session.snapshot()['selected_reference'] is None
