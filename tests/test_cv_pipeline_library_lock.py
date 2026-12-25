from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from project_core.locking import AdvisoryFileLock
from screen_selector.cv.pipeline.artifact_repository import NamedPipelineRepository, NamedPipelineRepositoryError
from screen_selector.cv.pipeline.models import PipelineSpec


def test_competing_repository_writers_merge_the_latest_manifest(tmp_path, monkeypatch):
    first = NamedPipelineRepository(tmp_path)
    second = NamedPipelineRepository(tmp_path)
    entered, release = Event(), Event()
    original = first._write_entries

    def delayed_write(entries):
        entered.set()
        assert release.wait(5)
        original(entries)

    monkeypatch.setattr(first, "_write_entries", delayed_write)
    with ThreadPoolExecutor(2) as pool:
        write_first = pool.submit(first.save, "First", PipelineSpec())
        assert entered.wait(5)
        write_second = pool.submit(second.save, "Second", PipelineSpec())
        release.set()
        write_first.result(5)
        write_second.result(5)
    assert first.list_names() == ("First", "Second")


def test_busy_library_does_not_modify_manifest_and_releases_after_failure(tmp_path):
    repository = NamedPipelineRepository(tmp_path)
    repository.save("Keep", PipelineSpec())
    before = repository.manifest_path.read_bytes()
    with AdvisoryFileLock(tmp_path / "manifest.lock"):
        with pytest.raises(NamedPipelineRepositoryError, match="Retry"):
            repository.delete("Keep")
    assert repository.manifest_path.read_bytes() == before
    assert repository.delete("Keep")
