"""Original-handle/atomic-Job ownership, with finite owned Windows fixtures."""
from __future__ import annotations

import ctypes
from dataclasses import FrozenInstanceError
import importlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from screph_process import windows_process_tree as lifecycle
from screph_process import windows_process_tree_native as native_module
from screph_process.windows_process_tree_contracts import (
    WindowsProcessBirth, WindowsProcessTreeError, WindowsProcessTreeExitReceipt,
    WindowsProcessTreeIdentity, WindowsProcessTreeTargetStatus,
)


NONCE = "1" * 32
TOKEN = "2" * 32
BIRTH = WindowsProcessBirth(13, 101)
IDENTITY = WindowsProcessTreeIdentity(BIRTH, NONCE, TOKEN)
COMMAND = [r"C:\selected python\python.exe", "-c", "pass"]
CWD = r"C:\workspace"


class FakeNative:
    def __init__(self):
        self.calls = []
        self.birth = BIRTH
        self.exit_code = None
        self.fail_create = None
        self.fail_resume = False
        self.fail_close = False
        self.owns_job = True

    def new_resources(self):
        self.calls.append("resources")
        return SimpleNamespace(process_handle=None, thread_handle=None, process_id=None,
                               stdin=None, stdout=None, stderr=None, empty=False)

    def create(self, resources, handle, command, cwd, env, stderr, deadline):
        self.calls.append(("create", handle, command, cwd, env, stderr))
        resources.process_handle, resources.thread_handle, resources.process_id = 51, 52, 13
        resources.stdin, resources.stdout = io.BytesIO(), io.BytesIO()
        resources.stderr = io.BytesIO() if stderr == subprocess.PIPE else None
        if self.fail_create is not None:
            raise self.fail_create

    def process_birth(self, handle):
        self.calls.append(("birth", handle))
        return self.birth

    def is_in_job(self, process, job):
        self.calls.append(("member", process, job))
        return self.owns_job

    def resume(self, handle):
        self.calls.append(("resume", handle))
        if self.fail_resume:
            raise WindowsProcessTreeError("windows_tree_resume_failed")

    def observe_exit(self, handle):
        self.calls.append(("exit", handle))
        return self.exit_code

    def wait_exit(self, handle, timeout):
        self.calls.append(("wait", handle, timeout))
        time.sleep(min(timeout, .001))

    def close_resources(self, resources, deadline):
        self.calls.append("resources_close")
        if self.fail_close:
            self.fail_close = False
            raise WindowsProcessTreeError("windows_tree_thread_close_failed")
        for name in ("stdin", "stdout", "stderr"):
            stream = getattr(resources, name)
            if stream is not None:
                stream.close()
                setattr(resources, name, None)
        resources.process_handle = resources.thread_handle = None
        resources.empty = True

    @staticmethod
    def resources_empty(resources):
        return resources.empty


class FakeJob:
    def __init__(self, native):
        self.native = native
        self.is_open = False
        self.original_handle = 91
        self.calls = []
        self.empty = False
        self.retain_population = False
        self.fail_open = False
        self.fail_terminate = False
        self.fail_close = False

    def open(self):
        self.calls.append("open")
        self.is_open = True
        if self.fail_open:
            raise OSError("Job configuration failed after allocation")

    def terminate(self, code):
        self.calls.append(("terminate", code))
        if self.fail_terminate:
            self.fail_terminate = False
            raise OSError("temporary terminate failure")
        if self.native.exit_code is None:
            self.native.exit_code = code
        if not self.retain_population:
            self.empty = True

    def is_empty(self):
        self.calls.append("population")
        return self.empty

    def close(self):
        self.calls.append("close")
        if self.fail_close:
            self.fail_close = False
            raise OSError("temporary close failure")
        self.is_open = False


def _owner():
    native = FakeNative()
    job = FakeJob(native)
    return lifecycle.WindowsProcessTreeOwner(native=native, job_factory=lambda: job), native, job


def _start(owner, **kwargs):
    owner.start(COMMAND, cwd=CWD, launch_nonce=NONCE, **kwargs)


def test_portable_contracts_import_and_construction_are_inert(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("native bindings loaded on import or construction")
    monkeypatch.setattr(ctypes, "WinDLL", forbidden, raising=False)
    from screph_process import windows_job
    importlib.reload(windows_job)
    importlib.reload(native_module)
    owner = lifecycle.WindowsProcessTreeOwner()
    job = windows_job.WindowsJob(defer_creation=True)
    assert owner.target_status == WindowsProcessTreeTargetStatus()
    assert owner.cleanup_complete is False
    assert job.is_open is False
    # Portable leaf is also used by stores on Linux.
    assert "screph_process.windows_process_tree_native" not in WindowsProcessBirth.__module__


@pytest.mark.parametrize("value", [True, 0, -1, 1 << 31, 1.0, "1"])
def test_birth_rejects_out_of_profile_pid(value):
    with pytest.raises(ValueError):
        WindowsProcessBirth(value, 101)


@pytest.mark.parametrize("value", [True, 0, -1, 1 << 63, 1.0, "1"])
def test_birth_rejects_out_of_profile_ticks(value):
    with pytest.raises(ValueError):
        WindowsProcessBirth(13, value)


@pytest.mark.parametrize("value", ["0" * 32, "A" * 32, "a" * 31, "z" * 32, 1, None])
def test_identity_tokens_are_strict(value):
    with pytest.raises(ValueError):
        WindowsProcessTreeIdentity(BIRTH, value, TOKEN)
    with pytest.raises(ValueError):
        WindowsProcessTreeIdentity(BIRTH, NONCE, value)


@pytest.mark.parametrize("item", [BIRTH, IDENTITY, WindowsProcessTreeExitReceipt(IDENTITY, 0),
                                  WindowsProcessTreeTargetStatus(IDENTITY, WindowsProcessTreeExitReceipt(IDENTITY, 259))])
def test_portable_codecs_are_exact_and_immutable(item):
    assert type(item).from_document(json.loads(json.dumps(item.to_document()))) == item
    document = item.to_document()
    document["unknown"] = 1
    with pytest.raises(ValueError):
        type(item).from_document(document)
    document = item.to_document()
    del document[next(iter(document))]
    with pytest.raises(ValueError):
        type(item).from_document(document)
    with pytest.raises(FrozenInstanceError):
        item.any_new_field = 1


@pytest.mark.parametrize("value", [True, -1, 1 << 32, "0", 0.0])
def test_receipt_is_exact_unsigned_dword(value):
    with pytest.raises(ValueError):
        WindowsProcessTreeExitReceipt(IDENTITY, value)


def test_status_cannot_certify_a_different_target_or_unknown_code():
    other = WindowsProcessTreeIdentity(WindowsProcessBirth(14, 102), NONCE, TOKEN)
    with pytest.raises(ValueError):
        WindowsProcessTreeTargetStatus(IDENTITY, WindowsProcessTreeExitReceipt(other, 0))
    with pytest.raises(ValueError):
        WindowsProcessTreeTargetStatus(error_code="anything")
    assert WindowsProcessTreeExitReceipt(IDENTITY, 0xffffffff).returncode == 0xffffffff


def test_callback_sees_every_resource_before_original_thread_resume():
    owner, native, job = _owner()
    observed = []
    def callback(identity):
        observed.append(identity)
        assert owner.target_status.identity is identity
        assert owner.stdin is not None and owner.stdout is not None and owner.stderr is not None
        assert owner._resources.process_handle == 51 and owner._resources.thread_handle == 52
        assert owner._job is job and job.is_open is True
        assert not any(isinstance(call, tuple) and call[0] == "resume" for call in native.calls)
    _start(owner, env={"ONLY": "selected"}, before_activate=callback)
    assert observed[0].birth == BIRTH and observed[0].launch_nonce == NONCE
    assert native.calls[-1] == ("resume", 52)
    assert native.calls[1] == ("create", 91, COMMAND, CWD, {"ONLY": "selected"}, subprocess.PIPE)
    assert owner.finish(timeout=.2) is True


@pytest.mark.parametrize("failure", ["job", "create", "callback", "resume", "membership", "birth"])
def test_failed_launch_retains_original_owner_until_explicit_finish(failure):
    owner, native, job = _owner()
    expected = {
        "job": "windows_tree_job_create_failed", "create": "windows_tree_process_create_failed",
        "callback": "windows_tree_callback_failed", "resume": "windows_tree_resume_failed",
        "membership": "windows_tree_job_unconfirmed", "birth": "windows_tree_birth_unconfirmed",
    }[failure]
    if failure == "job":
        job.fail_open = True
    elif failure == "create":
        native.fail_create = OSError("CreateProcess failed after acquisition")
    elif failure == "resume":
        native.fail_resume = True
    elif failure == "membership":
        native.owns_job = False
    elif failure == "birth":
        native.birth = WindowsProcessBirth(14, 101)
    def callback(identity):
        if failure == "callback":
            raise LookupError("primary callback failed")
    with pytest.raises(WindowsProcessTreeError) as caught:
        _start(owner, before_activate=callback)
    assert caught.value.code == expected and owner.error_code == expected
    assert owner.cleanup_complete is False and owner._job is job and job.is_open
    assert "close" not in job.calls
    assert owner.finish(timeout=.2) is True
    assert owner.cleanup_complete is True and owner.error_code == expected


@pytest.mark.parametrize("value", [True, 0, 151, float("inf"), "1"])
def test_timeout_validation_does_not_allocate(value):
    owner, native, job = _owner()
    with pytest.raises(WindowsProcessTreeError, match="windows_tree_timeout_invalid"):
        _start(owner, timeout=value)
    assert native.calls == [] and job.calls == []


@pytest.mark.parametrize("kwargs,code", [
    ({"command": ["python", "-c", "pass"]}, "windows_tree_command_invalid"),
    ({"command": [r"\selected\python.exe"]}, "windows_tree_command_invalid"),
    ({"command": [COMMAND[0], "\x00"]}, "windows_tree_command_invalid"),
    ({"cwd": "relative"}, "windows_tree_cwd_invalid"),
    ({"cwd": r"\workspace"}, "windows_tree_cwd_invalid"),
    ({"env": {"A": "1", "a": "2"}}, "windows_tree_env_invalid"),
    ({"env": {"A": 1}}, "windows_tree_env_invalid"),
    ({"env": {"A=B": "value"}}, "windows_tree_env_invalid"),
    ({"env": {"=C:=extra": "value"}}, "windows_tree_env_invalid"),
    ({"env": {"=C:": "one", "=c:": "two"}}, "windows_tree_env_invalid"),
    ({"stderr": subprocess.STDOUT}, "windows_tree_stderr_invalid"),
    ({"stderr": True}, "windows_tree_stderr_invalid"),
    ({"launch_nonce": "A" * 32}, "windows_tree_nonce_invalid"),
    ({"before_activate": 3}, "windows_tree_callback_invalid"),
])
def test_invalid_launch_is_finite_before_any_acquisition(kwargs, code):
    owner, native, job = _owner()
    options = {"command": COMMAND, "cwd": CWD, "launch_nonce": NONCE, **kwargs}
    with pytest.raises(WindowsProcessTreeError) as caught:
        owner.start(**options)
    assert caught.value.code == code and native.calls == [] and job.calls == []
    assert owner.finish(timeout=.2) is True


def test_nonblocking_stop_and_status_during_callback_prevent_activation():
    owner, native, job = _owner()
    entered, release = threading.Event(), threading.Event()
    errors = []
    def callback(identity):
        entered.set()
        assert release.wait(2)
    def run():
        try:
            _start(owner, before_activate=callback)
        except Exception as error:
            errors.append(error)
    thread = threading.Thread(target=run)
    thread.start()
    try:
        assert entered.wait(2)
        before = list(native.calls)
        started = time.monotonic()
        owner.request_stop()
        status = owner.poll_target_status()
        assert time.monotonic() - started < .1
        assert status.identity.birth == BIRTH and native.calls == before
    finally:
        release.set()
        thread.join(2)
    assert not thread.is_alive()
    assert errors[0].code == "windows_tree_activation_cancelled"
    assert ("resume", 52) not in native.calls
    assert owner.finish(timeout=.2) is True


def test_callback_ack_must_be_synchronous_none():
    owner, native, job = _owner()
    with pytest.raises(WindowsProcessTreeError, match="windows_tree_callback_unconfirmed"):
        _start(owner, before_activate=lambda identity: True)
    assert ("resume", 52) not in native.calls
    assert owner.finish(timeout=.2) is True


def test_late_create_keeps_allocated_original_handles_for_cleanup(monkeypatch):
    owner, native, job = _owner()
    clock = [0.0]
    monkeypatch.setattr(lifecycle.time, "monotonic", lambda: clock[0])
    real_create = native.create
    def late(*args):
        real_create(*args)
        clock[0] = 3.0
    native.create = late
    with pytest.raises(WindowsProcessTreeError, match="windows_tree_timeout"):
        _start(owner, timeout=2)
    assert owner._resources.process_handle == 51 and owner._job is job
    clock[0] = 0
    assert owner.finish(timeout=2) is True
    assert owner.target_status.exit_receipt is None  # no preactivation identity proof


@pytest.mark.parametrize("failure,code", [
    ("terminate", "windows_tree_job_terminate_failed"), ("resources", "windows_tree_thread_close_failed"),
    ("jobclose", "windows_tree_job_close_failed"), ("population", "windows_tree_cleanup_timeout"),
])
def test_cleanup_failure_retains_original_authority_and_explicit_retry(failure, code):
    owner, native, job = _owner()
    _start(owner)
    if failure == "terminate":
        job.fail_terminate = True
    elif failure == "resources":
        native.fail_close = True
    elif failure == "jobclose":
        job.fail_close = True
    else:
        job.retain_population = True
    assert owner.finish(timeout=.02) is False
    assert owner.cleanup_error_code == code and owner._job is job and job.is_open
    assert owner.cleanup_complete is False
    if failure == "population":
        assert "resources_close" not in native.calls and "close" not in job.calls
        job.empty = True
    assert owner.finish(timeout=.2) is True
    assert owner.cleanup_complete is True and owner.cleanup_error_code is None


def test_root_exit_receipt_is_preserved_while_a_descendant_is_stopped():
    owner, native, job = _owner()
    _start(owner)
    native.exit_code = 0
    status = owner.poll_target_status()
    assert status.exit_receipt == WindowsProcessTreeExitReceipt(status.identity, 0)
    assert owner.cleanup_complete is False
    assert owner.finish(timeout=.2) is True
    assert owner.target_status.exit_receipt is status.exit_receipt
    assert job.calls.index("population") < job.calls.index("close")


@pytest.mark.parametrize("bad", [True, -1, 1 << 32, "0", "birth"])
def test_bad_target_status_never_creates_a_success_receipt(bad):
    owner, native, job = _owner()
    _start(owner)
    native.exit_code = 0 if bad == "birth" else bad
    if bad == "birth":
        native.birth = WindowsProcessBirth(13, 102)
    assert owner.poll_target_status().error_code == "windows_tree_target_status_failed"
    assert owner.target_status.exit_receipt is None
    native.exit_code = 1
    assert owner.finish(timeout=.2) is True
    assert owner.target_status.error_code == "windows_tree_target_status_failed"


def test_primary_error_survives_cleanup_error_and_retry():
    owner, native, job = _owner()
    native.fail_resume = True
    with pytest.raises(WindowsProcessTreeError, match="windows_tree_resume_failed"):
        _start(owner)
    job.fail_close = True
    assert owner.finish(timeout=.2) is False
    assert owner.error_code == "windows_tree_resume_failed"
    assert owner.cleanup_error_code == "windows_tree_job_close_failed"
    assert owner.finish(timeout=.2) is True
    assert owner.error_code == "windows_tree_resume_failed"


def test_owner_is_not_reusable_after_start_or_finish():
    owner, native, job = _owner()
    _start(owner)
    with pytest.raises(WindowsProcessTreeError, match="windows_tree_already_started"):
        _start(owner)
    assert owner.finish(timeout=.2) is True
    assert owner.finish(timeout=.2) is True
    with pytest.raises(WindowsProcessTreeError, match="windows_tree_already_started"):
        _start(owner)


def test_off_host_win32_widths_and_offsets_are_fixed():
    assert ctypes.sizeof(native_module._DWORD) == 4 and ctypes.sizeof(native_module._BOOL) == 4
    assert ctypes.sizeof(native_module._FILETIME) == 8
    if ctypes.sizeof(ctypes.c_void_p) != 8:
        pytest.skip("native profile supports 64-bit Windows only")
    assert ctypes.sizeof(native_module._SECURITY_ATTRIBUTES) == 24
    assert ctypes.sizeof(native_module._STARTUPINFOW) == 104
    assert ctypes.sizeof(native_module._STARTUPINFOEXW) == 112
    assert native_module._STARTUPINFOEXW.lpAttributeList.offset == 104
    assert ctypes.sizeof(native_module._PROCESS_INFORMATION) == 24
    assert native_module._PROCESS_INFORMATION.dwProcessId.offset == 16
    from screph_process import windows_job
    assert ctypes.sizeof(windows_job._JOBOBJECT_BASIC_ACCOUNTING_INFORMATION) == 48
    assert ctypes.sizeof(windows_job._JOBOBJECT_EXTENDED_LIMIT_INFORMATION) == 144


class FakeKernel:
    def __init__(self):
        self.next_handle = 100
        self.handles = set()
        self.closed = []
        self.close_failures = set()
        self.attributes = []
        self.deleted_attributes = 0
        self.create_call = None
        self.fail_create = False
        self.fail_attribute = None
        self.exit_code = None
        self.resume_result = 1

    def allocate(self):
        self.next_handle += 1
        self.handles.add(self.next_handle)
        return self.next_handle

    def CreatePipe(self, read, write, security, size):
        ctypes.cast(read, ctypes.POINTER(native_module._HANDLE)).contents.value = self.allocate()
        ctypes.cast(write, ctypes.POINTER(native_module._HANDLE)).contents.value = self.allocate()
        return True

    def SetHandleInformation(self, handle, mask, flags):
        return True

    def CloseHandle(self, handle):
        if handle in self.close_failures:
            self.close_failures.remove(handle)
            return False
        assert handle in self.handles, "double or unowned handle close"
        self.handles.remove(handle)
        self.closed.append(handle)
        return True

    def InitializeProcThreadAttributeList(self, buffer, count, flags, size):
        if buffer is None:
            ctypes.cast(size, ctypes.POINTER(native_module._SIZE_T)).contents.value = 256
            ctypes.set_last_error(122)
            return False
        return True

    def UpdateProcThreadAttribute(self, buffer, flags, attribute, value, size, previous, returned):
        self.attributes.append((attribute, tuple(value)))
        return attribute != self.fail_attribute

    def DeleteProcThreadAttributeList(self, buffer):
        self.deleted_attributes += 1

    def CreateProcessW(self, executable, command, process_sa, thread_sa, inherit, flags, env, cwd, startup, output):
        info = ctypes.cast(output, ctypes.POINTER(native_module._PROCESS_INFORMATION)).contents
        start = ctypes.cast(startup, ctypes.POINTER(native_module._STARTUPINFOEXW)).contents
        self.create_call = (executable, command.value, inherit, flags, cwd, start.StartupInfo.cb,
                            (start.StartupInfo.hStdInput, start.StartupInfo.hStdOutput, start.StartupInfo.hStdError))
        if self.fail_create:
            return False
        info.hProcess, info.hThread, info.dwProcessId, info.dwThreadId = self.allocate(), self.allocate(), 13, 14
        return True

    def GetProcessId(self, handle):
        return 13

    def GetProcessTimes(self, handle, creation, exited, kernel, user):
        ctypes.cast(creation, ctypes.POINTER(native_module._FILETIME)).contents.dwLowDateTime = 101
        return True

    def WaitForSingleObject(self, handle, milliseconds):
        return 258 if self.exit_code is None else 0

    def GetExitCodeProcess(self, handle, output):
        ctypes.cast(output, ctypes.POINTER(native_module._DWORD)).contents.value = self.exit_code
        return True

    def ResumeThread(self, handle):
        return self.resume_result


def _abi_adapter(monkeypatch):
    kernel = FakeKernel()
    fds = {}
    next_fd = [200]
    def open_osfhandle(handle, flags):
        next_fd[0] += 1
        fds[next_fd[0]] = handle
        return next_fd[0]
    class File:
        def __init__(self, fd, mode, closefd):
            self.fd, self.closed = fd, False
        def close(self):
            if not self.closed:
                assert kernel.CloseHandle(fds.pop(self.fd))
                self.closed = True
    monkeypatch.setattr(ctypes, "set_last_error", getattr(ctypes, "set_last_error", lambda value: None), raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 122, raising=False)
    monkeypatch.setattr(native_module.io, "FileIO", File)
    monkeypatch.setattr(native_module.os, "O_BINARY", getattr(os, "O_BINARY", 0), raising=False)
    monkeypatch.setattr(native_module.os, "O_NOINHERIT", getattr(os, "O_NOINHERIT", 0), raising=False)
    native = native_module.WindowsProcessTreeNative.__new__(native_module.WindowsProcessTreeNative)
    native._kernel = kernel
    native._crt = SimpleNamespace(open_osfhandle=open_osfhandle)
    return native, kernel, fds


def test_atomic_native_attributes_and_handles_use_selected_executable(monkeypatch):
    native, kernel, fds = _abi_adapter(monkeypatch)
    resources = native.new_resources()
    deadline = time.monotonic() + 2
    native.create(resources, 91, COMMAND, CWD, {"ONLY": "value"}, subprocess.PIPE, deadline)
    assert kernel.attributes[0] == (native_module.PROC_THREAD_ATTRIBUTE_JOB_LIST, (91,))
    assert kernel.attributes[1][0] == native_module.PROC_THREAD_ATTRIBUTE_HANDLE_LIST
    assert kernel.attributes[1][1] == kernel.create_call[-1]
    assert 91 not in kernel.attributes[1][1]  # owner-death guarantee requires Job not inherited
    assert kernel.create_call[:3] == (COMMAND[0], subprocess.list2cmdline(COMMAND), True)
    assert kernel.create_call[3] == 0x08080404
    assert kernel.create_call[4:6] == (CWD, 112)
    assert resources.process_id == 13 and resources.process_handle in kernel.handles
    assert kernel.deleted_attributes == 1 and resources.attribute_buffer is None
    assert all(not key.endswith("_child") for key in resources.raw_handles)
    native.close_resources(resources, deadline)
    assert native.resources_empty(resources) is True and not kernel.handles and not fds


def test_native_create_failure_preserves_win32_error_without_changing_owner_code(monkeypatch):
    native, kernel, _fds = _abi_adapter(monkeypatch)
    resources = native.new_resources()

    def denied(*_args):
        monkeypatch.setattr(ctypes, "get_last_error", lambda: 5)
        return False

    monkeypatch.setattr(kernel, "CreateProcessW", denied)
    try:
        with pytest.raises(WindowsProcessTreeError) as caught:
            native.create(resources, 91, COMMAND, CWD, None, subprocess.PIPE, time.monotonic() + 2)
        assert caught.value.code == "windows_tree_process_create_failed"
        assert caught.value.winerror == 5
        assert "WinError 5" in str(caught.value)
        assert resources.process_handle is None
    finally:
        native.close_resources(resources, time.monotonic() + 2)
    assert native.resources_empty(resources)


@pytest.mark.parametrize("failure", ["job_attribute", "handle_attribute", "create"])
def test_native_failure_keeps_all_allocations_for_exact_cleanup(monkeypatch, failure):
    native, kernel, fds = _abi_adapter(monkeypatch)
    if failure == "create":
        kernel.fail_create = True
    else:
        kernel.fail_attribute = (native_module.PROC_THREAD_ATTRIBUTE_JOB_LIST if failure == "job_attribute"
                                 else native_module.PROC_THREAD_ATTRIBUTE_HANDLE_LIST)
    resources = native.new_resources()
    deadline = time.monotonic() + 2
    with pytest.raises(WindowsProcessTreeError):
        native.create(resources, 91, COMMAND, CWD, None, subprocess.PIPE, deadline)
    assert resources.raw_handles and resources.attribute_buffer is not None
    native.close_resources(resources, deadline)
    assert native.resources_empty(resources) is True and not kernel.handles and not fds
    assert kernel.deleted_attributes == 1


def test_native_late_pipe_allocation_is_registered_before_deadline(monkeypatch):
    native, kernel, fds = _abi_adapter(monkeypatch)
    resources = native.new_resources()
    clock = [0.0]
    monkeypatch.setattr(native_module.time, "monotonic", lambda: clock[0])
    real_pipe = kernel.CreatePipe
    def late(*args):
        result = real_pipe(*args)
        clock[0] = 3
        return result
    kernel.CreatePipe = late
    with pytest.raises(WindowsProcessTreeError, match="windows_tree_timeout"):
        native._pipe(resources, "stdout", parent_reads=True, deadline=2)
    assert len(resources.raw_handles) == 2
    clock[0] = 0
    native.close_resources(resources, 2)
    assert not kernel.handles and native.resources_empty(resources) is True


def test_native_close_failure_retains_original_handle_for_explicit_retry(monkeypatch):
    native, kernel, fds = _abi_adapter(monkeypatch)
    resources = native.new_resources()
    deadline = time.monotonic() + 2
    native.create(resources, 91, COMMAND, CWD, None, subprocess.PIPE, deadline)
    handle = resources.thread_handle
    kernel.close_failures.add(handle)
    with pytest.raises(WindowsProcessTreeError, match="windows_tree_thread_close_failed"):
        native.close_resources(resources, deadline)
    assert resources.thread_handle == handle and resources.process_handle is None
    assert handle not in kernel.closed and native.resources_empty(resources) is False
    native.close_resources(resources, deadline)
    assert kernel.closed.count(handle) == 1 and native.resources_empty(resources) is True


def test_child_writer_close_failure_does_not_take_external_reader_pipe(monkeypatch):
    native, kernel, fds = _abi_adapter(monkeypatch)
    resources = native.new_resources()
    deadline = time.monotonic() + 2
    native._pipe(resources, "stdout", parent_reads=True, deadline=deadline)
    child, parent = resources.raw_handles["stdout_child"], resources.raw_handles["stdout_parent"]
    kernel.close_failures.add(child)
    with pytest.raises(WindowsProcessTreeError, match="windows_tree_pipe_close_failed"):
        native.close_resources(resources, deadline)
    assert resources.raw_handles == {"stdout_child": child, "stdout_parent": parent}
    native.close_resources(resources, deadline)
    assert not kernel.handles and native.resources_empty(resources) is True


def test_ambiguous_numeric_fd_close_is_never_retried(monkeypatch):
    native, kernel, fds = _abi_adapter(monkeypatch)
    resources = native.new_resources()
    resources.crt_fds["temporary"] = 71
    calls = []
    def failed(fd):
        calls.append(fd)
        raise OSError("ambiguous CRT close")
    monkeypatch.setattr(native_module.os, "close", failed)
    for _ in range(2):
        with pytest.raises(WindowsProcessTreeError, match="windows_tree_pipe_close_failed"):
            native.close_resources(resources, time.monotonic() + 2)
    assert calls == [71] and resources.pipe_close_uncertain is True
    assert native.resources_empty(resources) is False


@pytest.mark.parametrize("result", [0, 2, 0xffffffff])
def test_original_thread_resume_requires_exact_initial_suspend_count(monkeypatch, result):
    native, kernel, fds = _abi_adapter(monkeypatch)
    kernel.resume_result = result
    with pytest.raises(WindowsProcessTreeError, match="windows_tree_resume_failed"):
        native.resume(52)


def test_signalled_process_exit_259_is_a_real_exit_code(monkeypatch):
    native, kernel, fds = _abi_adapter(monkeypatch)
    assert native.observe_exit(51) is None
    kernel.exit_code = 259
    assert native.observe_exit(51) == 259


NATIVE_WINDOWS = pytest.mark.skipif(sys.platform != "win32", reason="owned Windows atomic Job native fixture")


def _wait_document(path, *, process=None, timeout=8):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists():
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                pass
        if process is not None and process.poll() is not None:
            pytest.fail(f"owned fixture exited before ready: {process.returncode}")
        time.sleep(.01)
    pytest.fail("owned fixture did not become ready within budget")


def _wait_receipt(owner, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = owner.poll_target_status()
        assert status.error_code is None
        if status.exit_receipt is not None:
            return status.exit_receipt
        time.sleep(.005)
    pytest.fail("original target did not exit within budget")


def _test_process_handle(pid):
    """Monitor/cleanup only this test's published child, never production authority."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes, kernel.OpenProcess.restype = [ctypes.c_uint32, ctypes.c_int32, ctypes.c_uint32], ctypes.c_void_p
    kernel.WaitForSingleObject.argtypes, kernel.WaitForSingleObject.restype = [ctypes.c_void_p, ctypes.c_uint32], ctypes.c_uint32
    kernel.TerminateProcess.argtypes, kernel.TerminateProcess.restype = [ctypes.c_void_p, ctypes.c_uint32], ctypes.c_int32
    kernel.CloseHandle.argtypes, kernel.CloseHandle.restype = [ctypes.c_void_p], ctypes.c_int32
    handle = kernel.OpenProcess(0x100000 | 0x1000 | 1, False, pid)
    assert handle, "could not hold owned fixture process for cleanup"
    return kernel, handle


def _release_test_handles(handles):
    for kernel, handle in handles:
        if kernel.WaitForSingleObject(handle, 0) == 258:
            kernel.TerminateProcess(handle, 97)
            kernel.WaitForSingleObject(handle, 3000)
        kernel.CloseHandle(handle)


@NATIVE_WINDOWS
def test_native_selected_venv_stdio_env_and_graceful_original_receipt(tmp_path):
    owner = lifecycle.WindowsProcessTreeOwner()
    report = tmp_path / "report.json"
    error_file = (tmp_path / "stderr.txt").open("wb", buffering=0)
    output = []
    readers = []
    def callback(identity):
        assert owner.target_status.identity == identity
        assert isinstance(owner.stdin, io.FileIO) and isinstance(owner.stdout, io.FileIO)
        assert owner.stderr is None and owner._job.is_empty() is False
        thread = threading.Thread(target=lambda: output.append(owner.stdout.read()))
        readers.append(thread)
        thread.start()
    code = ("import json,os,sys; from pathlib import Path; "
            "Path(sys.argv[1]).write_text(json.dumps({'value':os.environ['SCREPH_ATOMIC_TEST'],'arg':sys.argv[2]})); "
            "print('owned-output',flush=True); print('borrowed-error',file=sys.stderr,flush=True)")
    try:
        owner.start([sys.executable, "-u", "-c", code, str(report), 'quoted "argument"'],
                    cwd=str(tmp_path), env={**os.environ, "SCREPH_ATOMIC_TEST": "selected"},
                    stderr=error_file, launch_nonce=NONCE, before_activate=callback)
        assert _wait_document(report) == {"value": "selected", "arg": 'quoted "argument"'}
        receipt = _wait_receipt(owner)
        assert receipt.exit_code == 0 and receipt.identity.launch_nonce == NONCE
        for reader in readers:
            reader.join(3)
            assert not reader.is_alive()
        assert output == [b"owned-output\r\n"]
        assert owner.finish(timeout=3) is True and owner.target_status.exit_receipt is receipt
        assert error_file.closed is False
        assert (tmp_path / "stderr.txt").read_bytes() == b"borrowed-error\r\n"
    finally:
        owner.finish(timeout=3)
        for reader in readers:
            reader.join(3)
        error_file.close()


@NATIVE_WINDOWS
def test_native_original_root_exit_does_not_prove_descendant_cleanup(tmp_path):
    owner = lifecycle.WindowsProcessTreeOwner()
    report = tmp_path / "report.json"
    handles = []
    code = ("import json,subprocess,sys; from pathlib import Path; "
            "child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)']); "
            "Path(sys.argv[1]).write_text(json.dumps({'child':child.pid}))")
    try:
        owner.start([sys.executable, "-c", code, str(report)], cwd=str(tmp_path), stderr=subprocess.DEVNULL)
        data = _wait_document(report)
        handles.append(_test_process_handle(data["child"]))
        receipt = _wait_receipt(owner)
        assert receipt.exit_code == 0 and owner._job.is_empty() is False
        assert owner.cleanup_complete is False
        assert owner.finish(timeout=3) is True
        assert owner.target_status.exit_receipt is receipt
        assert all(kernel.WaitForSingleObject(handle, 3000) == 0 for kernel, handle in handles)
    finally:
        owner.finish(timeout=3)
        _release_test_handles(handles)


@NATIVE_WINDOWS
@pytest.mark.parametrize("suspended", [True, False])
def test_atomic_job_ends_venv_tree_on_hard_owner_death_even_before_resume(tmp_path, suspended):
    ready, marker = tmp_path / "ready.json", tmp_path / "activated.json"
    script = tmp_path / "owner.py"
    script.write_text(
        "import json,sys,time; from pathlib import Path\n"
        "sys.path.insert(0,sys.argv[1])\n"
        "from screph_process.windows_process_tree import WindowsProcessTreeOwner\n"
        "ready,marker=Path(sys.argv[3]),Path(sys.argv[4]); suspended=sys.argv[5]=='1'\n"
        "owner=WindowsProcessTreeOwner()\n"
        "code=\"import json,os,subprocess,sys,time; from pathlib import Path; child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)']); Path(sys.argv[1]).write_text(json.dumps({'actual':os.getpid(),'descendant':child.pid})); time.sleep(30)\"\n"
        "def before(identity):\n"
        "    if suspended:\n"
        "        ready.write_text(json.dumps({'identity':identity.to_document(),'pids':[identity.birth.pid]}))\n"
        "        time.sleep(30)\n"
        "owner.start([sys.argv[2],'-c',code,str(marker)],cwd=str(marker.parent),before_activate=before)\n"
        "if not suspended:\n"
        "    deadline=time.monotonic()+8\n"
        "    while not marker.exists() and time.monotonic()<deadline: time.sleep(.01)\n"
        "    data=json.loads(marker.read_text())\n"
        "    ready.write_text(json.dumps({'identity':owner.target_status.identity.to_document(),'pids':[owner.target_status.identity.birth.pid,data['actual'],data['descendant']]}))\n"
        "time.sleep(30)\n", encoding="utf-8")
    root = str(Path(__file__).resolve().parents[1])
    # Base interpreter is the owner fixture itself; selected venv redirector is
    # deliberately the target, so killing Popen's owner handle is unambiguous.
    fixture = subprocess.Popen([sys._base_executable, str(script), root, sys.executable,
                                str(ready), str(marker), "1" if suspended else "0"],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                               creationflags=subprocess.CREATE_NO_WINDOW)
    handles = []
    try:
        data = _wait_document(ready, process=fixture)
        identity = WindowsProcessTreeIdentity.from_document(data["identity"])
        assert identity.birth.pid in data["pids"]
        handles = [_test_process_handle(pid) for pid in set(data["pids"])]
        assert all(kernel.WaitForSingleObject(handle, 0) == 258 for kernel, handle in handles)
        if suspended:
            assert not marker.exists()
        fixture.kill()
        fixture.wait(timeout=3)
        assert all(kernel.WaitForSingleObject(handle, 5000) == 0 for kernel, handle in handles)
        if suspended:
            assert not marker.exists()
    finally:
        if fixture.poll() is None:
            fixture.kill()
            fixture.wait(timeout=3)
        _release_test_handles(handles)
        fixture.stderr.close()


@NATIVE_WINDOWS
def test_native_create_failure_cleans_partial_pipes_without_a_target(tmp_path):
    owner = lifecycle.WindowsProcessTreeOwner()
    with pytest.raises(WindowsProcessTreeError, match="windows_tree_process_create_failed"):
        owner.start([str(tmp_path / "missing.exe")], cwd=str(tmp_path))
    assert owner.target_status.identity is None and owner.cleanup_complete is False
    assert owner.finish(timeout=3) is True
    assert owner.target_status.exit_receipt is None


@NATIVE_WINDOWS
def test_native_resume_failure_retains_suspended_root_and_job_close_retry(tmp_path):
    from screph_process.windows_job import WindowsJob
    class FailingResume(native_module.WindowsProcessTreeNative):
        def resume(self, thread_handle):
            raise WindowsProcessTreeError("windows_tree_resume_failed")
    class CloseOnceJob(WindowsJob):
        def __init__(self):
            super().__init__(defer_creation=True)
            self.fail_close = True
        def close(self):
            if self.fail_close:
                self.fail_close = False
                raise OSError("injected original Job close failure")
            return super().close()
    owner = lifecycle.WindowsProcessTreeOwner(native=FailingResume(), job_factory=CloseOnceJob)
    marker = tmp_path / "must_not_run"
    handles = []
    try:
        with pytest.raises(WindowsProcessTreeError, match="windows_tree_resume_failed"):
            owner.start([sys.executable, "-c", f"from pathlib import Path; Path({str(marker)!r}).touch()"],
                        cwd=str(tmp_path))
        handles.append(_test_process_handle(owner.target_status.identity.birth.pid))
        assert not marker.exists()
        assert owner.finish(timeout=3) is False
        assert owner.cleanup_error_code == "windows_tree_job_close_failed" and owner._job.is_open
        assert all(kernel.WaitForSingleObject(handle, 3000) == 0 for kernel, handle in handles)
        assert owner.finish(timeout=3) is True
        assert owner.error_code == "windows_tree_resume_failed" and not marker.exists()
    finally:
        owner.finish(timeout=3)
        _release_test_handles(handles)
