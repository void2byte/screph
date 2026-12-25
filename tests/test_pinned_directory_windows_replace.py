"""Windows transient sharing failures must preserve atomic publication."""
import os

import pytest

from project_core import safe_fs


pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows sharing semantics")


def _denied(code):
    error = PermissionError("injected sharing failure")
    error.winerror = code
    return error


@pytest.mark.parametrize("code", [5, 32])
def test_replace_retries_transient_sharing_failure(tmp_path, monkeypatch, code):
    (tmp_path / "stage").write_bytes(b"new")
    (tmp_path / "head").write_bytes(b"old")
    original = os.replace
    attempts = []

    def replace(source, target):
        attempts.append((source, target))
        if len(attempts) == 1:
            assert (tmp_path / "head").read_bytes() == b"old"
            raise _denied(code)
        return original(source, target)

    monkeypatch.setattr(os, "replace", replace)
    with safe_fs.PinnedDirectory(tmp_path) as directory:
        directory.replace_from(directory, "stage", "head")
    assert len(attempts) == 2
    assert (tmp_path / "head").read_bytes() == b"new"
    assert not (tmp_path / "stage").exists()


def test_replace_permanent_denial_is_bounded_and_preserves_files(tmp_path, monkeypatch):
    (tmp_path / "stage").write_bytes(b"new")
    (tmp_path / "head").write_bytes(b"old")
    attempts = []

    def replace(*args):
        attempts.append(args)
        raise _denied(5)

    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(safe_fs.time, "sleep", lambda _: None)
    with safe_fs.PinnedDirectory(tmp_path) as directory:
        with pytest.raises(PermissionError):
            directory.replace_from(directory, "stage", "head")
    assert len(attempts) == 11
    assert (tmp_path / "head").read_bytes() == b"old"
    assert (tmp_path / "stage").read_bytes() == b"new"


def test_replace_does_not_retry_after_destination_changed(tmp_path, monkeypatch):
    (tmp_path / "stage").write_bytes(b"new")
    (tmp_path / "head").write_bytes(b"old")
    attempts = []

    def replace(*args):
        attempts.append(args)
        raise _denied(32)

    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(safe_fs.time, "sleep", lambda _: (tmp_path / "head").write_bytes(b"foreign"))
    with safe_fs.PinnedDirectory(tmp_path) as directory:
        with pytest.raises(safe_fs.PinnedDirectoryError, match="file changed"):
            directory.replace_from(directory, "stage", "head")
    assert len(attempts) == 1
    assert (tmp_path / "head").read_bytes() == b"foreign"
    assert (tmp_path / "stage").read_bytes() == b"new"
