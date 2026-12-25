from tests.input_safety_test_support import isolated_input_safety
"""The production close chain keeps pending fake resources and rejects reuse."""
import threading

import pytest

from automation_runtime.manager_gui.gui_automation import core, recorded_capture
from screph_input.actuation import LiveGuiActuator, GuiActuationError
from screph_input.session import (
    GuiAutomationCleanupError, GuiAutomationSession, GuiAutomationSessionError,
)
from screph_input.input_devices.actions import InputActions
from screph_input.input_devices.errors import InputEmulationError


class Resource:
    def __init__(self, failures=0):
        self.calls = 0
        self.failures = failures
        self.live = True
    def close(self):
        self.calls += 1
        if self.calls <= self.failures:
            raise RuntimeError('synthetic resource cleanup pending')
        self.live = False
    def cleanup(self):
        self.close()


def controller(monkeypatch, source, actuator):
    monkeypatch.setattr(core, 'TemplateRecognizer', lambda *args, **kwargs: Resource())
    monkeypatch.setattr(core, 'TextRecognizer', lambda *args: None)
    return core.GuiBotController(screen_capture=source, actuator=actuator)


def test_controller_retries_only_pending_live_input_and_source(monkeypatch):
    backend = Resource(failures=1)
    api = InputActions(emulator=backend)
    live = LiveGuiActuator({})
    live._api = api
    source = Resource(failures=1)
    owner = controller(monkeypatch, source, live)
    recognizer = owner._template_recognizer
    with pytest.raises(GuiAutomationCleanupError) as failure:
        owner.close()
    assert len(failure.value.errors) == 2
    assert failure.value.owner is owner and backend.live and source.live
    assert owner._session.is_closed and owner._closed
    with pytest.raises(RuntimeError, match='already closed'):
        owner.capture_frame()
    with pytest.raises(GuiActuationError):
        live.press_key('a', 0)
    owner.close()
    owner.close()
    assert backend.calls == source.calls == 2
    assert recognizer.calls == 1 and not backend.live and not source.live


def test_recorded_source_retry_reaches_same_child_and_preserves_admission(monkeypatch):
    source = Resource(failures=1)
    monkeypatch.setattr(recorded_capture.RecordedScreenCapture, '_build_source', lambda self: source)
    capture = recorded_capture.RecordedScreenCapture('synthetic')
    session = GuiAutomationSession(capture)
    with pytest.raises(GuiAutomationCleanupError):
        session.close()
    assert capture._source is source and capture.capture_screen_numpy() is None
    session.close()
    session.close()
    assert source.calls == 2 and not source.live


@pytest.mark.parametrize('phase', ['constructor', 'context'])
def test_primary_error_preserves_cleanup_owner_and_original_exception(monkeypatch, phase):
    source = Resource(failures=1)
    primary = ValueError('synthetic operation failed')
    if phase == 'constructor':
        def fail(*args, **kwargs):
            raise primary
        monkeypatch.setattr(core, 'TemplateRecognizer', fail)
        operation = lambda: core.GuiBotController(screen_capture=source, actuator=Resource())
    else:
        owner = controller(monkeypatch, source, Resource())
        def operation():
            with owner:
                raise primary
    with pytest.raises(ValueError) as failure:
        operation()
    assert failure.value is primary
    assert isinstance(primary.cleanup_error, GuiAutomationCleanupError)
    assert primary.__notes__ and source.live
    primary.cleanup_owner.close()
    assert not source.live and source.calls == 2


def test_pending_monitor_does_not_certify_session_cleanup():
    release = threading.Event()
    worker = threading.Thread(target=release.wait)
    source = Resource()
    owner = GuiAutomationSession(source, cancellation_poll_interval=.001)
    owner._monitor_thread = worker
    worker.start()
    try:
        with pytest.raises(GuiAutomationCleanupError):
            owner.close()
        assert owner._monitor_thread is worker and source.calls == 1
    finally:
        release.set()
        worker.join(1)
    owner.close()
    assert source.calls == 1


def test_session_own_cancel_callback_returns_pending_until_monitor_exits():
    errors = []
    callback_returned = threading.Event()
    owner = None
    def on_cancel():
        try:
            owner.close()
        except GuiAutomationCleanupError as exc:
            errors.append(exc)
        callback_returned.set()
    owner = GuiAutomationSession(Resource(), cancellation_probe=lambda: True, on_cancel=on_cancel)
    owner.start_cancellation_monitor()
    assert callback_returned.wait(1)
    owner._monitor_thread.join(1)
    assert len(errors) == 1
    owner.close()


def test_default_replacement_waits_for_old_owner_cleanup(monkeypatch):
    old, new = Resource(failures=1), Resource()
    monkeypatch.setattr(core, '_default_controller', old)
    monkeypatch.setattr(core, '_default_project_path', 'old')
    with pytest.raises(RuntimeError, match='cleanup pending'):
        core.set_default_controller(new)
    assert core._default_controller is old and core._default_project_path == 'old'
    core.set_default_controller(new)
    assert core._default_controller is new and old.calls == 2
    core.close_default_controller()
    assert new.calls == 1


def test_default_close_preserves_original_owner_when_cleanup_fails(monkeypatch):
    old = Resource(failures=1)
    monkeypatch.setattr(core, '_default_controller', old)
    with pytest.raises(RuntimeError):
        core.close_default_controller()
    assert core._default_controller is old
    core.close_default_controller()
    assert core._default_controller is None and old.calls == 2


def test_reentrant_input_close_reports_pending_and_action_finally_cleans():
    backend = Resource()
    from contextlib import contextmanager
    @contextmanager
    def action(cancel):
        yield backend, {}
    backend.action = action
    backend.cleanup = backend.close
    owner = InputActions(emulator=backend)
    with pytest.raises(InputEmulationError, match='action is active'):
        with owner._action('click'):
            owner._prepared = True
            owner.close()
    assert not backend.live and backend.calls == 1
    owner.close()
    assert backend.calls == 1
