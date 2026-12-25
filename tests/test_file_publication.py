"""Atomic publication remains complete during Windows reader contention."""

import ctypes
from ctypes import wintypes
from contextlib import contextmanager
import json
import os
from threading import Event, Thread

import pytest

from utils import file_publication as publication


@contextmanager
def deny_delete_reader(path):
    """Use a real Windows reader which shares reads/writes but denies delete."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
        wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    create.restype = wintypes.HANDLE
    close = kernel.CloseHandle
    close.argtypes, close.restype = (wintypes.HANDLE,), wintypes.BOOL
    handle = create(str(path), 0x80000000, 0x1 | 0x2, None, 3, 0x80, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield
    finally:
        if not close(handle):
            raise ctypes.WinError(ctypes.get_last_error())


@pytest.mark.skipif(os.name != "nt", reason="Real Windows deny-delete sharing contract")
def test_atomic_overwrite_waits_for_windows_reader_and_publishes_same_staging(tmp_path, monkeypatch):
    target = tmp_path / "session_index.json"
    original = b'{"version": "old"}\n'
    target.write_bytes(original)
    reader_ready, denied, reader_closed = Event(), Event(), Event()
    errors, attempts, syncs = [], [], []

    def reader():
        try:
            with deny_delete_reader(target):
                reader_ready.set()
                if not denied.wait(3):
                    raise AssertionError("Publication did not attempt atomic replacement")
                Event().wait(0.1)  # Keep a real reader across multiple retries.
                assert target.read_bytes() == original
        except BaseException as error:
            errors.append(error)
            reader_ready.set()
        finally:
            reader_closed.set()

    thread = Thread(target=reader)
    thread.start()
    assert reader_ready.wait(3)
    real_replace, real_sync = publication.os.replace, publication.os.fsync

    def replace(staging, destination):
        attempts.append((staging, destination, staging.read_bytes()))
        try:
            real_replace(staging, destination)
        except PermissionError as error:
            assert error.winerror in {5, 32, 33}
            denied.set()
            raise

    def sync(descriptor):
        syncs.append(descriptor)
        real_sync(descriptor)

    monkeypatch.setattr(publication.os, "replace", replace)
    monkeypatch.setattr(publication.os, "fsync", sync)
    try:
        publication.write_json_atomic(target, {"version": "new"}, overwrite=True)
    finally:
        denied.set()
        thread.join(3)
    assert not thread.is_alive() and not errors
    assert len(attempts) >= 2
    assert len({(source, destination, payload) for source, destination, payload in attempts}) == 1
    assert len(syncs) == 1
    assert json.loads(target.read_text(encoding="utf-8")) == {"version": "new"}
    assert list(tmp_path.iterdir()) == [target]


@pytest.mark.skipif(os.name != "nt", reason="Real Windows deny-delete sharing contract")
def test_exhausted_windows_denial_preserves_target_and_cleans_staging(tmp_path, monkeypatch):
    target = tmp_path / "session_index.json"
    original = b'{"version": "old"}\n'
    target.write_bytes(original)
    delays, syncs = [], []
    real_sync = publication.os.fsync
    def sync(descriptor):
        syncs.append(descriptor)
        real_sync(descriptor)
    def delay(seconds):
        delays.append(seconds)
        assert target.read_bytes() == original
        staged = list(tmp_path.glob(".session_index.json.*.tmp"))
        assert len(staged) == 1
        assert json.loads(staged[0].read_text(encoding="utf-8")) == {"version": "new"}
    monkeypatch.setattr(publication, "sleep", delay)
    monkeypatch.setattr(publication.os, "fsync", sync)
    with deny_delete_reader(target), pytest.raises(PermissionError) as failure:
        publication.write_json_atomic(target, {"version": "new"}, overwrite=True)
    assert failure.value.winerror in {5, 32, 33}
    assert delays == [0.01, 0.02, 0.04, 0.08, 0.16, 0.32, 0.64]
    assert len(syncs) == 1
    assert target.read_bytes() == original
    assert list(tmp_path.iterdir()) == [target]


@pytest.mark.skipif(os.name != "nt", reason="Windows-specific retry error codes")
@pytest.mark.parametrize("winerror", [5, 32, 33])
def test_retryable_windows_denial_retries_only_exact_replace(tmp_path, monkeypatch, winerror):
    target = tmp_path / "state.json"
    target.write_text("old", encoding="utf-8")
    real_replace = publication.os.replace
    attempts, delays = [], []
    def replace(staging, destination):
        attempts.append((staging, destination, staging.read_bytes()))
        if len(attempts) == 1:
            error = PermissionError("Windows reader contention")
            error.winerror = winerror
            raise error
        real_replace(staging, destination)
    monkeypatch.setattr(publication.os, "replace", replace)
    monkeypatch.setattr(publication, "sleep", delays.append)
    publication.write_text_atomic(target, "new", overwrite=True)
    assert len(attempts) == 2 and attempts[0] == attempts[1]
    assert delays == [0.01]
    assert target.read_text(encoding="utf-8") == "new"
    assert list(tmp_path.iterdir()) == [target]


@pytest.mark.parametrize("winerror", [None, 2, 87])
def test_unrelated_permission_error_is_immediate_and_preserves_target(tmp_path, monkeypatch, winerror):
    target = tmp_path / "state.json"
    target.write_text("old", encoding="utf-8")
    error = PermissionError("permanent publication failure")
    if winerror is not None:
        error.winerror = winerror
    attempts = []
    def fail(*paths):
        attempts.append(paths)
        raise error
    def no_wait(_seconds):
        pytest.fail("An unrelated error must not be retried")
    monkeypatch.setattr(publication.os, "replace", fail)
    monkeypatch.setattr(publication, "sleep", no_wait)
    with pytest.raises(PermissionError) as failure:
        publication.write_text_atomic(target, "new", overwrite=True)
    assert failure.value is error and len(attempts) == 1
    assert target.read_text(encoding="utf-8") == "old"
    assert list(tmp_path.iterdir()) == [target]


def test_immutable_publication_does_not_overwrite_or_retry_existing_target(tmp_path, monkeypatch):
    target = tmp_path / "state.json"
    target.write_text("old", encoding="utf-8")
    def no_replace(*_paths):
        pytest.fail("Immutable publication must not replace an existing target")
    monkeypatch.setattr(publication.os, "replace", no_replace)
    with pytest.raises(FileExistsError):
        publication.write_text_atomic(target, "new")
    assert target.read_text(encoding="utf-8") == "old"
    assert list(tmp_path.iterdir()) == [target]
