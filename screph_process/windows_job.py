"""Single neutral Windows Job authority; native bindings load on first use."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import sys
import time


WINDOWS_CREATE_SUSPENDED = 0x00000004
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JOB_OBJECT_BASIC_ACCOUNTING_INFORMATION_CLASS = 1
JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS = 9
TH32CS_SNAPTHREAD = 0x00000004
THREAD_SUSPEND_RESUME = 0x0002
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


class WindowsJobError(OSError):
    pass


# Explicit Win32 widths, also inspectable on an LP64 non-Windows test host.
_DWORD = ctypes.c_uint32
_BOOL = ctypes.c_int32
_HANDLE = ctypes.c_void_p


class _JOBOBJECT_BASIC_ACCOUNTING_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("TotalUserTime", ctypes.c_int64), ("TotalKernelTime", ctypes.c_int64),
        ("ThisPeriodTotalUserTime", ctypes.c_int64), ("ThisPeriodTotalKernelTime", ctypes.c_int64),
        ("TotalPageFaultCount", _DWORD), ("TotalProcesses", _DWORD),
        ("ActiveProcesses", _DWORD), ("TotalTerminatedProcesses", _DWORD),
    ]


class _IO_COUNTERS(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint64) for name in (
        "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
        "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
    )]


class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", _DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", _DWORD),
        ("Affinity", ctypes.c_size_t), ("PriorityClass", _DWORD), ("SchedulingClass", _DWORD),
    ]


class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION), ("IoInfo", _IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class _THREADENTRY32(ctypes.Structure):
    _fields_ = [
        ("dwSize", _DWORD), ("cntUsage", _DWORD), ("th32ThreadID", _DWORD),
        ("th32OwnerProcessID", _DWORD), ("tpBasePri", ctypes.c_int32),
        ("tpDeltaPri", ctypes.c_int32), ("dwFlags", _DWORD),
    ]


_kernel32 = None


def _library():
    global _kernel32
    if _kernel32 is not None:
        return _kernel32
    if sys.platform != "win32":
        raise WindowsJobError("Windows Job Objects are unavailable")
    library = ctypes.WinDLL("kernel32", use_last_error=True)
    signatures = {
        "CreateJobObjectW": ([_HANDLE, ctypes.c_wchar_p], _HANDLE),
        "SetInformationJobObject": ([_HANDLE, ctypes.c_int32, _HANDLE, _DWORD], _BOOL),
        "QueryInformationJobObject": ([_HANDLE, ctypes.c_int32, _HANDLE, _DWORD, ctypes.POINTER(_DWORD)], _BOOL),
        "AssignProcessToJobObject": ([_HANDLE, _HANDLE], _BOOL),
        "CreateToolhelp32Snapshot": ([_DWORD, _DWORD], _HANDLE),
        "Thread32First": ([_HANDLE, ctypes.POINTER(_THREADENTRY32)], _BOOL),
        "Thread32Next": ([_HANDLE, ctypes.POINTER(_THREADENTRY32)], _BOOL),
        "OpenThread": ([_DWORD, _BOOL, _DWORD], _HANDLE),
        "ResumeThread": ([_HANDLE], _DWORD),
        "TerminateJobObject": ([_HANDLE, _DWORD], _BOOL),
        "CloseHandle": ([_HANDLE], _BOOL),
    }
    for name, (arguments, result) in signatures.items():
        operation = getattr(library, name)
        operation.argtypes, operation.restype = arguments, result
    _kernel32 = library
    return library


class WindowsJob:
    def __init__(self, *, defer_creation=False):
        self._handle = None
        self._opened = False
        self.activation_stage = "not_started"
        self.activation_started_at = None
        self.activation_threads_examined = 0
        if defer_creation:
            return
        try:
            self.open()
        except BaseException as error:
            try:
                self.close()
            except BaseException as cleanup_error:
                error.add_note(f"Job cleanup also failed: {cleanup_error}")
            raise

    def open(self):
        """Deferred owners publish this object before any handle allocation."""
        if self._opened:
            raise WindowsJobError("Windows Job Object already opened")
        self._opened = True
        library = _library()
        handle = library.CreateJobObjectW(None, None)  # Unnamed, non-inheritable.
        if not handle:
            raise WindowsJobError(ctypes.get_last_error(), "CreateJobObjectW failed")
        self._handle = handle
        limits = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not library.SetInformationJobObject(self._handle, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS,
                                              ctypes.byref(limits), ctypes.sizeof(limits)):
            raise WindowsJobError(ctypes.get_last_error(), "SetInformationJobObject failed")

    @property
    def original_handle(self):
        if not self._handle:
            raise WindowsJobError("Windows Job Object is closed")
        return int(self._handle)

    @property
    def is_open(self):
        return self._handle is not None

    def assign_and_resume(self, process_handle: int, process_id: int):
        """Existing generic route; atomic process-tree launch never uses this."""
        self.activation_started_at = time.monotonic()
        self.activation_stage = "job_assignment"
        library = _library()
        if not library.AssignProcessToJobObject(self.original_handle, _HANDLE(int(process_handle))):
            raise WindowsJobError(ctypes.get_last_error(), "AssignProcessToJobObject failed")
        thread_handle = self._open_primary_thread(int(process_id))
        try:
            self.activation_stage = "thread_resume"
            if library.ResumeThread(thread_handle) == 0xFFFFFFFF:
                raise WindowsJobError(ctypes.get_last_error(), "ResumeThread failed")
            self.activation_stage = "resumed"
        finally:
            library.CloseHandle(thread_handle)

    def _open_primary_thread(self, process_id):
        library = _library()
        self.activation_stage = "thread_snapshot"
        snapshot = library.CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD, 0)
        if int(snapshot) == INVALID_HANDLE_VALUE:
            raise WindowsJobError(ctypes.get_last_error(), "CreateToolhelp32Snapshot failed")
        try:
            entry = _THREADENTRY32()
            entry.dwSize = ctypes.sizeof(entry)
            self.activation_stage = "thread_search"
            has_entry = bool(library.Thread32First(snapshot, ctypes.byref(entry)))
            while has_entry:
                self.activation_threads_examined += 1
                if int(entry.th32OwnerProcessID) == process_id:
                    thread = library.OpenThread(THREAD_SUSPEND_RESUME, False, entry.th32ThreadID)
                    if thread:
                        return thread
                has_entry = bool(library.Thread32Next(snapshot, ctypes.byref(entry)))
        finally:
            library.CloseHandle(snapshot)
        raise WindowsJobError(ctypes.get_last_error(), f"suspended process thread was not found: {process_id}")

    def terminate(self, exit_code=1):
        if self._handle and not _library().TerminateJobObject(self._handle, int(exit_code)):
            raise WindowsJobError(ctypes.get_last_error(), "TerminateJobObject failed")

    def is_empty(self):
        """Observe original Job and nested descendants before releasing it."""
        handle = self.original_handle
        state = _JOBOBJECT_BASIC_ACCOUNTING_INFORMATION()
        returned = _DWORD()
        if not _library().QueryInformationJobObject(handle, JOB_OBJECT_BASIC_ACCOUNTING_INFORMATION_CLASS,
                                                    ctypes.byref(state), ctypes.sizeof(state), ctypes.byref(returned)):
            raise WindowsJobError(ctypes.get_last_error(), "QueryInformationJobObject failed")
        if returned.value != ctypes.sizeof(state):
            raise WindowsJobError("Job Object accounting response is incomplete")
        return state.ActiveProcesses == 0

    def close(self):
        handle = self._handle
        if handle:
            if not _library().CloseHandle(handle):
                raise WindowsJobError(ctypes.get_last_error(), "CloseHandle for Job Object failed")
            self._handle = None


__all__ = ["WINDOWS_CREATE_SUSPENDED", "WindowsJob", "WindowsJobError"]
