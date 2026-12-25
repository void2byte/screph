import os
import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QApplication

from screen_selector.capture.domain.frame_manager import FrameManager
from screen_selector.capture.application.temporal_source_service import CaptureTemporalSourceService
from screen_selector.capture.application.temporal_reader import TemporalReadSpec

_APP = QApplication.instance() or QApplication([])


def test_frame_manager_keeps_metadata_aligned_after_delete():
    manager = FrameManager()
    frame = QPixmap(2, 2)
    manager.add_frame(frame, metadata={"target": "first"})
    manager.add_frame(frame, metadata={"target": "second"})

    assert manager.get_frame_metadata(1) == {"target": "second"}

    assert manager.delete_frame_ranges([(0, 0)]) == 1
    assert manager.get_frame_metadata(0) == {"target": "second"}


def test_frame_manager_clears_metadata_with_frames():
    manager = FrameManager()
    manager.add_frame(QPixmap(2, 2), metadata={"target": "only"})

    manager.clear_frames()

    assert manager.get_current_frame_metadata() == {}


def _noise_frame(value: int) -> QPixmap:
    rgb = np.random.default_rng(value).integers(0, 256, (450, 450, 3), dtype=np.uint8)
    rgb[0, 0] = value
    return QPixmap.fromImage(QImage(rgb.data, 450, 450, 450 * 3, QImage.Format_RGB888).copy())


def _read_snapshot(service, snapshot):
    reader = service.create_reader(snapshot)
    reader.open(TemporalReadSpec(snapshot, reader.implementation_id))
    try:
        return reader.read_next()
    finally:
        reader.close("test_complete")


def test_disk_retention_preserves_frame_identity_after_memory_eviction(tmp_path):
    manager = FrameManager()
    manager.configure_storage(memory_limit_mb=1, output_dir=tmp_path, compression_level=0)
    service = CaptureTemporalSourceService(manager)
    manager.add_frame(_noise_frame(11), metadata={"sample": 11})
    snapshot = service.freeze_range(0, 0)
    manager.flush_storage()
    manager.add_frame(_noise_frame(22), metadata={"sample": 22})
    manager.flush_storage()
    assert manager.get_frame_count() == 2
    assert len(manager.frame_timestamps) == 2
    assert manager.get_frame_metadata(0) == {"sample": 11}
    packet = _read_snapshot(service, snapshot)
    assert packet.gap is None
    assert packet.image[0, 0].tolist() == [11, 11, 11]
    manager.clear_frames()
    manager.add_frame(_noise_frame(33))
    assert _read_snapshot(service, snapshot).gap is not None
    manager.flush_storage()


@pytest.mark.parametrize("mutation", ["replace", "delete"])
def test_captured_snapshot_does_not_alias_replaced_or_edited_frames(mutation):
    manager = FrameManager()
    manager.add_frame(_noise_frame(11))
    manager.add_frame(_noise_frame(22))
    service = CaptureTemporalSourceService(manager)
    snapshot = service.freeze_range(0, 0)
    if mutation == "replace":
        manager.set_frames_from_list([_noise_frame(33)])
    else:
        manager.delete_frame_ranges([(0, 0)])
    assert manager.timeline_revision > snapshot.timeline_revision
    assert _read_snapshot(service, snapshot).gap is not None


def test_empty_frame_does_not_create_a_storage_entry():
    manager = FrameManager()
    manager.configure_storage(memory_limit_mb=1, compression_level=0)
    manager.add_frame(_noise_frame(11), metadata={"sample": 11})
    with pytest.raises(ValueError, match="empty capture frame"):
        manager.add_frame(QPixmap(), metadata={"sample": "invalid"})
    assert manager.get_frame_count() == 1
    assert len(manager.frame_timestamps) == 1
    assert manager.get_frame_metadata(0) == {"sample": 11}
    assert manager.get_frame(0).toImage().pixelColor(0, 0).red() == 11


def _solid_frame(value):
    from PySide6.QtGui import QColor

    frame = QPixmap(3, 2)
    frame.fill(QColor(value, value, value))
    return frame


def test_storage_budget_changes_preserve_existing_frames_and_order():
    manager = FrameManager()
    original = _solid_frame(11)
    manager.add_frame(original, metadata={"sample": 11})
    original.fill()  # Caller mutation must not change a retained capture.
    manager.configure_storage(memory_limit_mb=10)
    manager.add_frame(_solid_frame(22), metadata={"sample": 22})
    assert [manager.get_frame(i).toImage().pixelColor(0, 0).red() for i in range(2)] == [11, 22]
    manager.configure_storage(memory_limit_mb=16)
    manager.add_frame(_solid_frame(33), metadata={"sample": 33})
    assert [manager.get_frame(i).toImage().pixelColor(0, 0).red() for i in range(3)] == [11, 22, 33]
    assert [manager.get_frame_metadata(i)["sample"] for i in range(3)] == [11, 22, 33]
    assert manager.delete_frame_ranges([(1, 1)]) == 1
    assert [manager.get_frame(i).toImage().pixelColor(0, 0).red() for i in range(2)] == [11, 33]


def test_replacing_frames_then_recording_compressed_frame_keeps_alignment():
    manager = FrameManager()
    manager.configure_storage(memory_limit_mb=10)
    manager.add_frame(_solid_frame(11))
    manager.set_frames_from_list([_solid_frame(22)])
    manager.add_frame(_solid_frame(33))
    assert manager.get_frame_count() == 2
    assert [manager.get_frame(i).toImage().pixelColor(0, 0).red() for i in range(2)] == [22, 33]


def test_delete_range_outside_capture_does_not_remove_last_frame():
    manager = FrameManager()
    manager.set_frames_from_list([_solid_frame(11), _solid_frame(22)])
    before = manager.timeline_revision
    assert manager.delete_frame_ranges([(5, 9), (11, 20)]) == 0
    assert manager.timeline_revision == before
    assert manager.get_frame_count() == 2
    assert manager.get_frame(1).toImage().pixelColor(0, 0).red() == 22


def test_folder_start_offset_without_explicit_count_uses_remaining_frames(tmp_path):
    from screen_selector.capture.domain.external_sources import MediaSourceSpec

    for value in (11, 22, 33):
        assert _solid_frame(value).save(str(tmp_path / f"{value}.png"))
    manager = FrameManager()
    spec = MediaSourceSpec(kind="image_folder", path=str(tmp_path), source_start_frame=1)
    assert manager.set_external_media_sources([spec], 1, False, 0.8)
    assert manager.get_frame_count() == 2
    assert manager.get_frame(0).toImage().pixelColor(0, 0).red() == 22
    assert manager.get_frame(1).toImage().pixelColor(0, 0).red() == 33
