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


def test_nested_controllers_retain_every_pending_owner_in_unwind_order(monkeypatch):
    first, second = Resource(failures=1), Resource(failures=1)
    outer = controller(monkeypatch, first, Resource())
    inner = controller(monkeypatch, second, Resource())
    primary = ValueError("project operation failed")
    with pytest.raises(ValueError) as failure:
        with outer, inner:
            raise primary
    assert failure.value is primary
    assert primary.cleanup_owner is inner
    assert primary.cleanup_error is primary.gui_cleanup_errors[0]
    assert [error.owner for error in primary.gui_cleanup_errors] == [inner, outer]
    assert len(primary.__notes__) == 1
    for error in primary.gui_cleanup_errors:
        error.owner.close()
    assert not first.live and not second.live
    assert first.calls == second.calls == 2


def test_session_and_recording_do_not_overwrite_input_cleanup_owner(monkeypatch):
    source, capture_source = Resource(failures=1), Resource(failures=1)
    monkeypatch.setattr(recorded_capture.RecordedScreenCapture, "_build_source", lambda self: capture_source)
    session = GuiAutomationSession(source)
    capture = recorded_capture.RecordedScreenCapture("synthetic")
    primary = ValueError("input failure")
    backend = primary.cleanup_owner = Resource()
    with pytest.raises(ValueError) as failure:
        with session, capture:
            raise primary
    assert failure.value is primary and primary.cleanup_owner is backend
    assert [error.owner for error in primary.gui_cleanup_errors] == [capture, session]
    for error in primary.gui_cleanup_errors:
        error.owner.close()
    assert not source.live and not capture_source.live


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


def test_one_failed_close_never_transfers_ownership_to_another_project(monkeypatch):
    first_source = Resource(failures=1)
    second_source = Resource()
    first = controller(monkeypatch, first_source, Resource())
    with controller(monkeypatch, second_source, Resource()) as second:
        with pytest.raises(GuiAutomationCleanupError) as failure:
            first.close()
        assert failure.value.owner is first
        failure.value.owner.close()
        assert first_source.calls == 2 and not first_source.live
        assert second_source.calls == 0 and not second.session.is_closed
    assert second_source.calls == 1


def test_template_failure_keeps_primary_error_and_retryable_project_owner(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from automation_runtime import load_project
    from automation_runtime.manager_gui.gui_automation import projects

    path = tmp_path / "failed.json"
    path.write_text("{}", encoding="utf-8")
    source = Resource(failures=1)
    asset = SimpleNamespace(relative_path="marker.png", resolved_path=tmp_path / "marker.png")
    report = SimpleNamespace(selected_asset=lambda _: asset, diagnostics=dict)
    monkeypatch.setattr(projects, "load_and_validate_gui_project",
                        lambda *a, **kw: (SimpleNamespace(path=path), report))
    monkeypatch.setattr(projects, "_materialize_project_elements",
                        lambda *a, **kw: [SimpleNamespace(id="button")])
    monkeypatch.setattr(core, "create_screen_capture", lambda config: source)
    monkeypatch.setattr(core, "create_gui_actuator", lambda config: Resource())
    monkeypatch.setattr(core, "TextRecognizer", lambda *a: None)
    monkeypatch.setattr(core.GuiBotController, "add_template", lambda *a: False)
    with pytest.raises(projects.GuiProjectValidationError, match="button") as failure:
        load_project(path)
    assert isinstance(failure.value.cleanup_error, GuiAutomationCleanupError)
    failure.value.cleanup_owner.close()
    assert not source.live and source.calls == 2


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
