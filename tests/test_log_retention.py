from pathlib import Path

import pytest

from utils import log_retention as module


def test_log_hash_is_bounded_when_another_process_keeps_appending(monkeypatch, tmp_path):
    path = tmp_path / "log.txt.1"
    path.write_bytes(b"abc")
    original_open = Path.open
    read_sizes = []
    class GrowingReader:
        def __init__(self):
            self.stream = original_open(path, "rb")
        def fileno(self):
            return self.stream.fileno()
        def read(self, size):
            read_sizes.append(size)
            assert len(read_sizes) <= 2, "Unbounded EOF loop"
            chunk = self.stream.read(size)
            with original_open(path, "ab") as writer:
                writer.write(b"grow")
            return chunk
        def __enter__(self):
            return self
        def __exit__(self, *_exc):
            self.stream.close()
    monkeypatch.setattr(Path, "open", lambda self, *args, **kwargs: GrowingReader()
                        if self == path and args == ("rb",) else original_open(self, *args, **kwargs))
    with pytest.raises(module.LogStoreChangedError, match="grew"):
        module._file_generation(path, root=tmp_path)
    assert sum(read_sizes) <= 5


@pytest.mark.parametrize("options", [{"now": float("nan")}, {"ttl_seconds": float("inf")}, {"ttl_seconds": -1}])
def test_log_cleanup_rejects_invalid_time_limits(tmp_path, options):
    with pytest.raises(ValueError, match="finite"):
        module.preview_rotated_log_prune(tmp_path, max_files=0, **options)
