"""Recent history reads only the needed tail, preserving valid-record semantics."""

import json
from pathlib import Path
from threading import get_ident

from ai_agent.history import load_recent_history


def test_recent_history_skips_invalid_blank_and_non_object_tail_rows(tmp_path):
    history = tmp_path / "history.jsonl"
    history.write_bytes(b'{"id":1}\r\n\r\ninvalid\n{"id":2}\n[]\nnull\n{broken\n \n{"id":3}')
    assert load_recent_history(history, limit=2) == [{"id": 3}, {"id": 2}]
    assert load_recent_history(history, limit=20) == [{"id": 3}, {"id": 2}, {"id": 1}]
    assert load_recent_history(history, limit=0) == [{"id": 3}]
    assert load_recent_history(tmp_path / "missing") == []
    history.write_bytes(b"\n \r\n")
    assert load_recent_history(history) == []


def test_recent_history_reassembles_large_utf8_record_across_chunks(tmp_path):
    history = tmp_path / "history.jsonl"
    large = {"text": "Китай 中文 и русский\n" * 12_000}
    history.write_text(json.dumps({"id": 1}) + "\n" + json.dumps(large, ensure_ascii=False) + "\n",
                       encoding="utf-8")
    assert load_recent_history(history, limit=2) == [large, {"id": 1}]


def test_recent_history_io_and_json_decode_are_bounded_by_requested_tail(tmp_path, monkeypatch):
    history = tmp_path / "history.jsonl"
    history.write_bytes(b'{"old":"not needed"}\n' * 200_000 + b'{"id":1}\n{"id":2}\n')
    original_open = Path.open
    original_loads = json.loads
    read_sizes, decoded = [], []
    reader_thread = get_ident()

    class Reader:
        def __init__(self, stream):
            self.stream = stream

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return self.stream.__exit__(*args)

        def seek(self, *args):
            return self.stream.seek(*args)

        def read(self, size):
            assert 0 < size <= 64 * 1024
            data = self.stream.read(size)
            read_sizes.append(len(data))
            return data

    def tracked_open(path, *args, **kwargs):
        stream = original_open(path, *args, **kwargs)
        return Reader(stream) if path == history else stream

    def tracked_loads(text, *args, **kwargs):
        # Workers of earlier windows may decode their own documents meanwhile.
        if get_ident() == reader_thread:
            decoded.append(text)
        return original_loads(text, *args, **kwargs)

    monkeypatch.setattr(Path, "open", tracked_open)
    monkeypatch.setattr(json, "loads", tracked_loads)
    assert load_recent_history(history, limit=2) == [{"id": 2}, {"id": 1}]
    assert sum(read_sizes) <= 64 * 1024 < history.stat().st_size
    assert len(decoded) == 2
