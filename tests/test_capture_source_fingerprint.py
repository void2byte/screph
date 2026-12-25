from __future__ import annotations

import pytest
import os
from contextlib import contextmanager
from pathlib import Path

from screen_selector.capture.application.temporal_source_service import (
    CaptureSourceFrameResolver,
    RegisteredTemporalSource,
    SourceFingerprintJob,
    SourceRevisionMismatchError,
    relink_registered_source,
)
from screen_selector.capture.domain.external_sources import (
    SOURCE_KIND_IMAGE_FOLDER,
    SOURCE_KIND_VIDEO_FILE,
    MediaSourceSpec,
)
from screen_selector.capture.domain.source_fingerprint import fingerprint_file
from screen_selector.capture.domain.source_fingerprint import FingerprintCancelledError
from screen_selector.capture.domain.source_fingerprint import fingerprint_folder_members
from screen_selector.capture.domain.source_fingerprint import SourceChangedDuringFingerprintError
from screen_selector.capture.application.source_fingerprint_controller import SourceFingerprintController
from screen_selector.capture.domain.temporal_identity import SourceFrameRef


def test_verified_relink_preserves_asset_revision(tmp_path):
    original = tmp_path / "original.bin"
    moved = tmp_path / "moved.bin"
    original.write_bytes(b"same-content")
    moved.write_bytes(b"same-content")
    spec = MediaSourceSpec(kind=SOURCE_KIND_VIDEO_FILE, path=str(original))
    registered = RegisteredTemporalSource(spec, fingerprint_file(original))

    relinked = relink_registered_source(registered, moved)

    assert relinked.spec.path == str(moved)
    assert relinked.spec.asset_id == spec.asset_id
    assert relinked.spec.asset_revision_id == spec.asset_revision_id


def test_relink_rejects_changed_content(tmp_path):
    original = tmp_path / "original.bin"
    changed = tmp_path / "changed.bin"
    original.write_bytes(b"original")
    changed.write_bytes(b"changed")
    spec = MediaSourceSpec(kind=SOURCE_KIND_VIDEO_FILE, path=str(original))

    with pytest.raises(SourceRevisionMismatchError, match="source_content_mismatch"):
        relink_registered_source(
            RegisteredTemporalSource(spec, fingerprint_file(original)),
            changed,
        )


def test_relink_rejects_metadata_only_verification(tmp_path):
    from screen_selector.capture.domain.source_fingerprint import SourceVerificationLevel

    path = tmp_path / "source.bin"
    path.write_bytes(b"content")
    source = RegisteredTemporalSource(
        MediaSourceSpec(kind=SOURCE_KIND_VIDEO_FILE, path=str(path)),
        fingerprint_file(path, verification_level=SourceVerificationLevel.METADATA),
    )
    with pytest.raises(ValueError, match="content_sha256"):
        relink_registered_source(source, path)


def test_folder_relink_preserves_frozen_order_and_refreshes_persisted_fingerprint(tmp_path):
    original, moved = tmp_path / "original", tmp_path / "moved"
    original.mkdir()
    moved.mkdir()
    for root in (original, moved):
        (root / "2.png").write_bytes(b"two")
        (root / "1.png").write_bytes(b"one")
    spec = MediaSourceSpec(
        kind=SOURCE_KIND_IMAGE_FOLDER, path=str(original),
        resolved_frame_paths=(str(original / "2.png"), str(original / "1.png")),
    )
    enriched = SourceFingerprintJob(spec).run()
    registered = RegisteredTemporalSource.from_spec(enriched)
    relinked = relink_registered_source(registered, moved)
    assert relinked.spec.resolved_frame_paths == (str(moved / "2.png"), str(moved / "1.png"))
    assert relinked.spec.asset_revision_id == spec.asset_revision_id
    assert RegisteredTemporalSource.from_spec(relinked.spec).fingerprint == relinked.fingerprint
    (moved / "1.png").write_bytes(b"changed")
    with pytest.raises(SourceRevisionMismatchError, match="source_content_mismatch"):
        relink_registered_source(registered, moved)


def test_resolver_uses_frozen_folder_member_order(tmp_path):
    first = tmp_path / "10.png"
    second = tmp_path / "2.png"
    first.write_bytes(b"first")
    second.write_bytes(b"second")
    spec = MediaSourceSpec(
        kind=SOURCE_KIND_IMAGE_FOLDER,
        path=str(tmp_path),
        resolved_frame_paths=(str(first), str(second)),
    )
    resolver = CaptureSourceFrameResolver((RegisteredTemporalSource(spec),))

    resolved = resolver.resolve(
        SourceFrameRef(spec.asset_id, spec.asset_revision_id, source_frame_ordinal=1)
    )

    assert resolved.path == second


def test_resolver_rejects_revision_mismatch(tmp_path):
    spec = MediaSourceSpec(kind=SOURCE_KIND_VIDEO_FILE, path=str(tmp_path / "x.avi"))
    resolver = CaptureSourceFrameResolver((RegisteredTemporalSource(spec),))

    with pytest.raises(SourceRevisionMismatchError):
        resolver.resolve(SourceFrameRef(spec.asset_id, "wrong", source_frame_ordinal=0))


def test_fingerprint_job_populates_persistable_source_fields(tmp_path):
    path = tmp_path / "source.bin"
    path.write_bytes(b"fingerprinted")
    spec = MediaSourceSpec(kind=SOURCE_KIND_VIDEO_FILE, path=str(path))

    enriched = SourceFingerprintJob(spec).run()
    restored = RegisteredTemporalSource.from_spec(enriched)

    assert enriched.fingerprint_algorithm == "sha256"
    assert restored.fingerprint is not None
    assert restored.fingerprint.digest == enriched.fingerprint_digest


def test_fingerprint_job_honors_cancellation_before_read(tmp_path):
    path = tmp_path / "source.bin"
    path.write_bytes(b"fingerprinted")
    job = SourceFingerprintJob(
        MediaSourceSpec(kind=SOURCE_KIND_VIDEO_FILE, path=str(path))
    )
    job.cancel()

    with pytest.raises(FingerprintCancelledError):
        job.run()


def test_folder_member_aggregate_is_order_independent_and_detects_change(tmp_path):
    first = tmp_path / "a.bin"
    second = tmp_path / "b.bin"
    first.write_bytes(b"first")
    second.write_bytes(b"second")

    initial = fingerprint_folder_members([second, first], root=tmp_path)
    reordered = fingerprint_folder_members([first, second], root=tmp_path)
    second.write_bytes(b"changed")
    changed = fingerprint_folder_members([first, second], root=tmp_path)

    assert initial.algorithm == "folder_members_sha256_v1"
    assert initial.digest == reordered.digest
    assert changed.digest != initial.digest


def test_fingerprint_controller_runs_job_off_ui_thread_with_progress(qtbot, tmp_path):
    member = tmp_path / "frame.bin"
    member.write_bytes(b"x" * 1024)
    spec = MediaSourceSpec(
        kind=SOURCE_KIND_IMAGE_FOLDER,
        path=str(tmp_path),
        resolved_frame_paths=(str(member),),
    )
    controller = SourceFingerprintController()
    progress = []
    controller.progress.connect(lambda done, total: progress.append((done, total)))

    with qtbot.waitSignal(controller.finished, timeout=5000) as completed:
        controller.start(spec)

    assert completed.args[0].fingerprint_algorithm == "folder_members_sha256_v1"
    assert progress[-1] == (1024, 1024)
    assert not controller.is_running


@pytest.mark.parametrize("mutation", ["grow", "rewrite"])
def test_file_changed_during_hash_is_not_verified(tmp_path, mutation):
    path = tmp_path / "source.bin"
    path.write_bytes(b"abcdefgh")
    previous_mtime = path.stat().st_mtime_ns
    changed = False

    def change_after_chunk(done, total):
        nonlocal changed
        if changed:
            return
        changed = True
        path.write_bytes(b"abcdefgh-extra" if mutation == "grow" else b"12345678")
        os.utime(path, ns=(previous_mtime, previous_mtime + 1_000_000_000))

    with pytest.raises(SourceChangedDuringFingerprintError):
        fingerprint_file(path, chunk_size=2, progress=change_after_chunk)


def test_file_replaced_after_read_is_not_verified(monkeypatch, tmp_path):
    path = tmp_path / "source.bin"
    replacement = tmp_path / "replacement.bin"
    path.write_bytes(b"original")
    replacement.write_bytes(b"replaced")
    original_open = Path.open

    @contextmanager
    def replace_after_close(target, *args, **kwargs):
        with original_open(target, *args, **kwargs) as stream:
            yield stream
        if target == path:
            os.replace(replacement, path)

    monkeypatch.setattr(Path, "open", replace_after_close)
    with pytest.raises(SourceChangedDuringFingerprintError):
        fingerprint_file(path)


def test_folder_rechecks_previously_hashed_member(tmp_path):
    first, second = tmp_path / "a.bin", tmp_path / "b.bin"
    first.write_bytes(b"first")
    second.write_bytes(b"second")

    def change_first_after_second(done, total):
        if done == total:
            first.write_bytes(b"first-changed")

    with pytest.raises(SourceChangedDuringFingerprintError):
        fingerprint_folder_members([first, second], root=tmp_path, progress=change_first_after_second)


def test_folder_fingerprint_rejects_duplicate_and_outside_members(tmp_path):
    path = tmp_path / "source.bin"
    path.write_bytes(b"source")
    with pytest.raises(ValueError, match="duplicate"):
        fingerprint_folder_members([path, path], root=tmp_path)
    with pytest.raises(ValueError, match="outside"):
        fingerprint_folder_members([path], root=tmp_path / "another-folder")


def test_fingerprint_completion_updates_shared_asset_without_reverting_clip_edits(tmp_path, qapp):
    from screen_selector.capture.domain.frame_manager import FrameManager

    path = tmp_path / "source.mp4"
    path.write_bytes(b"metadata-only-fixture; no decoder is used")
    spec = MediaSourceSpec(kind=SOURCE_KIND_VIDEO_FILE, path=str(path), frame_count=8)
    manager = FrameManager()
    assert manager.set_external_media_sources([spec], 1, False, 0.8)
    enriched = SourceFingerprintJob(spec).run()
    assert manager.delete_frame_ranges([(2, 3)]) == 2
    before = manager.get_timeline_media_source_specs()
    assert len(before) == 2
    manager.update_timeline_source_verification(enriched)
    after = manager.get_timeline_media_source_specs()
    assert [(s.clip_id, s.source_start_frame, s.segment_frame_count) for s in after] == [
        (s.clip_id, s.source_start_frame, s.segment_frame_count) for s in before
    ]
    assert all(s.fingerprint_digest == enriched.fingerprint_digest for s in after)


def test_fingerprint_controller_cancels_and_reports_large_progress_on_ui_thread(monkeypatch, qtbot):
    import threading

    entered = threading.Event()
    ui_thread = threading.get_ident()
    progress = []
    completed = []

    def run(job, report):
        assert threading.get_ident() != ui_thread
        report(2**33, 2**34)
        entered.set()
        assert job._cancelled.wait(2)
        raise FingerprintCancelledError("cancelled")

    monkeypatch.setattr(SourceFingerprintJob, "run", run)
    controller = SourceFingerprintController()
    controller.progress.connect(lambda done, total: progress.append((done, total, threading.get_ident())))
    controller.finished.connect(completed.append)
    source = MediaSourceSpec(kind=SOURCE_KIND_VIDEO_FILE, path="unused.bin")
    controller.start(source)
    try:
        assert entered.wait(1)
        with qtbot.waitSignal(controller.cancelled, timeout=3000):
            controller.cancel()
        assert progress == [(2**33, 2**34, ui_thread)]
        assert not completed
        assert not controller.is_running
    finally:
        controller.shutdown()


@pytest.mark.parametrize("close_mode", ["shutdown", "destroy"])
def test_fingerprint_controller_close_cancels_active_work_without_late_result(monkeypatch, qtbot, close_mode):
    import threading
    from PySide6.QtCore import QCoreApplication, QEvent
    from runtime.qt_jobs import _ACTIVE_JOBS

    entered, exited = threading.Event(), threading.Event()
    completed = []

    def run(job, report):
        entered.set()
        try:
            assert job._cancelled.wait(2)
            raise FingerprintCancelledError("closed")
        finally:
            exited.set()

    monkeypatch.setattr(SourceFingerprintJob, "run", run)
    controller = SourceFingerprintController()
    controller.finished.connect(completed.append)
    existing = set(_ACTIVE_JOBS)
    controller.start(MediaSourceSpec(kind=SOURCE_KIND_VIDEO_FILE, path="unused.bin"))
    assert entered.wait(1)
    if close_mode == "shutdown":
        controller.shutdown()
    else:
        controller.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert exited.wait(1)
    qtbot.waitUntil(lambda: _ACTIVE_JOBS <= existing, timeout=3000)
    assert not completed
