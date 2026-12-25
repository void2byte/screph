"""Synthetic ownership, ACK and reentrant-publication regressions; no runtime effects."""
from contextlib import contextmanager
import threading
from types import SimpleNamespace

import pytest

from runtime.control import AckStatus, RuntimeControlError
from runtime.control.client import InProcessRuntimeControlClient
from runtime.inspection import InProcessRuntimeInspectionHub
from runtime.workbench import (
    OwnedRuntimeTargetHandle, RuntimeCatalogContext, RuntimeTargetCatalog,
    RunInspectionController, RunInspectionError, WorkbenchLifecycle,
)
from runtime.workbench.attachment import RuntimeTargetAttachment
from test_runtime_workbench_foundation import _Backend, _Provider, _channel


CONFIG = {"subject_id": "ready"}


class Subscription:
    def __init__(self, failures=0):
        self.failures = failures
        self.calls = 0

    def close(self):
        self.calls += 1
        if self.calls <= self.failures:
            raise RuntimeError("unsubscribe unproved")


class Backend(_Backend):
    def __init__(self):
        super().__init__()
        self.subscription = Subscription()
        self.detach_calls = 0
        self.detach_failures = 0
        self.observer = None

    def subscribe(self, session, observer):
        self.observer = observer
        return self.subscription

    def detach(self, session):
        self.detach_calls += 1
        if self.detach_calls <= self.detach_failures:
            raise RuntimeError("detach unproved")
        super().detach(session)


class Provider(_Provider):
    def __init__(self, backend_factory=Backend):
        super().__init__()
        self.backend_factory = backend_factory
        self.handles = []

    def open_target(self, request, context):
        self.last_backend = self.backend_factory()
        client = InProcessRuntimeControlClient(self.last_backend, close_backend=True)
        handle = OwnedRuntimeTargetHandle(descriptor=self.descriptors(context)[0],
            control_client=client, close_callback=client.close)
        self.handles.append(handle)
        return handle


def controller_for(provider=None):
    provider = provider or Provider()
    controller = RunInspectionController(RuntimeTargetCatalog((provider,)),
        RuntimeCatalogContext(program_mode="general", target_configurations={"tests.target": CONFIG}))
    return controller, provider


@contextmanager
def worker(call):
    """Every test joins its exact worker even when its assertions fail."""
    results, errors = [], []
    entered, release = threading.Event(), threading.Event()
    def run():
        try:
            results.append(call(entered, release))
        except BaseException as error:
            errors.append(error)
    thread = threading.Thread(target=run)
    thread.start()
    try:
        yield entered, release, results, errors
    finally:
        release.set()
        thread.join(3)
        assert not thread.is_alive(), "owned synthetic worker did not drain"


@pytest.mark.parametrize("invalid", ["descriptor", "protocol"])
def test_catalog_adopts_raw_handle_before_fallible_validation(invalid):
    class Raw:
        calls = 0
        @property
        def descriptor(self):
            raise RuntimeError("descriptor unreadable")
        control_client = None
        inspection_port = None
        def close(self):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("raw cleanup unproved")
    raw = Raw() if invalid == "descriptor" else Subscription(failures=1)
    class InvalidProvider(Provider):
        def open_target(self, request, context):
            return raw
    controller, _ = controller_for(InvalidProvider())
    with pytest.raises(Exception) as caught:
        controller.open_selected(configuration=CONFIG)
    original = controller._attachment
    assert original.handle is raw and caught.value.cleanup_owner is original
    with pytest.raises(RunInspectionError):
        controller.open_selected(configuration=CONFIG)
    controller.close_active()
    assert raw.calls == 2 and controller._attachment is None
    controller.close()


@pytest.mark.parametrize("failure", ["detach", "unsubscribe"])
def test_client_attach_rollback_retains_exact_unfinished_stages(failure):
    backend = Backend()
    backend.detach_failures = int(failure == "detach")
    backend.subscription.failures = int(failure == "unsubscribe")
    backend.get_state = lambda _session: (_ for _ in ()).throw(RuntimeError("followup read failed"))
    client = InProcessRuntimeControlClient(backend, close_backend=True)
    with pytest.raises(RuntimeError, match="followup") as caught:
        client.attach()
    session = client.current_session
    assert session is not None and caught.value.cleanup_owner is client
    with pytest.raises(RuntimeControlError):
        client.attach()
    client.detach(session)
    assert client.current_session is None
    assert backend.detach_calls == (2 if failure == "detach" else 1)
    assert backend.subscription.calls == (2 if failure == "unsubscribe" else 1)
    client.close()
    assert backend.closed


def test_client_detach_does_not_repeat_proven_backend_detach():
    backend = Backend()
    backend.subscription.failures = 1
    client = InProcessRuntimeControlClient(backend)
    session, _ = client.attach()
    with pytest.raises(RuntimeControlError, match="unsubscribe"):
        client.detach(session)
    assert client.current_session is not None
    with pytest.raises(RuntimeControlError):
        client.get_state(session)
    client.detach(session)
    assert backend.detach_calls == 1 and backend.subscription.calls == 2
    client.close()


@pytest.mark.parametrize("stage", ["attach", "submit"])
def test_client_inflight_close_retains_original_session_and_never_resurrects(stage):
    from runtime.control import ControlCommandEnvelope
    backend = Backend()
    client = InProcessRuntimeControlClient(backend, close_backend=True)
    session = None
    if stage == "submit":
        session, _ = client.attach()
    original = getattr(backend, stage)
    def call(entered, release):
        def delayed(*args):
            entered.set()
            assert release.wait(3)
            return original(*args)
        setattr(backend, stage, delayed)
        if stage == "attach":
            return client.attach()
        command = ControlCommandEnvelope(command_id="one-command", correlation_id="one-intent",
            session=session, capability_id="tests.runtime.start", capability_version="1.0",
            expected_state_revision=session.state_revision)
        return client.submit(session, command)
    with worker(call) as (entered, release, results, errors):
        assert entered.wait(2)
        with pytest.raises(RuntimeControlError, match="I/O"):
            client.close()
        assert not backend.closed
        release.set()
    if stage == "attach":
        assert len(errors) == 1 and client.current_session is None
    else:
        assert not errors and results[0].status is AckStatus.APPLIED
        assert client.current_session is not None
    with pytest.raises(RuntimeControlError):
        client.attach()
    client.close()
    assert backend.closed and client.current_session is None and backend.detach_calls == 1


def test_partial_open_retains_handle_and_subscriptions_until_original_cleanup():
    class Broken(Backend):
        def subscribe(self, session, observer):
            raise RuntimeError("subscribe failed")
    controller, provider = controller_for(Provider(Broken))
    # Internal client rollback succeeds; the handle's native-owner cleanup does not.
    original_open = provider.open_target
    def open_target(*args):
        handle = original_open(*args)
        original_close = handle._close_callback
        attempts = []
        def close():
            attempts.append(True)
            if len(attempts) == 1:
                raise RuntimeError("handle cleanup unproved")
            original_close()
        handle._close_callback = close
        return handle
    provider.open_target = open_target
    with pytest.raises(RuntimeError, match="subscribe failed"):
        controller.open_selected(configuration=CONFIG)
    assert controller._attachment.handle is provider.handles[0]
    controller.close_active()
    assert provider.last_backend.closed
    controller.close()


def test_applied_ack_survives_followup_observation_failure_without_replay():
    class ReadFailure(Backend):
        submits = 0
        def get_state(self, session):
            if self.state == "running":
                raise RuntimeError("observation failed")
            return super().get_state(session)
        def submit(self, session, command):
            self.submits += 1
            return super().submit(session, command)
    controller, provider = controller_for(Provider(ReadFailure))
    controller.open_selected(configuration=CONFIG)
    ack = controller.submit_action("start")
    assert ack.status is AckStatus.APPLIED and controller.state.last_ack is ack
    assert controller.state.lifecycle is WorkbenchLifecycle.ERROR
    assert "observation failed" in controller.state.error and provider.last_backend.submits == 1
    controller.close()


def test_close_during_submit_retains_ack_without_resurrecting_attachment():
    controller, provider = controller_for()
    controller.open_selected(configuration=CONFIG)
    attachment = controller._attachment
    submit = provider.last_backend.submit
    def submit_while_closing(session, command):
        with pytest.raises(RunInspectionError, match="I/O"):
            controller.close()
        assert not provider.last_backend.closed
        return submit(session, command)
    provider.last_backend.submit = submit_while_closing
    ack = controller.submit_action("start")
    assert ack.status is AckStatus.APPLIED
    assert attachment.last_ack is ack and controller.state.last_ack is ack
    assert controller.state.lifecycle is WorkbenchLifecycle.ERROR
    with pytest.raises(RunInspectionError):
        controller.open_selected(configuration=CONFIG)
    controller.close()
    assert controller.state.lifecycle is WorkbenchLifecycle.CLOSED
    assert controller.state.last_ack is ack and provider.last_backend.closed


@pytest.mark.parametrize("layer", ["provider", "client"])
def test_close_during_open_cannot_publish_late_attachment(layer):
    controller, provider = controller_for()
    original_open = provider.open_target
    def call(entered, release):
        if layer == "provider":
            def delayed(*args):
                entered.set()
                assert release.wait(3)
                return original_open(*args)
            provider.open_target = delayed
        else:
            original_attach = Backend.attach
            class Delayed(Backend):
                def attach(self):
                    entered.set()
                    assert release.wait(3)
                    return original_attach(self)
            provider.backend_factory = Delayed
        return controller.open_selected(configuration=CONFIG)
    with worker(call) as (entered, release, _results, errors):
        assert entered.wait(2)
        with pytest.raises(RunInspectionError, match="I/O"):
            controller.close()
        assert controller.state.lifecycle is not WorkbenchLifecycle.CLOSED
        release.set()
    assert len(errors) == 1
    assert provider.last_backend.closed and controller._attachment is None
    assert controller.state.lifecycle is WorkbenchLifecycle.ERROR
    with pytest.raises(RunInspectionError):
        controller.open_selected(configuration=CONFIG)
    controller.close_active()  # Explicit recovery may clear failed full-close intent.
    assert controller.state.lifecycle is WorkbenchLifecycle.CATALOG_READY
    controller.close()


def test_late_open_error_does_not_replace_reentrant_new_attachment(monkeypatch):
    controller, provider = controller_for()
    original = RuntimeTargetAttachment.finish_cleanup
    ran = []
    def cleanup_and_reopen(attachment):
        original(attachment)
        if not ran:
            ran.append(True)
            controller.close_active()
            controller.open_selected(configuration=CONFIG)
    monkeypatch.setattr(RuntimeTargetAttachment, "finish_cleanup", cleanup_and_reopen)
    with pytest.raises(Exception):
        controller.open_selected(configuration={})
    assert controller.state.lifecycle is WorkbenchLifecycle.ATTACHED
    assert controller.state.context.configuration_for("tests.target")["subject_id"] == "ready"
    assert controller._attachment.handle is provider.handles[0]
    controller.close()


def test_empty_detach_cannot_overwrite_concurrent_completed_full_close():
    controller, _ = controller_for()
    original_lock = controller._lock
    def call(entered, release):
        class ScheduledLock:
            def __enter__(self):
                original_lock.acquire()
            def __exit__(self, *args):
                original_lock.release()
                if threading.get_ident() == caller and not entered.is_set():
                    entered.set()
                    assert release.wait(3)
        caller = threading.get_ident()
        controller._lock = ScheduledLock()
        return controller.close_active()
    with worker(call) as (entered, release, _results, errors):
        assert entered.wait(2)
        controller.close()
        release.set()
    assert len(errors) == 1 and isinstance(errors[0], RunInspectionError)
    assert controller.state.lifecycle is WorkbenchLifecycle.CLOSED


def test_late_catalog_and_observer_fanout_cannot_restore_old_state():
    controller, provider = controller_for()
    observed = []
    controller.subscribe(lambda state: controller.close() if state.lifecycle is WorkbenchLifecycle.CATALOG_READY else None)
    controller.subscribe(lambda state: observed.append(state.lifecycle))
    controller.refresh_catalog()
    assert observed == [WorkbenchLifecycle.CLOSED]
    assert controller.state.lifecycle is WorkbenchLifecycle.CLOSED

    controller, provider = controller_for()
    original = provider.descriptors
    def descriptors(context):
        controller.close()
        return original(context)
    provider.descriptors = descriptors
    controller.refresh_catalog()
    assert controller.state.lifecycle is WorkbenchLifecycle.CLOSED


@pytest.mark.parametrize("method", ["action_availability", "refresh_state", "resolve_inspection_payload"])
def test_all_owner_reads_pin_attachment_without_holding_controller_lock(method):
    controller, provider = controller_for()
    controller.open_selected(configuration=CONFIG)
    handle = controller._attachment.handle
    client = handle.control_client
    original_read = client.describe_target if method == "action_availability" else client.get_state
    def call(entered, release):
        def delayed(*args):
            entered.set()
            assert release.wait(3)
            return original_read(*args)
        if method == "resolve_inspection_payload":
            def payload(_handle):
                entered.set()
                assert release.wait(3)
                return b"owned bytes"
            handle._inspection_port = SimpleNamespace(resolve_payload=payload)
            return controller.resolve_inspection_payload(SimpleNamespace(session_id=controller.state.session.session_id))
        setattr(client, "describe_target" if method == "action_availability" else "get_state", delayed)
        return getattr(controller, method)()
    with worker(call) as (entered, release, results, errors):
        assert entered.wait(2)
        with pytest.raises(RunInspectionError, match="I/O"):
            controller.close_active()
        assert controller._attachment.handle is handle and not provider.last_backend.closed
        release.set()
    assert (results == [{}] if method == "action_availability" else len(errors) == 1)
    controller.close_active()
    controller.close()


def test_old_callbacks_with_reused_session_identity_cannot_change_new_owner():
    controller, provider = controller_for()
    controller.open_selected(configuration=CONFIG)
    old = controller._attachment
    old_backend_callback = provider.last_backend.observer
    controller.close_active()
    controller.open_selected(configuration=CONFIG)
    current = controller.state
    from runtime.control import RuntimeControlEvent
    event = RuntimeControlEvent(session_id=current.session.session_id,
        target_instance_id=current.session.target_instance_id, sequence=1,
        event_type="changed", payload={})
    controller._on_control_event(old, event)
    old_backend_callback(event)
    controller._on_inspection_snapshot(old, SimpleNamespace(session_id=current.session.session_id))
    controller._set_error(RuntimeError("late error"), old, allow_closing=True)
    assert controller.state is current
    controller.close()


@pytest.mark.parametrize("kind", ["control", "inspection", "control_backend"])
def test_subscription_failed_unsubscribe_does_not_latch_false_proof(monkeypatch, kind):
    if kind == "control":
        client = InProcessRuntimeControlClient(Backend())
        session, _ = client.attach()
        subscription = client.subscribe(session, lambda _event: None)
        owner, name = client, "_unsubscribe"
    elif kind == "control_backend":
        from automation_runtime.manager_gui.automation_manager.control_backend import _ControlSubscription
        owner = SimpleNamespace(_unsubscribe=lambda _key: None)
        subscription = _ControlSubscription(owner, "registration-1")
        name = "_unsubscribe"
    else:
        owner = InProcessRuntimeInspectionHub()
        owner.register_session("session-1", (_channel(),))
        subscription = owner.subscribe("session-1", lambda _snapshot: None)
        name = "_unsubscribe"
    original = getattr(owner, name)
    calls = []
    def unsubscribe(*args):
        calls.append(True)
        if len(calls) == 1:
            raise RuntimeError("unsubscribe failed before removal")
        original(*args)
    monkeypatch.setattr(owner, name, unsubscribe)
    with pytest.raises(RuntimeError):
        subscription.close()
    subscription.close()
    subscription.close()
    assert len(calls) == 2
    if kind == "control":
        client.close()
