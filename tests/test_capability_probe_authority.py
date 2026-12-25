"""Attempt-scoped publication without providers, devices or network I/O."""

import threading

import pytest

from capability_registry.contracts import (
    CapabilityDefinition, CapabilityEvidence, CapabilitySnapshot, CapabilityState,
    ProbeClass, utc_now_iso,
)
from capability_registry.registry import CapabilityRegistry
import capability_registry.registry as registry_module


class Provider:
    supported_probe_classes = frozenset({ProbeClass.PASSIVE})

    def __init__(self, provider_id="synthetic", operation=None):
        self.provider_id = provider_id
        self.capability_id = f"{provider_id}.ready"
        self.calls = 0
        self.operation = operation
        self.originals = []

    def definitions(self):
        return (CapabilityDefinition(self.capability_id, "Synthetic", "synthetic", self.provider_id),)

    def probe(self, request):
        self.calls += 1
        call = self.calls
        state = self.operation(call, request) if self.operation else CapabilityState.READY
        snapshot = CapabilitySnapshot(
            self.capability_id, self.provider_id, state, utc_now_iso(),
            evidence=(CapabilityEvidence("synthetic", {"call": call}),),
        )
        self.originals.append(snapshot)
        return (snapshot,)


def spawn(operation):
    results, errors = [], []

    def run():
        try:
            results.append(operation())
        except BaseException as error:
            errors.append(error)

    thread = threading.Thread(target=run)
    thread.start()
    return thread, results, errors


def finish(thread):
    thread.join(3)
    assert not thread.is_alive()


def assert_unknown(snapshot, warning):
    assert snapshot.state is CapabilityState.UNKNOWN
    assert snapshot.incomplete and snapshot.warnings == (warning,)
    assert snapshot.effective_state() is CapabilityState.UNKNOWN
    assert snapshot.evidence == ()


@pytest.mark.parametrize("old_fails", [False, True])
def test_old_completion_cannot_overwrite_newer_observation_or_return_ready(old_fails):
    entered, unblock = threading.Event(), threading.Event()

    def operation(call, request):
        if call == 1:
            entered.set()
            assert unblock.wait(3)
            if old_fails:
                raise RuntimeError("old probe failed")
            return CapabilityState.READY
        return CapabilityState.UNAVAILABLE

    provider = Provider(operation=operation)
    registry = CapabilityRegistry()
    registry.register(provider)
    old_thread, old_result, errors = spawn(lambda: registry.probe_provider(provider.provider_id))
    assert entered.wait(3)
    newer, = registry.probe_provider(provider.provider_id)
    unblock.set()
    finish(old_thread)
    assert not errors
    assert_unknown(old_result[0][0], "probe_superseded")
    assert registry.get_snapshot(provider.capability_id) is newer
    assert newer.state is CapabilityState.UNAVAILABLE
    if not old_fails:
        original = next(item for item in provider.originals if item.state is CapabilityState.READY)
        assert original.state is CapabilityState.READY and not original.incomplete
        assert original.evidence[0].facts == {"call": 1}


def test_cancelled_before_dispatch_performs_no_provider_io_and_returns_unknown():
    provider = Provider()
    registry = CapabilityRegistry()
    registry.register(provider)
    result, = registry.probe_provider(provider.provider_id, is_cancelled=lambda: True)
    assert provider.calls == 0
    assert_unknown(result, "probe_cancelled")
    assert registry.get_snapshot(provider.capability_id) is result


def test_cancel_after_provider_before_publication_does_not_mutate_owner_evidence():
    provider = Provider()
    registry = CapabilityRegistry()
    registry.register(provider)
    callbacks = 0

    def cancelled():
        nonlocal callbacks
        callbacks += 1
        return callbacks == 2

    result, = registry.probe_provider(provider.provider_id, is_cancelled=cancelled)
    assert provider.calls == 1 and callbacks == 2
    assert_unknown(result, "probe_cancelled")
    original, = provider.originals
    assert original.state is CapabilityState.READY and not original.incomplete
    assert original.evidence[0].facts == {"call": 1}
    assert registry.get_snapshot(provider.capability_id) is result


def test_cancelled_old_attempt_does_not_replace_newer_cache_from_callback():
    provider = Provider()
    registry = CapabilityRegistry()
    registry.register(provider)
    callbacks = 0
    newer = []

    def cancelled():
        nonlocal callbacks
        callbacks += 1
        if callbacks == 2:
            newer.extend(registry.probe_provider(provider.provider_id))
            return True
        return False

    old, = registry.probe_provider(provider.provider_id, is_cancelled=cancelled)
    assert_unknown(old, "probe_superseded")
    assert provider.calls == 2
    assert registry.get_snapshot(provider.capability_id) is newer[0]
    assert newer[0].state is CapabilityState.READY


def test_callbacks_and_provider_execute_without_holding_registry_lock():
    registry = CapabilityRegistry()
    observations = []

    def read_from_other_thread():
        thread, results, errors = spawn(registry.snapshots)
        finish(thread)
        assert not errors
        observations.append(results[0])

    def operation(call, request):
        read_from_other_thread()
        return CapabilityState.READY

    provider = Provider(operation=operation)
    registry.register(provider)

    def cancelled():
        read_from_other_thread()
        return False

    result, = registry.probe_provider(provider.provider_id, is_cancelled=cancelled)
    assert result.state is CapabilityState.READY
    assert len(observations) == 3


def test_batch_rechecks_early_provider_when_later_provider_delays_return():
    entered, unblock = threading.Event(), threading.Event()
    fast = Provider("a.fast", lambda call, request: CapabilityState.READY if call == 1 else CapabilityState.UNAVAILABLE)

    def block(call, request):
        entered.set()
        assert unblock.wait(3)
        return CapabilityState.READY

    slow = Provider("b.slow", block)
    registry = CapabilityRegistry()
    registry.register(fast)
    registry.register(slow)
    thread, results, errors = spawn(lambda: registry.refresh_passive(max_workers=1))
    assert entered.wait(3)
    newer, = registry.probe_provider(fast.provider_id)
    unblock.set()
    finish(thread)
    assert not errors
    returned = {item.capability_id: item for item in results[0]}
    assert_unknown(returned[fast.capability_id], "probe_superseded")
    assert returned[slow.capability_id].state is CapabilityState.READY
    assert registry.get_snapshot(fast.capability_id) is newer
    assert newer.state is CapabilityState.UNAVAILABLE


def test_batch_final_cancellation_revokes_completed_results_without_touching_newer_probe():
    entered, unblock, cancelled = threading.Event(), threading.Event(), threading.Event()
    fast = Provider("a.fast")

    def block(call, request):
        entered.set()
        assert unblock.wait(3)
        return CapabilityState.READY

    slow = Provider("b.slow", block)
    registry = CapabilityRegistry()
    registry.register(fast)
    registry.register(slow)
    thread, results, errors = spawn(lambda: registry.refresh_passive(max_workers=1, is_cancelled=cancelled.is_set))
    assert entered.wait(3)
    newer, = registry.probe_provider(fast.provider_id)
    cancelled.set()
    unblock.set()
    finish(thread)
    assert not errors
    returned = {item.capability_id: item for item in results[0]}
    assert_unknown(returned[fast.capability_id], "probe_superseded")
    assert_unknown(returned[slow.capability_id], "probe_cancelled")
    assert registry.get_snapshot(fast.capability_id) is newer
    assert registry.get_snapshot(slow.capability_id).state is CapabilityState.UNKNOWN


def test_queued_batch_provider_checks_cancellation_before_its_io(monkeypatch):
    entered, unblock, cancelled, queued = (threading.Event() for _ in range(4))
    executor_type = registry_module.ThreadPoolExecutor

    class Executor(executor_type):
        def submit(self, operation, *arguments, **options):
            future = super().submit(operation, *arguments, **options)
            if arguments[0] == "b.second":
                queued.set()
            return future

    monkeypatch.setattr(registry_module, "ThreadPoolExecutor", Executor)

    def block(call, request):
        entered.set()
        assert unblock.wait(3)
        return CapabilityState.READY

    first, second = Provider("a.first", block), Provider("b.second")
    registry = CapabilityRegistry()
    registry.register(first)
    registry.register(second)
    thread, results, errors = spawn(lambda: registry.refresh_passive(max_workers=1, is_cancelled=cancelled.is_set))
    assert entered.wait(3)
    assert queued.wait(3)
    cancelled.set()
    unblock.set()
    finish(thread)
    assert not errors and second.calls == 0
    assert all(item.state is CapabilityState.UNKNOWN for item in results[0])


def test_independent_provider_attempts_do_not_supersede_each_other():
    registry = CapabilityRegistry()
    first, second = Provider("first"), Provider("second")
    registry.register(first)
    registry.register(second)
    a, = registry.probe_provider(first.provider_id)
    b, = registry.probe_provider(second.provider_id)
    assert registry.get_snapshot(first.capability_id) is a
    assert registry.get_snapshot(second.capability_id) is b
    assert a.state is b.state is CapabilityState.READY


def test_unsupported_probe_is_unknown_and_does_not_dispatch_provider():
    registry = CapabilityRegistry()
    provider = Provider()
    registry.register(provider)
    result, = registry.probe_provider(provider.provider_id, probe_class=ProbeClass.NETWORK)
    assert_unknown(result, "probe_class_not_supported:network")
    assert provider.calls == 0
