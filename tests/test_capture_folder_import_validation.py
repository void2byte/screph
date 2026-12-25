from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtGui import QColor, QImage

from screen_selector.capture.application import media_import
from screen_selector.capture.application.media_import import import_media_sources
from screen_selector.capture.domain.external_sources import (
    SOURCE_KIND_IMAGE_FOLDER,
    SOURCE_STATUS_ERROR,
    SOURCE_STATUS_WARNING,
    MediaSourceSpec,
    MediaSourceValidationCancelled,
    validate_media_source_spec,
)
from screen_selector.capture.domain.frame_manager import FrameManager


def _write_image(path: Path, color: str) -> None:
    image = QImage(8, 8, QImage.Format.Format_RGB32)
    image.fill(QColor(color))
    assert image.save(str(path))


def test_import_uses_only_readable_folder_frames_and_frame_manager_reads_each(
    tmp_path, qapp,
):
    _write_image(tmp_path / "frame_02.png", "blue")
    (tmp_path / "frame_01.png").write_bytes(b"not an image")
    _write_image(tmp_path / "frame_03.png", "green")
    spec = MediaSourceSpec(kind=SOURCE_KIND_IMAGE_FOLDER, path=str(tmp_path))

    result = import_media_sources(
        job_id=1,
        operation="replace",
        specs=[spec],
        backend="auto",
        success_message="ok",
        status_callback=lambda _message: None,
    )

    assert result.success
    imported = result.specs[0]
    assert [Path(path).name for path in imported.resolved_frame_paths] == [
        "frame_02.png",
        "frame_03.png",
    ]
    assert imported.frame_count == 2

    manager = FrameManager()
    try:
        assert manager.set_external_media_sources([imported], 32, True, 0.8)
        assert manager.get_frame_count() == 2
        assert all(manager.get_frame(index) is not None for index in range(2))
    finally:
        manager.clear_external_source()


@pytest.mark.parametrize("invalid_kind", ["missing", "corrupt"])
def test_frozen_folder_sequence_preserves_order_and_rejects_invalid_frame(tmp_path, invalid_kind):
    first = tmp_path / "first.png"
    second = tmp_path / "second.png"
    third = tmp_path / "third.png"
    _write_image(first, "red")
    _write_image(second, "blue")
    _write_image(third, "green")
    frozen = MediaSourceSpec(
        kind=SOURCE_KIND_IMAGE_FOLDER,
        path=str(tmp_path),
        asset_id="asset:frozen",
        asset_revision_id="revision:frozen",
        clip_id="clip:frozen",
        source_start_frame=1,
        segment_frame_count=2,
        resolved_frame_paths=(str(second), str(first), str(third)),
    )

    validation = validate_media_source_spec(frozen)
    assert validation.status not in {SOURCE_STATUS_ERROR, SOURCE_STATUS_WARNING}
    assert validation.resolved_frame_paths == (str(second), str(first), str(third))
    imported = import_media_sources(
        job_id=3,
        operation="replace",
        specs=[frozen],
        backend="auto",
        success_message="ok",
        status_callback=lambda _message: None,
    )
    assert imported.success
    assert imported.specs[0].resolved_frame_paths == frozen.resolved_frame_paths
    assert imported.specs[0].asset_id == frozen.asset_id
    assert imported.specs[0].asset_revision_id == frozen.asset_revision_id
    assert imported.specs[0].clip_id == frozen.clip_id
    assert imported.specs[0].source_start_frame == frozen.source_start_frame
    assert imported.specs[0].segment_frame_count == frozen.segment_frame_count

    missing = tmp_path / "missing.png"
    if invalid_kind == "corrupt":
        missing.write_bytes(b"not an image")
    invalid = MediaSourceSpec(
        kind=SOURCE_KIND_IMAGE_FOLDER,
        path=str(tmp_path),
        resolved_frame_paths=(str(second), str(missing)),
    )
    invalid_validation = validate_media_source_spec(invalid)
    assert invalid_validation.status == SOURCE_STATUS_ERROR
    assert invalid_validation.resolved_frame_paths == (str(second), str(missing))
    rejected = import_media_sources(
        job_id=4,
        operation="replace",
        specs=[invalid],
        backend="auto",
        success_message="ok",
        status_callback=lambda _message: None,
    )
    assert rejected.success is False
    assert "замороженная" in rejected.error_message.lower()


def test_folder_validation_cancellation_stops_scan(tmp_path):
    for index in range(20):
        (tmp_path / f"{index:02d}.txt").write_text("ignored", encoding="utf-8")
    checks = 0

    def cancelled() -> bool:
        nonlocal checks
        checks += 1
        return checks >= 3

    spec = MediaSourceSpec(kind=SOURCE_KIND_IMAGE_FOLDER, path=str(tmp_path))
    with pytest.raises(MediaSourceValidationCancelled):
        validate_media_source_spec(spec, cancelled=cancelled)
    assert checks == 3


def test_import_reports_validation_cancellation_without_worker_error(monkeypatch, tmp_path):
    for index in range(8):
        _write_image(tmp_path / f"frame_{index:02d}.png", "red")
    calls = 0

    def interrupted() -> bool:
        nonlocal calls
        calls += 1
        return calls >= 4

    monkeypatch.setattr(media_import, "_current_thread_interrupted", interrupted)
    monkeypatch.setattr(
        media_import,
        "_load_first_frame",
        lambda *_args, **_kwargs: pytest.fail("cancelled import decoded first frame"),
    )
    spec = MediaSourceSpec(kind=SOURCE_KIND_IMAGE_FOLDER, path=str(tmp_path))
    result = import_media_sources(
        job_id=5,
        operation="replace",
        specs=[spec],
        backend="auto",
        success_message="ok",
        status_callback=lambda _message: None,
    )

    assert result.success is False
    assert result.error_message == "Импорт источников отменён"
    assert calls >= 4
