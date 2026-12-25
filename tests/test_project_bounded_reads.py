"""Bounded project reads allocate for the file and reject size races."""
from pathlib import Path

import pytest

from screen_selector.selector.persistence.agent_documents.io import (
    AgentDocumentAdapterError, _read_bounded_regular,
)
from screen_selector.selector.persistence.cv_code_delivery import (
    CVProjectDeliveryError, _read,
)


@pytest.fixture(params=["agent_documents", "cv_delivery"])
def reader(request):
    if request.param == "agent_documents":
        return (lambda path, limit: _read_bounded_regular(
            path, limit=limit, label="test resource")), AgentDocumentAdapterError
    return _read, CVProjectDeliveryError


def _observe_read(monkeypatch, path, *, before=None, after=None):
    original_open = Path.open
    sizes = []

    class ObservedFile:
        def __init__(self, stream):
            self.stream = stream

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return self.stream.__exit__(*args)

        def fileno(self):
            return self.stream.fileno()

        def read(self, size):
            sizes.append(size)
            if before:
                before(original_open)
            data = self.stream.read(size)
            if after:
                after(original_open)
            return data

    def observed_open(candidate, mode="r", *args, **kwargs):
        stream = original_open(candidate, mode, *args, **kwargs)
        return ObservedFile(stream) if candidate == path and mode == "rb" else stream

    monkeypatch.setattr(Path, "open", observed_open)
    return sizes


def test_read_uses_admitted_file_size_not_global_cap(reader, tmp_path, monkeypatch):
    read, _ = reader
    path = tmp_path / "source.bin"
    path.write_bytes(b"small source")
    sizes = _observe_read(monkeypatch, path)
    assert read(path, 64 * 1024 * 1024) == b"small source"
    assert sizes == [13]


@pytest.mark.parametrize("mutation", ["grow", "shrink"])
@pytest.mark.parametrize("timing", ["before", "after"])
def test_rejects_size_change_around_read(reader, tmp_path, monkeypatch, mutation, timing):
    read, error = reader
    path = tmp_path / "source.bin"
    path.write_bytes(b"original")

    def mutate(original_open):
        with original_open(path, "ab" if mutation == "grow" else "wb") as stream:
            stream.write(b"x")

    _observe_read(monkeypatch, path, **{timing: mutate})
    with pytest.raises(error, match="changed"):
        read(path, 1024)


def test_oversize_is_rejected_without_read(reader, tmp_path, monkeypatch):
    read, error = reader
    path = tmp_path / "source.bin"
    path.write_bytes(b"12345")
    sizes = _observe_read(monkeypatch, path)
    with pytest.raises(error, match="byte limit"):
        read(path, 4)
    assert sizes == []


def test_agent_expected_size_guard_is_preserved(tmp_path):
    path = tmp_path / "source.bin"
    path.write_bytes(b"12345")
    with pytest.raises(AgentDocumentAdapterError, match="size changed"):
        _read_bounded_regular(path, limit=100, label="source", expected_size=4)
