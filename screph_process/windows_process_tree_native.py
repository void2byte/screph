"""Lazy fixed-width Win32 ABI for an original atomic Job process tree.

CreateProcessW uses JOB_LIST and HANDLE_LIST in the same attribute list. There
is no suspended-then-assign fallback and no process/thread lookup by numeric ID.
All acquisitions enter the caller's retained ledger before a deadline check.
"""
from __future__ import annotations

import ctypes
from dataclasses import dataclass, field
import io
import math
import os
import subprocess
import sys
import time

from .windows_process_tree_contracts import WindowsProcessBirth, WindowsProcessTreeError


_DWORD = ctypes.c_uint32
_WORD = ctypes.c_uint16
_BOOL = ctypes.c_int32
_HANDLE = ctypes.c_void_p
_SIZE_T = ctypes.c_size_t
_ULONG_PTR = ctypes.c_size_t

CREATE_SUSPENDED = 0x00000004
CREATE_UNICODE_ENVIRONMENT = 0x00000400
EXTENDED_STARTUPINFO_PRESENT = 0x00080000
CREATE_NO_WINDOW = 0x08000000
STARTF_USESTDHANDLES = 0x00000100
HANDLE_FLAG_INHERIT = 0x00000001
DUPLICATE_SAME_ACCESS = 0x00000002
PROC_THREAD_ATTRIBUTE_HANDLE_LIST = 0x00020002
# Win10+ JOB_LIST assigns the Job at process creation, before any target code:
# https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-updateprocthreadattribute
PROC_THREAD_ATTRIBUTE_JOB_LIST = 0x0002000D
ERROR_INSUFFICIENT_BUFFER = 122
WAIT_OBJECT_0 = 0
WAIT_TIMEOUT = 258
MAX_ATTRIBUTE_BYTES = 65536
PROCESSOR_ARCHITECTURE_AMD64 = 9
PROCESSOR_ARCHITECTURE_ARM64 = 12


class _SYSTEM_INFO(ctypes.Structure):
    # The first two WORDs occupy the documented DWORD/anonymous-struct union.
    _fields_ = [
        ("wProcessorArchitecture", _WORD), ("wReserved", _WORD),
        ("dwPageSize", _DWORD), ("lpMinimumApplicationAddress", ctypes.c_void_p),
        ("lpMaximumApplicationAddress", ctypes.c_void_p),
        ("dwActiveProcessorMask", _ULONG_PTR), ("dwNumberOfProcessors", _DWORD),
        ("dwProcessorType", _DWORD), ("dwAllocationGranularity", _DWORD),
        ("wProcessorLevel", _WORD), ("wProcessorRevision", _WORD),
    ]


class _SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("nLength", _DWORD), ("lpSecurityDescriptor", ctypes.c_void_p), ("bInheritHandle", _BOOL)]


class _STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ("cb", _DWORD), ("lpReserved", ctypes.c_wchar_p), ("lpDesktop", ctypes.c_wchar_p),
        ("lpTitle", ctypes.c_wchar_p), ("dwX", _DWORD), ("dwY", _DWORD),
        ("dwXSize", _DWORD), ("dwYSize", _DWORD), ("dwXCountChars", _DWORD),
        ("dwYCountChars", _DWORD), ("dwFillAttribute", _DWORD), ("dwFlags", _DWORD),
        ("wShowWindow", _WORD), ("cbReserved2", _WORD), ("lpReserved2", ctypes.c_void_p),
        ("hStdInput", _HANDLE), ("hStdOutput", _HANDLE), ("hStdError", _HANDLE),
    ]


class _STARTUPINFOEXW(ctypes.Structure):
    _fields_ = [("StartupInfo", _STARTUPINFOW), ("lpAttributeList", ctypes.c_void_p)]


class _PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [("hProcess", _HANDLE), ("hThread", _HANDLE), ("dwProcessId", _DWORD), ("dwThreadId", _DWORD)]


class _FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", _DWORD), ("dwHighDateTime", _DWORD)]


@dataclass
class _Resources:
    process_handle: int | None = None
    thread_handle: int | None = None
    process_id: int | None = None
    stdin: io.FileIO | None = None
    stdout: io.FileIO | None = None
    stderr: io.FileIO | None = None
    raw_handles: dict[str, int] = field(default_factory=dict)
    crt_fds: dict[str, int] = field(default_factory=dict)
    attribute_buffer: object | None = None
    attribute_initialized: bool = False
    attribute_values: list = field(default_factory=list)
    # A close error after FileIO has relinquished its fd is not retriable by
    # numeric fd. Keep uncertainty instead of closing a possibly reused fd.
    pipe_close_uncertain: bool = False


def _check(deadline):
    if time.monotonic() >= deadline:
        raise WindowsProcessTreeError("windows_tree_timeout")


class WindowsProcessTreeNative:
    """Native work is admitted on construction by the launch worker only."""

    def __init__(self):
        if sys.platform != "win32" or sys.getwindowsversion().major < 10:
            raise WindowsProcessTreeError("windows_tree_platform_unsupported")
        if ctypes.sizeof(_HANDLE) != 8 or ctypes.sizeof(ctypes.c_wchar) != 2:
            raise WindowsProcessTreeError("windows_tree_arch_unsupported")
        try:
            import msvcrt
            self._crt = msvcrt
            self._kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            self._bind()
        except Exception as error:
            raise WindowsProcessTreeError("windows_tree_native_unavailable") from error
        # Python's descriptive platform string can depend on the launch
        # environment. Query Windows directly; this API exists on all Win10
        # versions supported by the atomic Job owner. ABI guards stay above.
        system_info = _SYSTEM_INFO()
        self._kernel.GetNativeSystemInfo(ctypes.byref(system_info))
        if system_info.wProcessorArchitecture not in {
                PROCESSOR_ARCHITECTURE_AMD64, PROCESSOR_ARCHITECTURE_ARM64}:
            raise WindowsProcessTreeError("windows_tree_arch_unsupported")

    def _bind(self):
        signatures = {
            "CreatePipe": ([ctypes.POINTER(_HANDLE), ctypes.POINTER(_HANDLE),
                            ctypes.POINTER(_SECURITY_ATTRIBUTES), _DWORD], _BOOL),
            "SetHandleInformation": ([_HANDLE, _DWORD, _DWORD], _BOOL),
            "GetCurrentProcess": ([], _HANDLE),
            "GetNativeSystemInfo": ([ctypes.POINTER(_SYSTEM_INFO)], None),
            "DuplicateHandle": ([_HANDLE, _HANDLE, _HANDLE, ctypes.POINTER(_HANDLE), _DWORD, _BOOL, _DWORD], _BOOL),
            "CloseHandle": ([_HANDLE], _BOOL),
            "InitializeProcThreadAttributeList": ([ctypes.c_void_p, _DWORD, _DWORD, ctypes.POINTER(_SIZE_T)], _BOOL),
            "UpdateProcThreadAttribute": ([ctypes.c_void_p, _DWORD, _ULONG_PTR, ctypes.c_void_p,
                                           _SIZE_T, ctypes.c_void_p, ctypes.POINTER(_SIZE_T)], _BOOL),
            "DeleteProcThreadAttributeList": ([ctypes.c_void_p], None),
            "CreateProcessW": ([ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_void_p,
                                _BOOL, _DWORD, ctypes.c_void_p, ctypes.c_wchar_p,
                                ctypes.POINTER(_STARTUPINFOEXW), ctypes.POINTER(_PROCESS_INFORMATION)], _BOOL),
            "GetProcessId": ([_HANDLE], _DWORD),
            "GetProcessTimes": ([_HANDLE, ctypes.POINTER(_FILETIME), ctypes.POINTER(_FILETIME),
                                 ctypes.POINTER(_FILETIME), ctypes.POINTER(_FILETIME)], _BOOL),
            "IsProcessInJob": ([_HANDLE, _HANDLE, ctypes.POINTER(_BOOL)], _BOOL),
            "ResumeThread": ([_HANDLE], _DWORD),
            "WaitForSingleObject": ([_HANDLE, _DWORD], _DWORD),
            "GetExitCodeProcess": ([_HANDLE, ctypes.POINTER(_DWORD)], _BOOL),
        }
        for name, (arguments, result) in signatures.items():
            operation = getattr(self._kernel, name)
            operation.argtypes, operation.restype = arguments, result

    @staticmethod
    def new_resources():
        return _Resources()

    def _pipe(self, resources, name, *, parent_reads, deadline):
        _check(deadline)
        read, write = _HANDLE(), _HANDLE()
        security = _SECURITY_ATTRIBUTES(ctypes.sizeof(_SECURITY_ATTRIBUTES), None, True)
        if not self._kernel.CreatePipe(ctypes.byref(read), ctypes.byref(write), ctypes.byref(security), 0):
            raise WindowsProcessTreeError("windows_tree_pipe_create_failed")
        # CreatePipe returns both handles together: register both before checks.
        parent, child = (read.value, write.value) if parent_reads else (write.value, read.value)
        resources.raw_handles[name + "_parent"] = parent
        resources.raw_handles[name + "_child"] = child
        _check(deadline)
        if not self._kernel.SetHandleInformation(parent, HANDLE_FLAG_INHERIT, 0):
            raise WindowsProcessTreeError("windows_tree_pipe_create_failed")
        _check(deadline)
        return child

    def _stderr_handle(self, resources, stderr, deadline):
        if type(stderr) is int and stderr == subprocess.PIPE:
            return self._pipe(resources, "stderr", parent_reads=True, deadline=deadline)
        _check(deadline)
        if type(stderr) is int:
            # The temporary NUL descriptor is ours; a borrowed stream is not.
            fd = os.open(os.devnull, os.O_WRONLY | os.O_BINARY | os.O_NOINHERIT)
            resources.crt_fds["stderr_null"] = fd
            _check(deadline)
            source = self._crt.get_osfhandle(fd)
        else:
            source = self._crt.get_osfhandle(stderr.fileno())
        duplicate = _HANDLE()
        process = self._kernel.GetCurrentProcess()
        if not self._kernel.DuplicateHandle(process, source, process, ctypes.byref(duplicate), 0, True,
                                            DUPLICATE_SAME_ACCESS):
            raise WindowsProcessTreeError("windows_tree_pipe_create_failed")
        resources.raw_handles["stderr_child"] = duplicate.value
        _check(deadline)
        return duplicate.value

    def _attributes(self, resources, job_handle, children, deadline):
        _check(deadline)
        required = _SIZE_T()
        ctypes.set_last_error(0)
        succeeded = self._kernel.InitializeProcThreadAttributeList(None, 2, 0, ctypes.byref(required))
        if succeeded or ctypes.get_last_error() != ERROR_INSUFFICIENT_BUFFER or not 1 <= required.value <= MAX_ATTRIBUTE_BYTES:
            raise WindowsProcessTreeError("windows_tree_attribute_failed")
        _check(deadline)
        resources.attribute_buffer = ctypes.create_string_buffer(required.value)
        if not self._kernel.InitializeProcThreadAttributeList(resources.attribute_buffer, 2, 0, ctypes.byref(required)):
            raise WindowsProcessTreeError("windows_tree_attribute_failed")
        resources.attribute_initialized = True
        _check(deadline)
        job_value = (_HANDLE * 1)(job_handle)
        handles_value = (_HANDLE * len(children))(*children)
        resources.attribute_values = [job_value, handles_value]
        for attribute, value in ((PROC_THREAD_ATTRIBUTE_JOB_LIST, job_value),
                                 (PROC_THREAD_ATTRIBUTE_HANDLE_LIST, handles_value)):
            if not self._kernel.UpdateProcThreadAttribute(resources.attribute_buffer, 0, attribute,
                                                         value, ctypes.sizeof(value), None, None):
                raise WindowsProcessTreeError("windows_tree_attribute_failed")
            _check(deadline)

    def _stream(self, resources, name, mode, deadline):
        _check(deadline)
        key = name + "_parent"
        flags = os.O_BINARY | os.O_NOINHERIT | (os.O_RDONLY if mode == "rb" else os.O_WRONLY)
        fd = self._crt.open_osfhandle(resources.raw_handles[key], flags)
        # open_osfhandle transfers the HANDLE on success. FileIO transfers the
        # existing fd only on constructor success (fd_is_own stays zero):
        # https://raw.githubusercontent.com/python/cpython/v3.12.10/Modules/_io/fileio.c
        del resources.raw_handles[key]
        resources.crt_fds[name] = fd
        _check(deadline)
        stream = io.FileIO(fd, mode, closefd=True)
        setattr(resources, name, stream)
        del resources.crt_fds[name]
        _check(deadline)

    def create(self, resources, job_handle, command, cwd, env, stderr, deadline):
        input_handle = self._pipe(resources, "stdin", parent_reads=False, deadline=deadline)
        output_handle = self._pipe(resources, "stdout", parent_reads=True, deadline=deadline)
        error_handle = self._stderr_handle(resources, stderr, deadline)
        self._attributes(resources, job_handle, [input_handle, output_handle, error_handle], deadline)
        startup = _STARTUPINFOEXW()
        startup.StartupInfo.cb = ctypes.sizeof(startup)
        startup.StartupInfo.dwFlags = STARTF_USESTDHANDLES
        startup.StartupInfo.hStdInput, startup.StartupInfo.hStdOutput, startup.StartupInfo.hStdError = (
            input_handle, output_handle, error_handle)
        startup.lpAttributeList = ctypes.addressof(resources.attribute_buffer)
        information = _PROCESS_INFORMATION()
        command_line = ctypes.create_unicode_buffer(subprocess.list2cmdline(command))
        environment = None if env is None else ctypes.create_unicode_buffer(
            "\x00".join(f"{key}={value}" for key, value in sorted(env.items(), key=lambda pair: pair[0].upper())) + "\x00\x00")
        _check(deadline)
        flags = CREATE_SUSPENDED | CREATE_UNICODE_ENVIRONMENT | EXTENDED_STARTUPINFO_PRESENT | CREATE_NO_WINDOW
        if not self._kernel.CreateProcessW(command[0], command_line, None, None, True, flags,
                                          environment, cwd, ctypes.byref(startup), ctypes.byref(information)):
            raise WindowsProcessTreeError(
                "windows_tree_process_create_failed", winerror=ctypes.get_last_error() & 0xffffffff,
            )
        resources.process_handle = information.hProcess
        resources.thread_handle = information.hThread
        resources.process_id = information.dwProcessId
        if not resources.process_handle or not resources.thread_handle or not resources.process_id:
            raise WindowsProcessTreeError("windows_tree_process_create_failed")
        _check(deadline)
        # Parent copies of child-side writers must close before an external
        # reader can observe EOF. Only the finite HANDLE_LIST is inherited;
        # notably the kill-on-close Job handle is never inherited by the target.
        self._close_child_handles(resources, deadline)
        self._delete_attributes(resources, deadline)
        for name, mode in (("stdin", "wb"), ("stdout", "rb")):
            self._stream(resources, name, mode, deadline)
        if type(stderr) is int and stderr == subprocess.PIPE:
            self._stream(resources, "stderr", "rb", deadline)
        if "stderr_null" in resources.crt_fds:
            self._close_fd(resources, "stderr_null", deadline)

    def process_birth(self, process_handle):
        pid = self._kernel.GetProcessId(process_handle)
        creation, exit_time, kernel, user = (_FILETIME() for _ in range(4))
        if not pid or not self._kernel.GetProcessTimes(process_handle, ctypes.byref(creation), ctypes.byref(exit_time),
                                                     ctypes.byref(kernel), ctypes.byref(user)):
            raise WindowsProcessTreeError("windows_tree_birth_unconfirmed")
        try:
            return WindowsProcessBirth(pid, (creation.dwHighDateTime << 32) | creation.dwLowDateTime)
        except ValueError as error:
            raise WindowsProcessTreeError("windows_tree_birth_unconfirmed") from error

    def is_in_job(self, process_handle, job_handle):
        member = _BOOL()
        if not self._kernel.IsProcessInJob(process_handle, job_handle, ctypes.byref(member)):
            raise WindowsProcessTreeError("windows_tree_job_unconfirmed")
        return member.value != 0

    def resume(self, thread_handle):
        if self._kernel.ResumeThread(thread_handle) != 1:
            raise WindowsProcessTreeError("windows_tree_resume_failed")

    def observe_exit(self, process_handle):
        result = self._kernel.WaitForSingleObject(process_handle, 0)
        if result == WAIT_TIMEOUT:
            return None
        if result != WAIT_OBJECT_0:
            raise WindowsProcessTreeError("windows_tree_target_status_failed")
        code = _DWORD()
        if not self._kernel.GetExitCodeProcess(process_handle, ctypes.byref(code)):
            raise WindowsProcessTreeError("windows_tree_target_status_failed")
        return code.value

    def wait_exit(self, process_handle, timeout):
        result = self._kernel.WaitForSingleObject(process_handle, max(0, min(30000, math.ceil(timeout * 1000))))
        if result not in {WAIT_OBJECT_0, WAIT_TIMEOUT}:
            raise WindowsProcessTreeError("windows_tree_target_status_failed")
        return result == WAIT_OBJECT_0

    def _close_child_handles(self, resources, deadline):
        first_error = None
        for key in tuple(resources.raw_handles):
            if not key.endswith("_child"):
                continue
            _check(deadline)
            if self._kernel.CloseHandle(resources.raw_handles[key]):
                del resources.raw_handles[key]
            elif first_error is None:
                first_error = WindowsProcessTreeError("windows_tree_pipe_close_failed")
            _check(deadline)
        if first_error is not None:
            raise first_error

    def _delete_attributes(self, resources, deadline):
        _check(deadline)
        if resources.attribute_initialized:
            self._kernel.DeleteProcThreadAttributeList(resources.attribute_buffer)
            resources.attribute_initialized = False
        resources.attribute_buffer = None
        resources.attribute_values.clear()
        _check(deadline)

    @staticmethod
    def _close_fd(resources, key, deadline):
        _check(deadline)
        # On a close error descriptor lifetime is uncertain. Never retry a
        # number that may have been recycled by another thread.
        fd = resources.crt_fds.pop(key)
        try:
            os.close(fd)
        except OSError as error:
            resources.pipe_close_uncertain = True
            raise WindowsProcessTreeError("windows_tree_pipe_close_failed") from error
        _check(deadline)

    def close_resources(self, resources, deadline):
        self._close_child_handles(resources, deadline)
        self._delete_attributes(resources, deadline)
        errors = []
        for key in tuple(resources.raw_handles):
            _check(deadline)
            if self._kernel.CloseHandle(resources.raw_handles[key]):
                del resources.raw_handles[key]
            else:
                errors.append("windows_tree_pipe_close_failed")
            _check(deadline)
        for key in tuple(resources.crt_fds):
            try:
                self._close_fd(resources, key, deadline)
            except WindowsProcessTreeError as error:
                if error.code != "windows_tree_pipe_close_failed":
                    raise
                errors.append("windows_tree_pipe_close_failed")
        for name in ("stdin", "stdout", "stderr"):
            stream = getattr(resources, name)
            if stream is None:
                continue
            _check(deadline)
            try:
                stream.close()  # Always our unbuffered FileIO, never borrowed stderr.
                if stream.closed is not True:
                    raise OSError("owned pipe did not close")
                setattr(resources, name, None)
            except Exception:
                if stream.closed:
                    resources.pipe_close_uncertain = True
                    setattr(resources, name, None)
                errors.append("windows_tree_pipe_close_failed")
            _check(deadline)
        for name, code in (("thread_handle", "windows_tree_thread_close_failed"),
                           ("process_handle", "windows_tree_process_close_failed")):
            handle = getattr(resources, name)
            if handle is None:
                continue
            _check(deadline)
            if self._kernel.CloseHandle(handle):
                setattr(resources, name, None)
            else:
                errors.append(code)
            _check(deadline)
        if errors or resources.pipe_close_uncertain:
            raise WindowsProcessTreeError(errors[0] if errors else "windows_tree_pipe_close_failed")

    @staticmethod
    def resources_empty(resources):
        return (resources.process_handle is None and resources.thread_handle is None
                and not resources.raw_handles and not resources.crt_fds
                and resources.stdin is None and resources.stdout is None and resources.stderr is None
                and resources.attribute_buffer is None and not resources.attribute_initialized
                and not resources.attribute_values and not resources.pipe_close_uncertain)
