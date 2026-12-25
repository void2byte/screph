"""The ML transport must observe the retained job before claiming tree release."""
from __future__ import annotations

import ctypes
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from screph_process import windows_job

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows Job ABI/native fixture")


@pytest.mark.parametrize("active", [0, 1, 3])
def test_job_population_uses_original_handle_and_exact_accounting(monkeypatch, active):
    job = windows_job.WindowsJob.__new__(windows_job.WindowsJob)
    job._handle = 71
    calls = []

    def query(handle, info_class, output, size, returned):
        calls.append((handle, info_class, size))
        state = ctypes.cast(output, ctypes.POINTER(windows_job._JOBOBJECT_BASIC_ACCOUNTING_INFORMATION)).contents
        state.ActiveProcesses = active
        ctypes.cast(returned, ctypes.POINTER(windows_job.wintypes.DWORD)).contents.value = size
        return True

    monkeypatch.setattr(windows_job, "_kernel32", SimpleNamespace(QueryInformationJobObject=query))
    assert job.is_empty() is (active == 0)
    assert calls == [(71, 1, 48)]


@pytest.mark.parametrize("failure", ["closed", "query", "short_response"])
def test_unproved_job_population_is_not_empty(monkeypatch, failure):
    job = windows_job.WindowsJob.__new__(windows_job.WindowsJob)
    job._handle = None if failure == "closed" else 71

    def query(*args):
        if failure == "closed":
            pytest.fail("NULL would query the calling process's job")
        return failure != "query"  # Leaves returned length zero.

    monkeypatch.setattr(windows_job, "_kernel32", SimpleNamespace(QueryInformationJobObject=query))
    with pytest.raises(windows_job.WindowsJobError):
        job.is_empty()


@pytest.mark.parametrize("descendant_outlives_root", [False, True])
def test_owned_native_job_population_before_and_after_child_exit(descendant_outlives_root):
    job = windows_job.WindowsJob()
    process = None
    try:
        assert job.is_empty() is True
        command = (
            "import subprocess,sys; subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)'])"
            if descendant_outlives_root else "import sys; sys.stdin.buffer.read()"
        )
        process = subprocess.Popen(
            [sys.executable, "-c", command],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=(subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
                           | windows_job.WINDOWS_CREATE_SUSPENDED),
        )
        job.assign_and_resume(int(process._handle), process.pid)
        if descendant_outlives_root:
            assert process.wait(timeout=5) == 0
        assert job.is_empty() is False
        job.terminate(1)
        assert process.wait(timeout=3) == (0 if descendant_outlives_root else 1)
        deadline = time.monotonic() + 2
        while not job.is_empty() and time.monotonic() < deadline:
            time.sleep(.005)
        assert job.is_empty() is True
    finally:
        try:
            job.terminate(1)
        finally:
            job.close()
            if process is not None:
                process.wait(timeout=3)
                if process.stdin is not None:
                    process.stdin.close()
    with pytest.raises(windows_job.WindowsJobError, match="closed"):
        job.is_empty()
