from __future__ import annotations

from screen_selector.capture.application.temporal_reader import (
    ImageSequenceTemporalFrameReader,
)
from screen_selector.capture.application.temporal_source_service import (
    CaptureTemporalSourceService,
)
from screen_selector.capture.domain.external_sources import (
    SOURCE_KIND_IMAGE_FOLDER,
    MediaSourceSpec,
)
from screen_selector.capture.domain.frame_manager import FrameManager
from screen_selector.capture.application.temporal_reader import (
    CapturedFrameTemporalReader,
    TemporalReadSpec,
    TimestampQuality,
)
from PySide6.QtGui import QPixmap


def test_capture_temporal_source_service_freezes_timeline_identity_and_reader(tmp_path):
    paths = []
    for index in range(3):
        path = tmp_path / f"frame_{index}.png"
        path.write_bytes(b"fixture")
        paths.append(str(path))
    spec = MediaSourceSpec(
        kind=SOURCE_KIND_IMAGE_FOLDER,
        path=str(tmp_path),
        frame_count=3,
        resolved_frame_paths=tuple(paths),
    )
    manager = FrameManager()
    assert manager.set_external_media_sources([spec], 16, False, 0.8)
    service = CaptureTemporalSourceService(manager)

    snapshot = service.freeze_range(1, 2)
    reader = service.create_reader(snapshot)

    assert snapshot.timeline_id == manager.timeline_id
    assert snapshot.timeline_revision == manager.timeline_revision
    assert [entry.source_frame_ref.source_frame_ordinal for entry in snapshot.entries] == [1, 2]
    assert [entry.timeline_placement.timeline_frame_index for entry in snapshot.entries] == [1, 2]
    assert isinstance(reader, ImageSequenceTemporalFrameReader)


def test_capture_temporal_source_service_rejects_invalid_range():
    service = CaptureTemporalSourceService(FrameManager())
    try:
        service.freeze_range(3, 1)
    except ValueError as exc:
        assert "start" in str(exc)
    else:
        raise AssertionError("Invalid temporal range was accepted.")


def test_capture_temporal_source_service_reads_captured_ram_frames(qtbot):
    manager = FrameManager()
    pixmap = QPixmap(6, 4)
    pixmap.fill()
    manager.add_frame(pixmap)
    manager.add_frame(pixmap)
    service = CaptureTemporalSourceService(manager)

    snapshot = service.freeze_range(0, 1)
    reader = service.create_reader(snapshot)
    reader.open(TemporalReadSpec(snapshot, reader.implementation_id))
    packet = reader.read_next()

    assert isinstance(reader, CapturedFrameTemporalReader)
    assert packet is not None and packet.has_image
    assert packet.timestamp_quality is TimestampQuality.CAPTURED_MONOTONIC
    assert snapshot.entries[0].source_frame_ref.asset_id.startswith("asset_")
    reader.close("completed")


def test_live_external_packet_carries_transient_source_generation(tmp_path):
    path = tmp_path / "frame.png"
    pixmap = QPixmap(6, 4)
    pixmap.fill()
    assert pixmap.save(str(path), "PNG")
    spec = MediaSourceSpec(
        kind=SOURCE_KIND_IMAGE_FOLDER,
        path=str(tmp_path),
        frame_count=1,
        resolved_frame_paths=(str(path),),
    )
    manager = FrameManager()
    assert manager.set_external_media_sources([spec], 16, False, 0.8)

    packet = CaptureTemporalSourceService(manager).build_live_packet(0, 0)

    assert packet.has_image
    assert packet.source_generation == manager.external_source_generation
    assert packet.source_frame_ref.to_dict().get("source_generation") is None
