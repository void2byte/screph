from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
import pytest

from screen_selector.capture.application.temporal_reader import (
    CfrVideoTemporalFrameReader,
    FrameGapReason,
    ImageSequenceTemporalFrameReader,
    PyAvVideoTemporalFrameReader,
    ResolvedFrameSource,
    TemporalInputEntry,
    TemporalInputSnapshot,
    TemporalReadSpec,
    TimestampQuality,
)
from screen_selector.capture.domain.temporal_identity import SourceFrameRef


class _Resolver:
    def __init__(self, sources: dict[str, ResolvedFrameSource]) -> None:
        self.sources = sources

    def resolve(self, source_frame_ref: SourceFrameRef) -> ResolvedFrameSource:
        return self.sources[source_frame_ref.asset_id]


def _source_ref(asset_id: str, *, revision: str = "revision_test") -> SourceFrameRef:
    return SourceFrameRef(
        asset_id=asset_id,
        asset_revision_id=revision,
        source_frame_ordinal=0,
    )


def _read_spec(*refs: SourceFrameRef, color_space: str = "BGR") -> TemporalReadSpec:
    return TemporalReadSpec(
        input_snapshot=TemporalInputSnapshot(
            snapshot_id="snapshot_test",
            entries=tuple(
                TemporalInputEntry(sequence_number=index, source_frame_ref=ref)
                for index, ref in enumerate(refs)
            ),
        ),
        decode_implementation_id=ImageSequenceTemporalFrameReader.implementation_id,
        color_space=color_space,
    )


def test_image_sequence_reader_returns_one_packet_for_each_snapshot_entry(tmp_path):
    first_path = tmp_path / "first.png"
    second_path = tmp_path / "second.png"
    assert cv2.imwrite(str(first_path), np.full((4, 5, 3), (10, 20, 30), np.uint8))
    assert cv2.imwrite(str(second_path), np.full((4, 5, 3), (40, 50, 60), np.uint8))
    first_ref = _source_ref("asset_first")
    second_ref = _source_ref("asset_second")
    reader = ImageSequenceTemporalFrameReader(
        _Resolver(
            {
                first_ref.asset_id: ResolvedFrameSource(
                    first_path,
                    first_ref.asset_revision_id,
                ),
                second_ref.asset_id: ResolvedFrameSource(
                    second_path,
                    second_ref.asset_revision_id,
                ),
            }
        )
    )

    reader.open(_read_spec(first_ref, second_ref, color_space="RGB"))
    packets = [reader.read_next(), reader.read_next()]

    assert [packet.sequence_number for packet in packets if packet is not None] == [0, 1]
    assert all(packet is not None and packet.has_image for packet in packets)
    assert packets[0] is not None
    assert tuple(int(value) for value in packets[0].image[0, 0]) == (30, 20, 10)
    assert packets[0].color_space == "RGB"
    assert packets[0].timestamp_quality == TimestampQuality.UNAVAILABLE
    assert reader.read_next() is None
    reader.close("completed")


def test_image_sequence_reader_reports_missing_frame_without_skipping_sequence(tmp_path):
    valid_path = tmp_path / "valid.png"
    assert cv2.imwrite(str(valid_path), np.zeros((3, 3, 3), np.uint8))
    missing_ref = _source_ref("asset_missing")
    valid_ref = _source_ref("asset_valid")
    reader = ImageSequenceTemporalFrameReader(
        _Resolver(
            {
                missing_ref.asset_id: ResolvedFrameSource(
                    Path(tmp_path / "missing.png"),
                    missing_ref.asset_revision_id,
                ),
                valid_ref.asset_id: ResolvedFrameSource(
                    valid_path,
                    valid_ref.asset_revision_id,
                ),
            }
        )
    )

    reader.open(_read_spec(missing_ref, valid_ref))
    missing_packet = reader.read_next()
    valid_packet = reader.read_next()

    assert missing_packet is not None
    assert missing_packet.sequence_number == 0
    assert missing_packet.image is None
    assert missing_packet.gap is not None
    assert missing_packet.gap.reason == FrameGapReason.SOURCE_MEMBER_MISSING
    assert valid_packet is not None
    assert valid_packet.sequence_number == 1
    assert valid_packet.has_image is True


def test_image_sequence_reader_reports_revision_mismatch(tmp_path):
    image_path = tmp_path / "image.png"
    assert cv2.imwrite(str(image_path), np.zeros((3, 3, 3), np.uint8))
    source_ref = _source_ref("asset_changed", revision="expected_revision")
    reader = ImageSequenceTemporalFrameReader(
        _Resolver(
            {
                source_ref.asset_id: ResolvedFrameSource(
                    image_path,
                    "different_revision",
                )
            }
        )
    )

    reader.open(_read_spec(source_ref))
    packet = reader.read_next()

    assert packet is not None
    assert packet.gap is not None
    assert packet.gap.reason == FrameGapReason.SOURCE_REVISION_MISMATCH


def test_temporal_input_snapshot_rejects_non_contiguous_sequence():
    source_ref = _source_ref("asset_test")
    try:
        TemporalInputSnapshot(
            snapshot_id="snapshot_invalid",
            entries=(TemporalInputEntry(sequence_number=2, source_frame_ref=source_ref),),
        )
    except ValueError as exc:
        assert "contiguous" in str(exc)
    else:
        raise AssertionError("Snapshot accepted a non-contiguous input sequence.")


def test_cfr_video_reader_derives_explicit_timestamp(tmp_path):
    video_path = tmp_path / "clip.avi"
    writer = cv2.VideoWriter(
        str(video_path), cv2.VideoWriter_fourcc(*"MJPG"), 5.0, (8, 6)
    )
    assert writer.isOpened()
    writer.write(np.full((6, 8, 3), 20, np.uint8))
    writer.write(np.full((6, 8, 3), 80, np.uint8))
    writer.release()
    ref = SourceFrameRef("asset_video", "revision_video", source_frame_ordinal=1)
    reader = CfrVideoTemporalFrameReader(
        _Resolver(
            {
                ref.asset_id: ResolvedFrameSource(
                    video_path,
                    ref.asset_revision_id,
                    source_kind="video_file",
                    fps=5.0,
                    timestamp_quality=TimestampQuality.DERIVED_CFR,
                )
            }
        )
    )
    spec = TemporalReadSpec(
        input_snapshot=TemporalInputSnapshot(
            "snapshot_video", (TemporalInputEntry(0, ref),)
        ),
        decode_implementation_id=reader.implementation_id,
    )

    reader.open(spec)
    packet = reader.read_next()

    assert packet is not None and packet.has_image
    assert packet.timestamp_ns == 200_000_000
    assert packet.duration_ns == 200_000_000
    assert packet.timestamp_quality == TimestampQuality.DERIVED_CFR
    reader.close("completed")


def test_cfr_video_reader_blocks_unverified_fps(tmp_path):
    ref = SourceFrameRef("asset_video", "revision_video", source_frame_ordinal=0)
    reader = CfrVideoTemporalFrameReader(
        _Resolver(
            {
                ref.asset_id: ResolvedFrameSource(
                    tmp_path / "clip.avi",
                    ref.asset_revision_id,
                    source_kind="video_file",
                    fps=0.0,
                )
            }
        )
    )
    reader.open(
        TemporalReadSpec(
            TemporalInputSnapshot("snapshot_video", (TemporalInputEntry(0, ref),)),
            reader.implementation_id,
        )
    )

    packet = reader.read_next()

    assert packet is not None and packet.gap is not None
    assert packet.gap.reason == FrameGapReason.UNSUPPORTED_TIMESTAMP_QUALITY


def test_pyav_video_reader_preserves_exact_pts_and_order(tmp_path):
    import av

    video_path = tmp_path / "pts.mkv"
    container = av.open(str(video_path), mode="w")
    stream = container.add_stream("ffv1", rate=5)
    stream.width = 8
    stream.height = 6
    stream.pix_fmt = "bgr0"
    for value in (10, 80, 160):
        frame = av.VideoFrame.from_ndarray(
            np.full((6, 8, 3), value, np.uint8), format="bgr24"
        )
        for packet in stream.encode(frame):
            container.mux(packet)
    for packet in stream.encode():
        container.mux(packet)
    container.close()
    refs = tuple(
        SourceFrameRef("asset_pts", "revision_pts", source_frame_ordinal=index)
        for index in range(3)
    )
    reader = PyAvVideoTemporalFrameReader(
        _Resolver(
            {
                "asset_pts": ResolvedFrameSource(
                    video_path,
                    "revision_pts",
                    source_kind="video_file",
                )
            }
        )
    )
    snapshot = TemporalInputSnapshot(
        "snapshot_pts",
        tuple(TemporalInputEntry(index, ref) for index, ref in enumerate(refs)),
    )
    reader.open(TemporalReadSpec(snapshot, reader.implementation_id))

    packets = [reader.read_next(), reader.read_next(), reader.read_next()]

    assert all(packet is not None and packet.has_image for packet in packets)
    assert [packet.timestamp_quality for packet in packets] == [
        TimestampQuality.EXACT_PTS,
        TimestampQuality.EXACT_PTS,
        TimestampQuality.EXACT_PTS,
    ]
    assert [packet.timestamp_ns for packet in packets] == sorted(
        packet.timestamp_ns for packet in packets
    )
    assert packets[1].timestamp_ns > packets[0].timestamp_ns
    reader.close("completed")


def test_pyav_video_reader_reuses_decoded_frame_for_duplicate_ordinal(tmp_path):
    import av

    video_path = tmp_path / "duplicate_pts.mkv"
    container = av.open(str(video_path), mode="w")
    stream = container.add_stream("ffv1", rate=5)
    stream.width = 8
    stream.height = 6
    stream.pix_fmt = "bgr0"
    frame = av.VideoFrame.from_ndarray(
        np.full((6, 8, 3), 73, np.uint8), format="bgr24"
    )
    for packet in stream.encode(frame):
        container.mux(packet)
    for packet in stream.encode():
        container.mux(packet)
    container.close()

    ref = SourceFrameRef("asset_duplicate", "revision_duplicate", source_frame_ordinal=0)
    snapshot = TemporalInputSnapshot(
        "snapshot_duplicate",
        (TemporalInputEntry(0, ref), TemporalInputEntry(1, ref)),
    )
    reader = PyAvVideoTemporalFrameReader(
        _Resolver(
            {
                "asset_duplicate": ResolvedFrameSource(
                    video_path,
                    "revision_duplicate",
                    source_kind="video_file",
                )
            }
        )
    )
    reader.open(TemporalReadSpec(snapshot, reader.implementation_id))

    first = reader.read_next()
    repeated = reader.read_next()

    assert first is not None and first.has_image
    assert repeated is not None and repeated.has_image
    assert repeated.source_frame_ref == first.source_frame_ref
    assert repeated.timestamp_ns == first.timestamp_ns
    assert np.array_equal(repeated.image, first.image)
    reader.close("completed")


def test_cfr_reader_reports_gap_when_seek_does_not_establish_frame_identity(monkeypatch, tmp_path):
    class Capture:
        released = False
        def isOpened(self):
            return True
        def set(self, prop, value):
            return True
        def get(self, prop):
            return 0.0
        def read(self):
            raise AssertionError("No decoding at the wrong ordinal")
        def release(self):
            self.released = True
    capture = Capture()
    monkeypatch.setattr(cv2, "VideoCapture", lambda *args: capture)
    ref = SourceFrameRef("video", "revision", source_frame_ordinal=10)
    reader = CfrVideoTemporalFrameReader(_Resolver({
        ref.asset_id: ResolvedFrameSource(
            tmp_path / "clip.avi", ref.asset_revision_id, source_kind="video_file",
            fps=5.0, timestamp_quality=TimestampQuality.DERIVED_CFR,
        ),
    }))
    reader.open(TemporalReadSpec(
        TemporalInputSnapshot("snapshot", (TemporalInputEntry(0, ref),)), reader.implementation_id,
    ))
    packet = reader.read_next()
    assert packet.gap.reason is FrameGapReason.DECODE_FAILED
    assert packet.image is None and capture.released
    reader.close("completed")


def test_image_reader_opens_a_path_outside_the_ansi_code_page(tmp_path):
    folder = tmp_path / "кадры 画面"
    folder.mkdir()
    path = folder / "кадр.png"
    ok, encoded = cv2.imencode(".png", np.full((4, 5, 3), (10, 20, 30), np.uint8))
    assert ok
    path.write_bytes(encoded.tobytes())
    ref = _source_ref("asset_named")
    reader = ImageSequenceTemporalFrameReader(
        _Resolver({ref.asset_id: ResolvedFrameSource(path, ref.asset_revision_id)}))
    reader.open(_read_spec(ref))
    packet = reader.read_next()
    assert packet is not None and packet.has_image
    assert packet.image[0, 0].tolist() == [10, 20, 30]


def _write_video(path, codec, frames):
    """Every frame has its own shade and pattern; B-frames wherever the codec has them."""
    import av

    with av.open(str(path), mode="w") as container:
        stream = container.add_stream(codec, rate=30)
        stream.width, stream.height, stream.pix_fmt = 64, 48, "yuv420p"
        stream.gop_size = 15
        stream.codec_context.max_b_frames = 2
        stream.bit_rate = 2_000_000
        if codec == "libx264":
            stream.options = {"x264-params": "open-gop=1:bframes=2:keyint=15"}
        for index in range(frames):
            pixels = np.full((48, 64, 3), 20 + index * 37 % 200, np.uint8)
            pixels[:, index % 60:index % 60 + 4] = 255
            for packet in stream.encode(av.VideoFrame.from_ndarray(pixels, format="rgb24")):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)


def _read_video(path, timing, ordinals, *, exact, cancelled=None):
    refs = [SourceFrameRef("video", "revision", source_frame_ordinal=ordinal,
                           pts_ns=timing.pts_ns[ordinal] if exact else None) for ordinal in ordinals]
    reader = PyAvVideoTemporalFrameReader(
        _Resolver({"video": ResolvedFrameSource(path, "revision", source_kind="video_file")}), cancelled=cancelled)
    reader.open(TemporalReadSpec(TemporalInputSnapshot(
        "snapshot", tuple(TemporalInputEntry(index, ref) for index, ref in enumerate(refs))), reader.implementation_id))
    try:
        return [reader.read_next() for _ in refs]
    finally:
        reader.close("completed")


@pytest.mark.parametrize("name, codec", [
    ("clip.mp4", "mpeg4"), ("clip.mp4", "libx264"), ("clip.mkv", "libx264"), ("clip.ts", "mpeg2video")])
def test_a_known_pts_is_reached_from_its_keyframe_with_the_sequential_pixels(tmp_path, name, codec):
    from screen_selector.capture.application.media_timing_scan import scan_video_timing

    path = tmp_path / name
    _write_video(path, codec, 90)
    timing = scan_video_timing(path, expected_frames=90)
    count = timing.frame_count
    sequential = _read_video(path, timing, range(count), exact=False)
    assert all(packet.has_image for packet in sequential)
    for ordinal in (1, 14, 15, 16, 44, 45, 76, count - 2):
        steps = []
        found = _read_video(path, timing, (ordinal, ordinal + 1), exact=True,
                            cancelled=lambda: steps.append(1) and False)
        for packet, expected in zip(found, sequential[ordinal:ordinal + 2]):
            assert packet.has_image and packet.timestamp_ns == expected.timestamp_ns
            assert np.array_equal(packet.image, expected.image), (ordinal, packet.sequence_number)
        if name.endswith(".mp4"):
            assert len(steps) <= 2 * 15 + 4  # one group of pictures, not the 90-frame prefix


def test_a_video_read_stops_between_frames_when_it_is_cancelled(tmp_path):
    from screen_selector.capture.application.media_timing_scan import scan_video_timing

    path = tmp_path / "clip.mp4"
    _write_video(path, "mpeg4", 40)
    timing = scan_video_timing(path, expected_frames=40)
    steps = []
    packet, = _read_video(path, timing, (30,), exact=False, cancelled=lambda: steps.append(1) or len(steps) > 5)
    assert not packet.has_image and len(steps) == 6
