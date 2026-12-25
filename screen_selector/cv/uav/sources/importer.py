from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any

import cv2

from ..domain.diagnostics import UavDiagnostic
from ..domain.sources import UavFrameInput, UavInputBundle, UavSourceBundle


_SUPPORTED_IMAGE_EXTENSIONS = {
    ".bmp",
    ".dib",
    ".jpeg",
    ".jpg",
    ".jp2",
    ".png",
    ".tif",
    ".tiff",
    ".webp",
}
_SUPPORTED_VIDEO_EXTENSIONS = {
    ".avi",
    ".m4v",
    ".mkv",
    ".mov",
    ".mp4",
    ".mpeg",
    ".mpg",
    ".webm",
}
_SUPPORTED_SOURCE_KINDS = {"image_file", "frame_sequence", "video_file"}
_UNSUPPORTED_SOURCE_KINDS = {
    "live_camera",
    "rtsp_stream",
    "mavlink",
    "sidecar_stream",
}


class UavUnsupportedSourceAdapterError(ValueError):
    code = "unsupported_source_adapter"

    def __init__(self, source_kind: str, *, details: Mapping[str, Any] | None = None):
        normalized = str(source_kind or "").strip() or "<missing>"
        self.source_kind = normalized
        self.details = dict(details or {})
        super().__init__(
            "UAV source adapter is not supported yet: "
            f"{normalized}. Supported source kinds: {', '.join(sorted(_SUPPORTED_SOURCE_KINDS))}."
        )


@dataclass(frozen=True)
class UavSourceImportResult:
    source_bundle: UavSourceBundle
    inputs: UavInputBundle
    frame_index: tuple[dict[str, Any], ...]
    diagnostics: tuple[UavDiagnostic, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_bundle": self.source_bundle.to_dict(),
            "frame_index": [dict(item) for item in self.frame_index],
            "source_refs": list(self.inputs.source_refs()),
            "diagnostics": [item.to_dict() for item in self.diagnostics],
        }


def import_uav_source(
    spec: Mapping[str, Any],
    *,
    return_result: bool = False,
) -> UavInputBundle | UavSourceImportResult:
    if not isinstance(spec, Mapping):
        raise TypeError("UAV source import spec must be a mapping.")
    source_kind = str(spec.get("source_kind") or spec.get("kind") or "").strip().lower()
    if not source_kind:
        raise UavUnsupportedSourceAdapterError(
            "",
            details={"missing_field": "source_kind"},
        )
    if source_kind == "image_file":
        path = _source_path(spec, source_kind="image_file")
        return import_uav_image_file(
            path,
            source_ref=str(spec.get("source_ref") or ""),
            source_id=str(spec.get("source_id") or ""),
            timestamp_ms=_optional_float(spec.get("timestamp_ms")),
            geo_transform=_optional_mapping(spec.get("geo_transform")),
            telemetry=_optional_mapping(spec.get("telemetry")),
            calibration=_optional_mapping(spec.get("calibration")),
            notes=str(spec.get("notes") or ""),
            metadata=_optional_mapping(spec.get("metadata")),
            return_result=return_result,
        )
    if source_kind == "video_file":
        path = _source_path(spec, source_kind="video_file")
        return import_uav_video_file(
            path,
            source_id=str(spec.get("source_id") or ""),
            sample_fps=_optional_float(spec.get("sample_fps", spec.get("fps"))),
            max_frames=_optional_int(spec.get("max_frames")),
            notes=str(spec.get("notes") or ""),
            metadata=_optional_mapping(spec.get("metadata")),
            return_result=return_result,
        )
    if source_kind == "frame_sequence":
        path_or_paths = spec.get("paths", spec.get("path"))
        if path_or_paths in (None, ""):
            raise ValueError("UAV frame_sequence source spec requires path or paths.")
        return import_uav_frame_sequence(
            path_or_paths,
            source_id=str(spec.get("source_id") or ""),
            timestamps_ms=_optional_mapping(spec.get("timestamps_ms")),
            geo_transforms=_optional_mapping(spec.get("geo_transforms")),
            telemetry_by_ref=_optional_mapping(spec.get("telemetry_by_ref")),
            calibration_by_ref=_optional_mapping(spec.get("calibration_by_ref")),
            notes=str(spec.get("notes") or ""),
            metadata=_optional_mapping(spec.get("metadata")),
            return_result=return_result,
        )
    if source_kind in _UNSUPPORTED_SOURCE_KINDS:
        raise UavUnsupportedSourceAdapterError(
            source_kind,
            details={
                "requested_source_kind": source_kind,
                "supported_source_kinds": sorted(_SUPPORTED_SOURCE_KINDS),
            },
        )
    raise UavUnsupportedSourceAdapterError(
        source_kind,
        details={
            "requested_source_kind": source_kind,
            "supported_source_kinds": sorted(_SUPPORTED_SOURCE_KINDS),
        },
    )


def import_uav_image_file(
    path: str | Path,
    *,
    source_ref: str = "",
    source_id: str = "",
    timestamp_ms: float | None = None,
    geo_transform: Mapping[str, Any] | None = None,
    telemetry: Mapping[str, Any] | None = None,
    calibration: Mapping[str, Any] | None = None,
    notes: str = "",
    metadata: Mapping[str, Any] | None = None,
    return_result: bool = False,
) -> UavInputBundle | UavSourceImportResult:
    result = build_uav_image_file_import_result(
        path,
        source_ref=source_ref,
        source_id=source_id,
        timestamp_ms=timestamp_ms,
        geo_transform=geo_transform,
        telemetry=telemetry,
        calibration=calibration,
        notes=notes,
        metadata=metadata,
    )
    return result if return_result else result.inputs


def build_uav_image_file_import_result(
    path: str | Path,
    *,
    source_ref: str = "",
    source_id: str = "",
    timestamp_ms: float | None = None,
    geo_transform: Mapping[str, Any] | None = None,
    telemetry: Mapping[str, Any] | None = None,
    calibration: Mapping[str, Any] | None = None,
    notes: str = "",
    metadata: Mapping[str, Any] | None = None,
) -> UavSourceImportResult:
    image_path = _existing_image_file(path)
    ref = _source_ref(source_ref, image_path)
    frame = UavFrameInput(
        source_ref=ref,
        image=_read_image(image_path),
        frame_id=ref,
        frame_index=0,
        timestamp_ms=timestamp_ms,
        media_ref=str(image_path),
        telemetry=dict(telemetry or {}),
        calibration=dict(calibration or {}),
        geo_transform=dict(geo_transform or {}),
    )
    inputs = UavInputBundle({ref: frame})
    frame_index = (_frame_index_row(frame),)
    source_bundle = _source_bundle(
        source_id=source_id or ref,
        source_kind="image_file",
        source_refs=(ref,),
        frame_index=frame_index,
        notes=notes,
        metadata=metadata,
    )
    return UavSourceImportResult(
        source_bundle=source_bundle,
        inputs=inputs,
        frame_index=frame_index,
    )


def import_uav_frame_sequence(
    path_or_paths: str | Path | Sequence[str | Path] | Iterable[str | Path],
    *,
    source_id: str = "",
    timestamps_ms: Mapping[str, float] | None = None,
    geo_transforms: Mapping[str, Mapping[str, Any]] | None = None,
    telemetry_by_ref: Mapping[str, Mapping[str, Any]] | None = None,
    calibration_by_ref: Mapping[str, Mapping[str, Any]] | None = None,
    notes: str = "",
    metadata: Mapping[str, Any] | None = None,
    return_result: bool = False,
) -> UavInputBundle | UavSourceImportResult:
    result = build_uav_frame_sequence_import_result(
        path_or_paths,
        source_id=source_id,
        timestamps_ms=timestamps_ms,
        geo_transforms=geo_transforms,
        telemetry_by_ref=telemetry_by_ref,
        calibration_by_ref=calibration_by_ref,
        notes=notes,
        metadata=metadata,
    )
    return result if return_result else result.inputs


def import_uav_video_file(
    path: str | Path,
    *,
    source_id: str = "",
    sample_fps: float | None = None,
    max_frames: int | None = None,
    notes: str = "",
    metadata: Mapping[str, Any] | None = None,
    return_result: bool = False,
) -> UavInputBundle | UavSourceImportResult:
    result = build_uav_video_file_import_result(
        path,
        source_id=source_id,
        sample_fps=sample_fps,
        max_frames=max_frames,
        notes=notes,
        metadata=metadata,
    )
    return result if return_result else result.inputs


def build_uav_video_file_import_result(
    path: str | Path,
    *,
    source_id: str = "",
    sample_fps: float | None = None,
    max_frames: int | None = None,
    notes: str = "",
    metadata: Mapping[str, Any] | None = None,
) -> UavSourceImportResult:
    video_path = _existing_video_file(path)
    if max_frames is not None and max_frames <= 0:
        raise ValueError("UAV video_file max_frames must be positive when provided.")
    if sample_fps is not None and sample_fps <= 0.0:
        raise ValueError("UAV video_file sample_fps must be positive when provided.")

    capture = cv2.VideoCapture(str(video_path))
    if not capture.isOpened():
        raise ValueError(f"UAV video file could not be opened: {video_path}")
    try:
        native_fps = float(capture.get(cv2.CAP_PROP_FPS) or 0.0)
        frame_count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        stride = _video_sample_stride(native_fps, sample_fps)
        base_ref = _source_ref(source_id, video_path)
        frames: dict[str, UavFrameInput] = {}
        original_index = 0
        sampled_index = 0
        while True:
            ok, frame = capture.read()
            if not ok:
                break
            if original_index % stride != 0:
                original_index += 1
                continue
            ref = f"{base_ref}_frame_{original_index:06d}"
            frames[ref] = UavFrameInput(
                source_ref=ref,
                image=frame,
                frame_id=ref,
                frame_index=original_index,
                timestamp_ms=_video_timestamp_ms(original_index, native_fps),
                media_ref=f"{video_path}#frame={original_index}",
                metadata={
                    "video_path": str(video_path),
                    "video_frame_index": original_index,
                    "sampled_index": sampled_index,
                    "native_fps": native_fps if native_fps > 0.0 else None,
                    "sample_fps": sample_fps,
                },
            )
            sampled_index += 1
            original_index += 1
            if max_frames is not None and sampled_index >= max_frames:
                break
    finally:
        capture.release()

    if not frames:
        raise ValueError(f"UAV video file produced no decodable frames: {video_path}")

    inputs = UavInputBundle(frames)
    frame_index = tuple(_frame_index_row(frame) for frame in frames.values())
    payload_metadata = {
        "source_media_ref": str(video_path),
        "native_fps": native_fps if native_fps > 0.0 else None,
        "sample_fps": sample_fps,
        "sample_stride": stride,
        "video_frame_count": frame_count,
        "frame_time_available": native_fps > 0.0,
        **_json_metadata(metadata),
    }
    source_bundle = _source_bundle(
        source_id=base_ref,
        source_kind="video_file",
        source_refs=tuple(frames),
        frame_index=frame_index,
        notes=notes,
        metadata=payload_metadata,
        frame_index_ref="inline:frame_index",
    )
    return UavSourceImportResult(
        source_bundle=source_bundle,
        inputs=inputs,
        frame_index=frame_index,
    )


def build_uav_frame_sequence_import_result(
    path_or_paths: str | Path | Sequence[str | Path] | Iterable[str | Path],
    *,
    source_id: str = "",
    timestamps_ms: Mapping[str, float] | None = None,
    geo_transforms: Mapping[str, Mapping[str, Any]] | None = None,
    telemetry_by_ref: Mapping[str, Mapping[str, Any]] | None = None,
    calibration_by_ref: Mapping[str, Mapping[str, Any]] | None = None,
    notes: str = "",
    metadata: Mapping[str, Any] | None = None,
) -> UavSourceImportResult:
    paths = _sequence_paths(path_or_paths)
    timestamps = dict(timestamps_ms or {})
    transforms = dict(geo_transforms or {})
    telemetry = dict(telemetry_by_ref or {})
    calibrations = dict(calibration_by_ref or {})

    frames: dict[str, UavFrameInput] = {}
    for index, image_path in enumerate(paths):
        ref = _source_ref("", image_path)
        if ref in frames:
            raise ValueError(f"UAV frame sequence has duplicate source_ref: {ref!r}.")
        frames[ref] = UavFrameInput(
            source_ref=ref,
            image=_read_image(image_path),
            frame_id=ref,
            frame_index=index,
            timestamp_ms=(
                float(timestamps[ref]) if ref in timestamps else None
            ),
            media_ref=str(image_path),
            telemetry=dict(telemetry.get(ref, {}) or {}),
            calibration=dict(calibrations.get(ref, {}) or {}),
            geo_transform=dict(transforms.get(ref, {}) or {}),
        )

    inputs = UavInputBundle(frames)
    frame_index = tuple(_frame_index_row(frame) for frame in frames.values())
    resolved_source_id = source_id or _sequence_source_id(paths)
    source_bundle = _source_bundle(
        source_id=resolved_source_id,
        source_kind="frame_sequence",
        source_refs=tuple(frames),
        frame_index=frame_index,
        notes=notes,
        metadata=metadata,
        frame_index_ref="inline:frame_index",
    )
    return UavSourceImportResult(
        source_bundle=source_bundle,
        inputs=inputs,
        frame_index=frame_index,
    )


def _existing_image_file(path: str | Path) -> Path:
    image_path = Path(path)
    if not image_path.exists():
        raise FileNotFoundError(f"UAV image file does not exist: {image_path}")
    if not image_path.is_file():
        raise ValueError(f"UAV image path is not a file: {image_path}")
    if image_path.suffix.lower() not in _SUPPORTED_IMAGE_EXTENSIONS:
        raise ValueError(f"UAV image file extension is not supported: {image_path}")
    return image_path


def _existing_video_file(path: str | Path) -> Path:
    video_path = Path(path)
    if not video_path.exists():
        raise FileNotFoundError(f"UAV video file does not exist: {video_path}")
    if not video_path.is_file():
        raise ValueError(f"UAV video path is not a file: {video_path}")
    if video_path.suffix.lower() not in _SUPPORTED_VIDEO_EXTENSIONS:
        raise ValueError(f"UAV video file extension is not supported: {video_path}")
    return video_path


def _sequence_paths(
    path_or_paths: str | Path | Sequence[str | Path] | Iterable[str | Path],
) -> tuple[Path, ...]:
    if isinstance(path_or_paths, (str, Path)):
        root = Path(path_or_paths)
        if not root.exists():
            raise FileNotFoundError(f"UAV frame sequence path does not exist: {root}")
        if root.is_dir():
            paths = tuple(
                sorted(
                    (
                        item
                        for item in root.iterdir()
                        if item.is_file()
                        and item.suffix.lower() in _SUPPORTED_IMAGE_EXTENSIONS
                    ),
                    key=lambda item: item.name.casefold(),
                )
            )
            if not paths:
                raise ValueError(f"UAV frame sequence directory has no images: {root}")
            return paths
        return (_existing_image_file(root),)

    paths = tuple(_existing_image_file(item) for item in path_or_paths)
    if not paths:
        raise ValueError("UAV frame sequence must contain at least one image.")
    return paths


def _source_path(spec: Mapping[str, Any], *, source_kind: str) -> Any:
    path = spec.get("path") or spec.get("uri") or spec.get("file")
    if path in (None, ""):
        raise ValueError(f"UAV {source_kind} source spec requires path.")
    return path


def _optional_mapping(value: Any) -> Mapping[str, Any] | None:
    if value in (None, ""):
        return None
    if not isinstance(value, Mapping):
        raise ValueError("UAV source import spec field must be a mapping.")
    return value


def _optional_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    return float(value)


def _optional_int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    return int(value)


def _video_sample_stride(native_fps: float, sample_fps: float | None) -> int:
    if sample_fps is None:
        return 1
    if native_fps <= 0.0:
        raise ValueError("UAV video_file sample_fps requires a readable native video FPS.")
    return max(1, int(round(native_fps / sample_fps)))


def _video_timestamp_ms(frame_index: int, native_fps: float) -> float | None:
    if native_fps <= 0.0:
        return None
    return float(frame_index) * 1000.0 / native_fps


def _read_image(path: Path):
    image = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
    if image is None:
        raise ValueError(f"UAV image file could not be decoded: {path}")
    if image.size <= 0 or image.ndim not in {2, 3}:
        raise ValueError(f"UAV image file decoded to an invalid shape: {path}")
    return image


def _source_ref(explicit: str, path: Path) -> str:
    value = str(explicit or path.stem or "").strip()
    if not value:
        raise ValueError(f"UAV image source_ref could not be derived from path: {path}")
    return value


def _sequence_source_id(paths: tuple[Path, ...]) -> str:
    if len(paths) == 1:
        return paths[0].stem
    parent = paths[0].parent.name.strip()
    return parent or "uav_frame_sequence"


def _source_bundle(
    *,
    source_id: str,
    source_kind: str,
    source_refs: tuple[str, ...],
    frame_index: tuple[dict[str, Any], ...],
    notes: str,
    metadata: Mapping[str, Any] | None,
    frame_index_ref: str = "",
) -> UavSourceBundle:
    payload_metadata = {
        "importer": "screen_selector.cv.uav.sources.importer",
        "frame_count": len(source_refs),
        "frame_index": [dict(item) for item in frame_index],
        **_json_metadata(metadata),
    }
    return UavSourceBundle(
        source_id=str(source_id or "").strip(),
        source_kind=source_kind,
        media_refs=tuple(source_refs),
        frame_index_ref=frame_index_ref,
        notes=str(notes or ""),
        metadata=payload_metadata,
    )


def _frame_index_row(frame: UavFrameInput) -> dict[str, Any]:
    row = frame.provenance()
    row["media_ref"] = frame.media_ref
    return row


def _json_metadata(value: Mapping[str, Any] | None) -> dict[str, Any]:
    metadata = dict(value or {})
    try:
        json.dumps(metadata, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError("UAV source import metadata must be JSON-serializable.") from exc
    return metadata
