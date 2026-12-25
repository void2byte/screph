from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import sqlite3
import threading

import pytest

from learning_data import ClassificationDraftStore, ImageClassDefinition, ImageSampleImport
from learning_data.detection_store import DetectionDraftStore
from learning_data.segmentation_store import SegmentationDraftStore
from project_core import ArtifactRecord


@pytest.fixture(params=[ClassificationDraftStore, DetectionDraftStore, SegmentationDraftStore])
def store_type(request):
    return request.param


def test_concurrent_draft_create_cannot_replace_another_creators_file(
    tmp_path, monkeypatch, store_type
):
    path = tmp_path / "shared#draft%.sqlite3"
    entered = threading.Event()
    release = threading.Event()
    original_connect = sqlite3.connect

    def blocked_connect(*args, **kwargs):
        if threading.current_thread() is not threading.main_thread():
            entered.set()
            assert release.wait(3)
        return original_connect(*args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", blocked_connect)

    def create_first():
        with store_type.create(path, draft_id="first", name="First") as store:
            return store.draft_id

    with ThreadPoolExecutor(max_workers=1) as executor:
        first = executor.submit(create_first)
        try:
            assert entered.wait(3)
            with pytest.raises(FileExistsError):
                with store_type.create(path, draft_id="second", name="Second"):
                    pass
        finally:
            release.set()
        assert first.result(timeout=3) == "first"
    with store_type.open(path) as store:
        assert store.draft_id == "first"


def test_failed_import_inside_atomic_write_rolls_back_only_that_command(tmp_path, store_type):
    sample = ImageSampleImport(
        sample_id="sample:one",
        artifact=ArtifactRecord(
            artifact_ref="datasets/draft/media/one.png",
            content_sha256="sha256:" + "a" * 64,
            size_bytes=1,
            media_type="image/png",
            file_ext="png",
            created_at="2026-09-08T23:00:00Z",
            producer="test.learning_import",
        ),
        width=1, height=1, original_name="one.png",
        source_kind="file", source_ref="file:one",
    )
    with store_type.create(tmp_path / "draft.sqlite3", draft_id="draft", name="Draft") as store:
        revision = store.add_samples([sample], expected_revision=store.revision)
        with store.atomic_write():
            revision = store.add_classes(
                [ImageClassDefinition("keep", "Keep", "#112233")],
                expected_revision=revision,
            )
            with pytest.raises(RuntimeError, match="already exists"):
                store.import_batch(
                    classes=[ImageClassDefinition("rollback", "Rollback", "#445566")],
                    samples=[sample], expected_revision=revision,
                )
        assert [item.class_id for item in store.list_classes()] == ["keep"]
        assert store.revision == revision
        assert len(store.list_samples()) == 1


def test_interrupted_atomic_write_rolls_back_and_allows_next_command(tmp_path, store_type):
    path = tmp_path / "draft.sqlite3"
    with store_type.create(path, draft_id="draft", name="Draft") as store:
        revision = store.revision
        definition = ImageClassDefinition("class:one", "One", "#112233")
        with pytest.raises(KeyboardInterrupt):
            with store.atomic_write():
                store.add_classes([definition], expected_revision=revision)
                raise KeyboardInterrupt()
        assert store.revision == revision
        assert store.list_classes() == ()
        store.add_classes([definition], expected_revision=revision)
    with store_type.open(path) as reopened:
        assert reopened.revision == revision + 1
        assert [item.class_id for item in reopened.list_classes()] == ["class:one"]
