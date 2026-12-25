"""Per-worker resource limits for trusted programmable CV execution.

This module intentionally has no Screph or NumPy imports so the worker can
apply its memory limit before importing the numerical runtime.
"""

from __future__ import annotations

import os
import sys


class ProcessLimitError(RuntimeError):
    """The requested worker limit could not be installed."""


def apply_memory_limit(memory_limit_mb: int) -> object | None:
    """Apply a hard memory limit and return any handle that must stay alive."""

    if isinstance(memory_limit_mb, bool) or not isinstance(memory_limit_mb, int):
        raise ProcessLimitError("memory_limit_mb must be an integer")
    if not 64 <= memory_limit_mb <= 32_768:
        raise ProcessLimitError("memory_limit_mb must be in 64..32768")
    limit_bytes = memory_limit_mb * 1024 * 1024
    if sys.platform == "win32":
        return _apply_windows_job_limit(limit_bytes)
    return _apply_posix_address_space_limit(limit_bytes)


def _apply_posix_address_space_limit(limit_bytes: int) -> None:
    try:
        import resource

        current_soft, current_hard = resource.getrlimit(resource.RLIMIT_AS)
        hard = limit_bytes if current_hard == resource.RLIM_INFINITY else min(
            current_hard, limit_bytes
        )
        soft = min(limit_bytes, hard)
        resource.setrlimit(resource.RLIMIT_AS, (soft, hard))
    except Exception as exc:
        raise ProcessLimitError("address-space limit is unavailable") from exc
    return None


def _apply_windows_job_limit(limit_bytes: int) -> object:
    try:
        import ctypes
        from ctypes import wintypes

        job_object_extended_limit_information = 9
        job_object_limit_process_memory = 0x00000100
        job_object_limit_job_memory = 0x00000200
        job_object_limit_kill_on_job_close = 0x00002000
        process_set_quota = 0x0100
        process_terminate = 0x0001
        process_query_limited_information = 0x1000

        class IOCounters(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_ulonglong),
                ("WriteOperationCount", ctypes.c_ulonglong),
                ("OtherOperationCount", ctypes.c_ulonglong),
                ("ReadTransferCount", ctypes.c_ulonglong),
                ("WriteTransferCount", ctypes.c_ulonglong),
                ("OtherTransferCount", ctypes.c_ulonglong),
            ]

        class BasicLimitInformation(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_longlong),
                ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class ExtendedLimitInformation(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", BasicLimitInformation),
                ("IoInfo", IOCounters),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.SetInformationJobObject.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        kernel32.SetInformationJobObject.restype = wintypes.BOOL
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            raise OSError(ctypes.get_last_error(), "CreateJobObjectW failed")
        try:
            limits = ExtendedLimitInformation()
            limits.BasicLimitInformation.LimitFlags = (
                job_object_limit_process_memory
                | job_object_limit_job_memory
                | job_object_limit_kill_on_job_close
            )
            limits.ProcessMemoryLimit = limit_bytes
            limits.JobMemoryLimit = limit_bytes
            if not kernel32.SetInformationJobObject(
                job,
                job_object_extended_limit_information,
                ctypes.byref(limits),
                ctypes.sizeof(limits),
            ):
                raise OSError(
                    ctypes.get_last_error(), "SetInformationJobObject failed"
                )
            access = (
                process_set_quota
                | process_terminate
                | process_query_limited_information
            )
            process = kernel32.OpenProcess(access, False, os.getpid())
            if not process:
                raise OSError(ctypes.get_last_error(), "OpenProcess failed")
            try:
                if not kernel32.AssignProcessToJobObject(job, process):
                    raise OSError(
                        ctypes.get_last_error(), "AssignProcessToJobObject failed"
                    )
            finally:
                kernel32.CloseHandle(process)
        except Exception:
            kernel32.CloseHandle(job)
            raise
    except Exception as exc:
        raise ProcessLimitError("Windows worker memory limit is unavailable") from exc
    return _WindowsJobHandle(kernel32, job)


class _WindowsJobHandle:
    def __init__(self, kernel32: object, handle: object) -> None:
        self._kernel32 = kernel32
        self._handle = handle

    def close(self) -> None:
        handle = self._handle
        if handle:
            self._handle = None
            self._kernel32.CloseHandle(handle)

    def __del__(self) -> None:
        self.close()


__all__ = ["ProcessLimitError", "apply_memory_limit"]
