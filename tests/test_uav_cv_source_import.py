from __future__ import annotations

import importlib
from pathlib import Path

import cv2
import numpy as np
import pytest

from screen_selector.cv.uav.domain.sources import UavInputBundle, UavSourceBundle


def _image_with_marker(*, marker: int = 255) -> np.ndarray:
    image = np.zeros((48, 64, 3), dtype=np.uint8)
    image[10:24, 18:42] = marker
    return image


def _write_png(path: Path, image: np.ndarray) -> None:
    ok = cv2.imwrite(str(path), image)
    assert ok, f"Failed to write PNG to {path}"


def _write_avi(path: Path, frames: list[np.ndarray], *, fps: float = 4.0) -> None:
    height, width = frames[0].shape[:2]
    writer = cv2.VideoWriter(
        str(path),
        cv2.VideoWriter_fourcc(*"MJPG"),
        fps,
        (width, height),
    )
    if not writer.isOpened():
        pytest.skip("OpenCV MJPG VideoWriter is not available in this environment.")
    try:
        for frame in frames:
            writer.write(frame)
    finally:
        writer.release()
    assert path.exists(), f"Failed to write AVI to {path}"


def _load_module(module_name: str):
    return importlib.import_module(module_name)


def _call_import_uav_image_file(module, image_path: Path):
    fn = getattr(module, "import_uav_image_file")
    try:
        return fn(image_path)
    except TypeError:
        return fn(str(image_path))


def _call_import_uav_frame_sequence(module, sequence_path: Path):
    fn = getattr(module, "import_uav_frame_sequence")
    try:
        return fn(sequence_path)
    except TypeError:
        return fn(str(sequence_path))


def _call_import_uav_video_file(module, video_path: Path, **kwargs):
    fn = getattr(module, "import_uav_video_file")
    try:
        return fn(video_path, **kwargs)
    except TypeError:
        return fn(str(video_path), **kwargs)


def _call_import_uav_source(module, spec: dict, *, return_result: bool = False):
    fn = getattr(module, "import_uav_source")
    return fn(spec, return_result=return_result)


def _diagnostic_code(item) -> str:
    if isinstance(item, dict):
        return str(item.get("code") or "")
    return str(getattr(item, "code", "") or "")


def test_import_uav_image_file_builds_bundle_with_stable_source_refs_and_hash(tmp_path):
    module = _load_module("screen_selector.cv.uav.sources.importer")
    image_path = tmp_path / "uav_frame.png"
    image = _image_with_marker()
    _write_png(image_path, image)

    bundle = _call_import_uav_image_file(module, image_path)

    assert isinstance(bundle, UavInputBundle)
    assert bundle.source_refs() == ("uav_frame",)

    frame = bundle.get("uav_frame")
    assert frame is not None
    assert frame.source_ref == "uav_frame"
    assert frame.frame_id == "uav_frame"
    assert frame.media_ref == str(image_path)
    assert frame.content_hash.startswith("sha256:")
    assert frame.image.flags.writeable is False

    original_hash = frame.content_hash
    original_snapshot = frame.image.copy()

    mutated = _image_with_marker(marker=0)
    _write_png(image_path, mutated)

    assert frame.content_hash == original_hash
    assert np.array_equal(frame.image, original_snapshot)
    assert np.count_nonzero(frame.image) > 0


def test_import_uav_source_dispatches_image_file_to_typed_result(tmp_path):
    module = _load_module("screen_selector.cv.uav.sources.importer")
    image_path = tmp_path / "uav_frame.png"
    _write_png(image_path, _image_with_marker())

    result = _call_import_uav_source(
        module,
        {
            "source_kind": "image_file",
            "path": str(image_path),
            "source_id": "uav_source_dispatch",
            "source_ref": "dispatch_frame",
            "timestamp_ms": 1250.0,
            "geo_transform": {"origin_lon": 10.0, "origin_lat": 50.0},
        },
        return_result=True,
    )

    assert result.source_bundle.source_id == "uav_source_dispatch"
    assert result.source_bundle.source_kind == "image_file"
    assert result.inputs.source_refs() == ("dispatch_frame",)
    assert result.inputs.get("dispatch_frame").timestamp_ms == 1250.0


def test_import_uav_frame_sequence_preserves_frame_index_ref_and_source_metadata(tmp_path):
    module = _load_module("screen_selector.cv.uav.sources.importer")
    sequence_dir = tmp_path / "sequence"
    sequence_dir.mkdir()
    first_path = sequence_dir / "frame_0001.png"
    second_path = sequence_dir / "frame_0002.png"
    _write_png(first_path, _image_with_marker(marker=200))
    _write_png(second_path, _image_with_marker(marker=100))

    bundle = _call_import_uav_frame_sequence(module, sequence_dir)

    assert isinstance(bundle, UavInputBundle)
    assert bundle.source_refs() == ("frame_0001", "frame_0002")

    first = bundle.get("frame_0001")
    second = bundle.get("frame_0002")
    assert first is not None
    assert second is not None

    assert first.source_ref == "frame_0001"
    assert first.frame_id == "frame_0001"
    assert first.frame_index == 0
    assert first.media_ref == str(first_path)
    assert first.provenance()["source_ref"] == "frame_0001"
    assert first.provenance()["frame_id"] == "frame_0001"
    assert first.provenance()["frame_index"] == 0
    assert first.provenance()["metadata"] == {}
    assert first.content_hash != second.content_hash

    original_hash = second.content_hash
    _write_png(second_path, _image_with_marker(marker=0))
    assert second.content_hash == original_hash


def test_import_uav_source_dispatches_frame_sequence(tmp_path):
    module = _load_module("screen_selector.cv.uav.sources.importer")
    sequence_dir = tmp_path / "sequence"
    sequence_dir.mkdir()
    _write_png(sequence_dir / "frame_0001.png", _image_with_marker(marker=200))
    _write_png(sequence_dir / "frame_0002.png", _image_with_marker(marker=100))

    result = _call_import_uav_source(
        module,
        {
            "source_kind": "frame_sequence",
            "path": str(sequence_dir),
            "source_id": "sequence_dispatch",
            "timestamps_ms": {"frame_0001": 100.0, "frame_0002": 200.0},
        },
        return_result=True,
    )

    assert result.source_bundle.source_id == "sequence_dispatch"
    assert result.source_bundle.source_kind == "frame_sequence"
    assert result.inputs.source_refs() == ("frame_0001", "frame_0002")
    assert result.inputs.get("frame_0002").timestamp_ms == 200.0


def test_import_uav_video_file_samples_frames_with_stable_refs_and_index(tmp_path):
    module = _load_module("screen_selector.cv.uav.sources.importer")
    video_path = tmp_path / "mission_video.avi"
    frames = [_image_with_marker(marker=50 + index * 40) for index in range(4)]
    _write_avi(video_path, frames, fps=4.0)

    result = _call_import_uav_video_file(
        module,
        video_path,
        source_id="mission_video",
        sample_fps=2.0,
        return_result=True,
    )

    assert result.source_bundle.source_id == "mission_video"
    assert result.source_bundle.source_kind == "video_file"
    assert result.source_bundle.frame_index_ref == "inline:frame_index"
    assert result.inputs.source_refs() == (
        "mission_video_frame_000000",
        "mission_video_frame_000002",
    )
    assert result.source_bundle.metadata["sample_stride"] == 2
    assert result.source_bundle.metadata["frame_time_available"] is True

    first = result.inputs.get("mission_video_frame_000000")
    second = result.inputs.get("mission_video_frame_000002")
    assert first is not None
    assert second is not None
    assert first.frame_index == 0
    assert second.frame_index == 2
    assert first.timestamp_ms == pytest.approx(0.0)
    assert second.timestamp_ms == pytest.approx(500.0)
    assert first.frame_id == first.source_ref
    assert first.media_ref.endswith("mission_video.avi#frame=0")
    assert second.metadata["video_frame_index"] == 2
    assert result.frame_index[1]["source_ref"] == "mission_video_frame_000002"
    assert result.frame_index[1]["frame_index"] == 2


def test_import_uav_source_dispatches_video_file(tmp_path):
    module = _load_module("screen_selector.cv.uav.sources.importer")
    video_path = tmp_path / "dispatch_video.avi"
    frames = [_image_with_marker(marker=120), _image_with_marker(marker=220)]
    _write_avi(video_path, frames, fps=5.0)

    result = _call_import_uav_source(
        module,
        {
            "source_kind": "video_file",
            "path": str(video_path),
            "source_id": "dispatch_video",
            "max_frames": 1,
        },
        return_result=True,
    )

    assert result.source_bundle.source_kind == "video_file"
    assert result.inputs.source_refs() == ("dispatch_video_frame_000000",)
    assert result.inputs.get("dispatch_video_frame_000000").timestamp_ms == pytest.approx(0.0)


@pytest.mark.parametrize("source_kind", ("rtsp_stream", "live_camera", "mavlink", "unknown_kind"))
def test_import_uav_source_rejects_unsupported_adapters_explicitly(source_kind):
    module = _load_module("screen_selector.cv.uav.sources.importer")
    error_type = getattr(module, "UavUnsupportedSourceAdapterError")

    with pytest.raises(error_type) as exc_info:
        _call_import_uav_source(
            module,
            {"source_kind": source_kind, "uri": "rtsp://example.invalid/stream"},
            return_result=True,
        )

    assert exc_info.value.code == "unsupported_source_adapter"
    assert exc_info.value.source_kind == source_kind
    assert "image_file" in str(exc_info.value)
    assert "frame_sequence" in str(exc_info.value)


def test_preflight_uav_inputs_reports_missing_frame_time_and_geo_transform(tmp_path):
    module = _load_module("screen_selector.cv.uav.sources.preflight")

    source_bundle = UavSourceBundle(
        source_id="uav_source",
        source_kind="frame_sequence",
        media_refs=("frame_0001", "frame_0002"),
        frame_index_ref="",
        geo_transform_ref="",
        metadata={},
    )
    bundle = UavInputBundle.from_frames(
        {
            "frame_0001": _image_with_marker(marker=255),
            "frame_0002": _image_with_marker(marker=200),
        }
    )

    preflight = getattr(module, "preflight_uav_inputs")
    try:
        result = preflight(bundle, source_bundle=source_bundle)
    except TypeError:
        result = preflight(bundle, source_bundle)

    diagnostics = list(getattr(result, "diagnostics", result))
    codes = {_diagnostic_code(item) for item in diagnostics}

    assert "frame_time_missing" in codes
    assert "geo_transform_missing" in codes

    missing_frame_time = next(item for item in diagnostics if _diagnostic_code(item) == "frame_time_missing")
    missing_geo_transform = next(item for item in diagnostics if _diagnostic_code(item) == "geo_transform_missing")

    for diagnostic in (missing_frame_time, missing_geo_transform):
        severity = getattr(diagnostic, "severity", None)
        if severity is not None:
            assert severity in {"warning", "error"}


def test_preflight_uav_inputs_accepts_explicit_index_and_geo_contracts(tmp_path):
    module = _load_module("screen_selector.cv.uav.sources.preflight")

    source_bundle = UavSourceBundle(
        source_id="uav_source",
        source_kind="frame_sequence",
        media_refs=("frame_0001",),
        frame_index_ref="inputs/frame_index.json",
        geo_transform_ref="calibration/pixel_to_wgs84.json",
        metadata={"frame_time_available": True, "geo_transform": True},
    )
    bundle = UavInputBundle.from_frames(
        {"frame_0001": _image_with_marker(marker=180)},
        timestamps_ms={"frame_0001": 1200.0},
        geo_transforms={
            "frame_0001": {
                "origin_lon": 10.0,
                "origin_lat": 50.0,
                "lon_per_px": 0.001,
                "lat_per_px": -0.001,
            }
        },
    )

    preflight = getattr(module, "preflight_uav_inputs")
    try:
        result = preflight(bundle, source_bundle=source_bundle)
    except TypeError:
        result = preflight(bundle, source_bundle)

    diagnostics = list(getattr(result, "diagnostics", result))
    codes = {_diagnostic_code(item) for item in diagnostics}

    assert "frame_time_missing" not in codes
    assert "geo_transform_missing" not in codes
    assert any(
        code in {"ok", "preflight_ok", "uav_preflight_ok"} for code in codes
    ) or diagnostics == []
