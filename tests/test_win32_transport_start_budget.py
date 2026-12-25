"""Startup deadline/diagnostics only: fake native resources, no Capture/input."""
import json
from functools import partial

import pytest

from screph_process.windows_process_tree_contracts import WindowsProcessTreeError
from screph_process import pipe_transport as transport
from screph_process import pipe_transport_windows_atomic as atomic
from screph_capture import window_process_provider as provider
from screph_capture.window_worker_protocol import WIN32_PROTOCOL
from test_windows_process_tree import _owner, COMMAND, CWD


def _adapter(monkeypatch, deadline):
    tree, native, job = _owner()
    monkeypatch.setattr(atomic, 'WindowsProcessTreeOwner', lambda: tree)
    adapter = atomic.WindowsAtomicPipeProcessOwner(lambda *args: None, start_deadline=deadline)
    return adapter, tree, native, job


def test_outer_remaining_replaces_default_five_second_inner_limit(monkeypatch):
    now = [100.]
    monkeypatch.setattr(atomic.time, 'monotonic', lambda: now[0])
    for deadline, succeeds in ((None, False), (129.375, True)):
        now[0] = 100.
        adapter, tree, native, _job = _adapter(monkeypatch, deadline)
        create = native.create
        def delayed(*args):
            create(*args)
            now[0] += 6.
        native.create = delayed
        if succeeds:
            adapter.start(COMMAND, CWD)
            assert adapter.contained is True
            assert tree.launch_diagnostic['phase'] == 'active'
            assert adapter.launch_diagnostic['start_timeout_s'] == 29.375
            assert tree.launch_diagnostic['birth'] == dict(pid=13, creation_time_ticks=101)
        else:
            with pytest.raises(WindowsProcessTreeError, match='windows_tree_timeout'):
                adapter.start(COMMAND, CWD)
            assert adapter.contained is False
            assert tree.launch_diagnostic['phase'] == 'process_create'
            assert tree.launch_diagnostic['elapsed_s'] == 6.
        assert tree.finish(timeout=2.)


@pytest.mark.parametrize('deadline,expected', [(100., None), (99., None), (107., 7.), (200., 100.), (300., 150.)])
def test_remaining_is_consumed_at_start_and_bounded(monkeypatch, deadline, expected):
    monkeypatch.setattr(atomic.time, 'monotonic', lambda: 100.)
    adapter, tree, native, _job = _adapter(monkeypatch, deadline)
    if expected is None:
        with pytest.raises(WindowsProcessTreeError, match='windows_tree_timeout'):
            adapter.start(COMMAND, CWD)
        assert native.calls == []
    else:
        adapter.start(COMMAND, CWD)
        assert adapter.launch_diagnostic['start_timeout_s'] == expected
        assert tree.launch_diagnostic['timeout_s'] == expected
    assert tree.finish(timeout=2.)


@pytest.mark.parametrize('value', [True, float('inf'), float('nan'), '30'])
def test_deadline_type_is_finite(value):
    with pytest.raises(ValueError):
        atomic.WindowsAtomicPipeProcessOwner(lambda *args: None, start_deadline=value)


def test_transport_retains_native_code_winerror_phase_and_cleanup(monkeypatch):
    now = [100.]
    monkeypatch.setattr(atomic.time, 'monotonic', lambda: now[0])
    adapter, tree, native, _job = _adapter(monkeypatch, 129.)
    native.fail_create = WindowsProcessTreeError('windows_tree_process_create_failed', winerror=1455)
    channel = transport.BoundedProcessTransport(COMMAND, cwd=CWD, max_command_bytes=128,
        max_stdout_bytes=1024, process_owner_factory=lambda error: adapter)
    channel._run()
    state = channel.snapshot()
    assert state['error_details'] == [dict(type='WindowsProcessTreeError',
        code='windows_tree_process_create_failed', winerror=1455)]
    assert state['launch_diagnostic']['tree']['phase'] == 'process_create'
    assert state['launch_diagnostic']['tree']['birth'] is None
    assert state['cleanup']['complete'] is True and state['thread_alive'] is False
    # Snapshot callers cannot mutate retained exception codes.
    state['error_details'][0]['code'] = 'changed'
    assert channel.snapshot()['error_details'][0]['code'] == 'windows_tree_process_create_failed'


def test_exception_chain_preserves_only_safe_codes():
    cause = OSError(12, 'secret=do-not-log')
    outer = WindowsProcessTreeError('windows_tree_process_create_failed', winerror=8)
    outer.__cause__ = cause
    detail = transport.exception_details(outer)
    assert detail == [dict(type='WindowsProcessTreeError', code='windows_tree_process_create_failed', winerror=8),
                      dict(type='OSError', errno=12)]
    assert 'secret' not in json.dumps(detail)


class FailedTransport:
    def __init__(self, command, **options):
        self.options = options
        self.killed = False

    def start(self):
        pass

    def snapshot(self):
        return dict(pid=17, running=False, contained=False, error='process_transport_WindowsProcessTreeError',
            error_details=[dict(type='WindowsProcessTreeError', code='windows_tree_process_create_failed', winerror=1455)],
            exit_code=-1, thread_alive=False, cleanup=dict(complete=self.killed),
            launch_diagnostic=dict(stage='atomic_windows_tree', tree=dict(phase='process_create', birth=None)))

    def stderr_text(self):
        return 'secret=do-not-log\nModuleNotFoundError: hidden_module_name'

    def kill(self):
        self.killed = True


def test_default_win32_factory_receives_exact_deadline_and_retains_failure(monkeypatch, caplog):
    monkeypatch.setattr(provider.time, 'monotonic', lambda: 100.)
    channels = []
    def factory(command, **options):
        channel = FailedTransport(command, **options)
        channels.append(channel)
        return channel
    monkeypatch.setattr(provider, 'BoundedProcessTransport', factory)
    owner = provider.WindowProcessProvider(WIN32_PROTOCOL, command_factory=lambda: COMMAND)
    with pytest.raises(provider.WindowProcessProviderError) as error:
        owner.open(timeout=29.375)
    assert error.value.code == 'win32_transport_start_failed'
    factory = channels[0].options['process_owner_factory']
    assert isinstance(factory, partial) and factory.keywords == dict(start_deadline=129.375)
    assert channels[0].options['max_stderr_bytes'] == 8192
    failure = owner.snapshot()['startup_failure']
    assert failure['remaining_s'] == 29.375
    assert failure['transport']['error_details'][0]['winerror'] == 1455
    assert failure['stderr']['exception_type'] == 'ModuleNotFoundError'
    assert 'secret' not in caplog.text and 'hidden_module_name' not in caplog.text
    assert owner.close()
    assert owner.snapshot()['startup_failure'] == failure


def test_factory_exception_has_safe_primary_detail(monkeypatch, caplog):
    def fail(*args, **kwargs):
        raise OSError(12, 'secret=do-not-log')
    owner = provider.WindowProcessProvider(WIN32_PROTOCOL, transport_factory=fail, command_factory=lambda: COMMAND)
    with pytest.raises(provider.WindowProcessProviderError):
        owner.open(timeout=1.)
    assert owner.snapshot()['startup_failure']['exception'] == [dict(type='OSError', errno=12)]
    assert 'secret' not in caplog.text
    assert owner.close()
