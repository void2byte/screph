"""Malformed snapshot JSONL rows cannot bypass the reader's memory bound."""

import io
from pathlib import Path

import pytest

from project_core import artifact_snapshot
from project_core.serialization import CanonicalJsonError


class ReadSpy(io.BytesIO):
    def __init__(self, payload):
        super().__init__(payload)
        self.read_sizes = []

    def __iter__(self):
        raise AssertionError("JSONL must not use unbounded line iteration")

    def readline(self, size=-1):
        assert size > 0, "Every JSONL read must have an explicit bound"
        self.read_sizes.append(size)
        return super().readline(size)


def _row(length):
    return b'"' + b"x" * (length - 2) + b'"'


@pytest.fixture
def reader(monkeypatch):
    limit = 16
    monkeypatch.setattr(artifact_snapshot, "MAX_CANONICAL_JSON_BYTES", limit)
    parsed_sizes = []
    original_parse = artifact_snapshot.parse_canonical_json_bytes

    def bounded_parse(payload, *, max_bytes):
        assert max_bytes == limit and len(payload) <= limit
        parsed_sizes.append(len(payload))
        return original_parse(payload, max_bytes=max_bytes)

    monkeypatch.setattr(artifact_snapshot, "parse_canonical_json_bytes", bounded_parse)

    def read(payload):
        stream = ReadSpy(payload)
        path = Path("synthetic.JSONL")
        original_open = Path.open
        monkeypatch.setattr(Path, "open", lambda self, *args, **kwargs:
                            stream if self == path else original_open(self, *args, **kwargs))
        return artifact_snapshot._iter_artifact_documents(path, "synthetic.JSONL"), stream, parsed_sizes

    return limit, read


def test_exact_maximum_row_accepts_lf_and_continues_with_bounded_reads(reader):
    limit, read = reader
    documents, stream, parsed_sizes = read(_row(limit) + b"\n{}\n")
    assert list(documents) == ["x" * (limit - 2), {}]
    assert parsed_sizes == [limit, 2]
    assert stream.read_sizes == [limit + 2] * 3


@pytest.mark.parametrize("extra,terminated", [(1, True), (2, True), (1_000, True), (1_000, False)])
def test_oversized_row_is_rejected_after_one_bounded_read_before_parsing(reader, extra, terminated):
    limit, read = reader
    documents, stream, parsed_sizes = read(_row(limit + extra) + (b"\n" if terminated else b""))
    with pytest.raises(artifact_snapshot.ArtifactSnapshotError, match="canonical limit"):
        list(documents)
    assert parsed_sizes == []
    assert stream.read_sizes == [limit + 2]


@pytest.mark.parametrize("payload", [_row(16), b"\n"])
def test_unterminated_maximum_or_empty_row_remains_invalid(reader, payload):
    limit, read = reader
    documents, stream, parsed_sizes = read(payload)
    with pytest.raises(artifact_snapshot.ArtifactSnapshotError, match="invalid row"):
        list(documents)
    assert parsed_sizes == []
    assert stream.read_sizes == [limit + 2]


def test_bounded_reader_preserves_canonical_byte_validation(reader):
    _limit, read = reader
    documents, _stream, parsed_sizes = read(b'{"b":1,"a":2}\n')
    with pytest.raises(CanonicalJsonError):
        list(documents)
    assert parsed_sizes == [13]
