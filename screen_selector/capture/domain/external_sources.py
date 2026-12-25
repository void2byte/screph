"""Structured external media source selection and validation."""

from __future__ import annotations

import json
import logging
import math
import re
from dataclasses import dataclass, field, replace
from numbers import Integral
from pathlib import Path
from typing import Any, Callable, Iterable

from PySide6.QtGui import QImageReader

from .media_timing import MediaTimeMap
from .temporal_identity import (
    new_media_asset_id,
    new_media_asset_revision_id,
    new_timeline_clip_id,
)
from screph_process.messages import translate

logger = logging.getLogger(__name__)

SOURCE_KIND_IMAGE_FILE = "image_file"
SOURCE_KIND_VIDEO_FILE = "video_file"
SOURCE_KIND_IMAGE_FOLDER = "image_folder"
SOURCE_KIND_UNKNOWN = "unknown"

SOURCE_STATUS_PENDING = "pending"
SOURCE_STATUS_SCANNING = "scanning"
SOURCE_STATUS_VALID = "valid"
SOURCE_STATUS_WARNING = "warning"
SOURCE_STATUS_ERROR = "error"
SOURCE_STATUS_MISSING = "missing"

SUPPORTED_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".bmp"})
SUPPORTED_VIDEO_SUFFIXES = frozenset(
    {".mkv", ".avi", ".mp4", ".mov", ".m4v", ".webm", ".mpeg", ".mpg"}
)


class MediaSourceValidationCancelled(RuntimeError):
    """The caller cancelled a source scan before it completed."""


def _check_validation_cancelled(cancelled: Callable[[], bool] | None) -> None:
    if cancelled is not None and cancelled():
        raise MediaSourceValidationCancelled("Media source validation cancelled.")


@dataclass(frozen=True)
class MediaSourceSpec:
    kind: str
    path: str
    asset_id: str = field(default_factory=new_media_asset_id)
    asset_revision_id: str = field(default_factory=new_media_asset_revision_id)
    clip_id: str = field(default_factory=new_timeline_clip_id)
    derived_from_clip_id: str = ""
    fingerprint_algorithm: str = ""
    fingerprint_digest: str = ""
    fingerprint_size_bytes: int = 0
    fingerprint_modified_ns: int = 0
    fingerprint_verification_level: str = ""
    recursive: bool = False
    enabled: bool = True
    sort: str = "natural_name"
    frame_count: int = 0
    duration_seconds: float = 0.0
    fps: float = 0.0
    width: int = 0
    height: int = 0
    source_start_frame: int = 0
    segment_frame_count: int = 0
    frame_timing: MediaTimeMap | None = field(default=None, repr=False)
    timing_issue: str = ""
    label: str = ""  # the name of the clip; the file or folder name when empty
    description: str = ""  # what the clip is for, written for whoever works with it next
    resolved_frame_paths: tuple[str, ...] = field(
        default_factory=tuple,
        compare=False,
        repr=False,
    )

    def __post_init__(self) -> None:
        for name in ("asset_id", "asset_revision_id", "clip_id"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"Media source {name} must be a non-empty string")
            object.__setattr__(self, name, value.strip())
        for name in ("frame_count", "width", "height", "source_start_frame", "segment_frame_count",
                     "fingerprint_size_bytes", "fingerprint_modified_ns"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, Integral) or value < 0:
                raise ValueError(f"Media source {name} must be a non-negative integer")
            object.__setattr__(self, name, int(value))
        for name in ("fps", "duration_seconds"):
            value = _metadata_float(getattr(self, name), default=0.0)
            object.__setattr__(self, name, value)
        for name in ("enabled", "recursive"):
            if not isinstance(getattr(self, name), bool):
                raise ValueError(f"Media source {name} must be boolean")
        if isinstance(self.resolved_frame_paths, (str, bytes)) or not isinstance(self.resolved_frame_paths, Iterable):
            raise ValueError("resolved_frame_paths must be a sequence of paths")
        object.__setattr__(self, "resolved_frame_paths", tuple(str(path) for path in self.resolved_frame_paths))
        if self.frame_timing is not None:
            if self.kind != SOURCE_KIND_VIDEO_FILE or not isinstance(self.frame_timing, MediaTimeMap):
                raise ValueError("Original frame timing requires a video source time map")
            if self.frame_count and self.frame_timing.frame_count != self.frame_count:
                raise ValueError("Original frame timing does not match the source frame count")
        if any(not isinstance(value, str) for value in (self.timing_issue, self.label, self.description)):
            raise ValueError("Media source timing issue, label and description must be text")

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "kind": self.kind,
            "path": self.path,
            "asset_id": self.asset_id,
            "asset_revision_id": self.asset_revision_id,
            "clip_id": self.clip_id,
            "recursive": self.recursive,
            "enabled": self.enabled,
            "sort": self.sort,
        }
        if self.derived_from_clip_id:
            payload["derived_from_clip_id"] = self.derived_from_clip_id
        if self.fingerprint_algorithm:
            payload["fingerprint"] = {
                "algorithm": self.fingerprint_algorithm,
                "digest": self.fingerprint_digest,
                "size_bytes": int(self.fingerprint_size_bytes),
                "modified_ns": int(self.fingerprint_modified_ns),
                "verification_level": self.fingerprint_verification_level,
            }
        if self.frame_count > 0:
            payload["frame_count"] = int(self.frame_count)
        if self.duration_seconds > 0:
            payload["duration_seconds"] = float(self.duration_seconds)
        if self.fps > 0:
            payload["fps"] = float(self.fps)
        if self.width > 0:
            payload["width"] = int(self.width)
        if self.height > 0:
            payload["height"] = int(self.height)
        if self.source_start_frame > 0:
            payload["source_start_frame"] = int(self.source_start_frame)
        if self.segment_frame_count > 0:
            payload["segment_frame_count"] = int(self.segment_frame_count)
        if self.resolved_frame_paths:
            payload["resolved_frame_paths"] = [
                str(path) for path in self.resolved_frame_paths
            ]
        if self.frame_timing is not None:
            payload["frame_timing"] = self.frame_timing.to_dict()
        if self.timing_issue:
            payload["timing_issue"] = self.timing_issue
        if self.label:
            payload["label"] = self.label
        if self.description:
            payload["description"] = self.description
        return payload


@dataclass(frozen=True)
class TimelineMediaClip:
    clip_id: str
    asset_id: str
    asset_revision_id: str
    source_index: int
    source_kind: str
    source_path: str
    start_frame: int
    end_frame: int
    frame_count: int
    label: str
    recursive: bool = False
    sort: str = "natural_name"
    source_start_frame: int = 0
    derived_from_clip_id: str = ""
    fps: float = 0.0
    width: int = 0
    height: int = 0
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "clip_id": self.clip_id,
            "asset_id": self.asset_id,
            "asset_revision_id": self.asset_revision_id,
            "source_index": self.source_index,
            "source_kind": self.source_kind,
            "source_path": self.source_path,
            "start_frame": self.start_frame,
            "end_frame": self.end_frame,
            "frame_count": self.frame_count,
            "label": self.label,
            "description": self.description,
            "recursive": self.recursive,
            "sort": self.sort,
            "source_start_frame": self.source_start_frame,
            "source_end_frame": self.source_start_frame + self.frame_count - 1,
            "fps": self.fps,
            "width": self.width,
            "height": self.height,
            "derived_from_clip_id": self.derived_from_clip_id,
        }


def media_asset_id(spec: MediaSourceSpec) -> str:
    asset_id = str(spec.asset_id or "").strip()
    if not asset_id:
        raise ValueError("MediaSourceSpec.asset_id is required.")
    return asset_id


@dataclass
class MediaSourceValidation:
    spec: MediaSourceSpec
    status: str
    message: str
    frame_count: int = 0
    total_scanned: int = 0
    unsupported_count: int = 0
    unreadable_count: int = 0
    skipped_subfolders: int = 0
    duration_seconds: float = 0.0
    fps: float = 0.0
    width: int = 0
    height: int = 0
    resolved_frame_paths: tuple[str, ...] = field(default_factory=tuple)
    details: list[str] = field(default_factory=list)

    @property
    def is_usable(self) -> bool:
        return self.status in {SOURCE_STATUS_VALID, SOURCE_STATUS_WARNING} and (
            self.frame_count > 0
        )

    def summary(self) -> str:
        if self.spec.kind == SOURCE_KIND_VIDEO_FILE and self.frame_count > 0:
            duration = _format_duration(self.duration_seconds)
            resolution = f"{self.width}x{self.height}" if self.width and self.height else ""
            parts = [part for part in (duration, resolution, _format_fps(self.fps)) if part]
            suffix = " · ".join(parts)
            return translate(
                "CaptureMessages",
                "{frame_count} кадров",
            ).format(frame_count=self.frame_count) + (f" · {suffix}" if suffix else "")
        if self.frame_count > 0:
            suffix_parts: list[str] = []
            if self.unsupported_count:
                suffix_parts.append(translate(
                    "CaptureMessages",
                    "пропущено {unsupported_count}",
                ).format(unsupported_count=self.unsupported_count))
            if self.unreadable_count:
                suffix_parts.append(translate(
                    "CaptureMessages",
                    "не читается {unreadable_count}",
                ).format(unreadable_count=self.unreadable_count))
            suffix = " · ".join(suffix_parts)
            return translate(
                "CaptureMessages",
                "{frame_count} изображений",
            ).format(frame_count=self.frame_count) + (f" · {suffix}" if suffix else "")
        return self.message


def media_source_spec_from_path(
    path: str | Path,
    *,
    recursive: bool = False,
    enabled: bool = True,
    sort: str = "natural_name",
    frame_count: int = 0,
    duration_seconds: float = 0.0,
    fps: float = 0.0,
    width: int = 0,
    height: int = 0,
    source_start_frame: int = 0,
    segment_frame_count: int = 0,
    resolved_frame_paths: Iterable[str | Path] | None = None,
    allow_disk: bool = False,
) -> MediaSourceSpec:
    path_text = str(path or "").strip()
    return MediaSourceSpec(
        kind=_infer_source_kind(path_text, allow_disk=allow_disk),
        path=path_text,
        recursive=recursive,
        enabled=enabled,
        sort=str(sort or "natural_name"),
        frame_count=frame_count,
        duration_seconds=duration_seconds,
        fps=fps,
        width=width,
        height=height,
        source_start_frame=source_start_frame,
        segment_frame_count=segment_frame_count,
        resolved_frame_paths=resolved_frame_paths if resolved_frame_paths is not None else (),
    )


def normalize_media_source_specs(payload: object) -> list[MediaSourceSpec]:
    raw_items = _decode_media_source_payload(payload)
    specs: list[MediaSourceSpec] = []
    seen: dict[str, MediaSourceSpec] = {}
    for item in raw_items:
        spec = _coerce_media_source_spec(item)
        if spec is None or not spec.path:
            continue
        previous = seen.get(spec.clip_id)
        if previous is not None:
            if previous != spec or previous.resolved_frame_paths != spec.resolved_frame_paths:
                raise ValueError(f"Conflicting media sources share clip_id: {spec.clip_id}")
            continue
        specs.append(spec)
        seen[spec.clip_id] = spec
    return specs


def serialize_media_source_specs(payload: object) -> list[dict[str, Any]]:
    return [spec.to_dict() for spec in normalize_media_source_specs(payload)]


def media_source_paths(payload: object, *, only_enabled: bool = True) -> list[str]:
    return [
        spec.path
        for spec in normalize_media_source_specs(payload)
        if spec.path and (spec.enabled or not only_enabled)
    ]


def validate_media_source_spec(
    spec: MediaSourceSpec,
    *,
    backend: str = "auto",
    strict_folder_contents: bool = False,
    progress: Callable[[int, int], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> MediaSourceValidation:
    _check_validation_cancelled(cancelled)
    path = Path(spec.path)
    if not spec.path:
        return MediaSourceValidation(
            spec=spec,
            status=SOURCE_STATUS_ERROR,
            message=translate("CaptureMessages", "Путь источника пуст"),
        )
    if not path.exists():
        return MediaSourceValidation(
            spec=spec,
            status=SOURCE_STATUS_MISSING,
            message=translate(
                "CaptureMessages",
                "Источник недоступен: {path}",
            ).format(path=spec.path),
        )

    # In a background thread we can determine the type precisely, with disk access!
    correct_kind = _infer_source_kind(spec.path, allow_disk=True)
    if correct_kind != spec.kind:
        spec = replace(spec, kind=correct_kind)

    if path.is_dir():
        return _validate_image_folder(
            spec,
            strict_folder_contents=strict_folder_contents,
            progress=progress,
            cancelled=cancelled,
        )
    if not path.is_file():
        return MediaSourceValidation(
            spec=spec,
            status=SOURCE_STATUS_ERROR,
            message=translate(
                "CaptureMessages",
                "Источник не является файлом или папкой: {path}",
            ).format(path=spec.path),
        )
    if spec.kind == SOURCE_KIND_VIDEO_FILE or path.suffix.lower() in SUPPORTED_VIDEO_SUFFIXES:
        return _validate_video_file(spec, backend=backend)
    if spec.kind == SOURCE_KIND_IMAGE_FILE or path.suffix.lower() in SUPPORTED_IMAGE_SUFFIXES:
        return _validate_image_file(spec)
    return MediaSourceValidation(
        spec=spec,
        status=SOURCE_STATUS_ERROR,
        message=translate(
            "CaptureMessages",
            "Формат файла не поддерживается: {path}",
        ).format(path=spec.path),
    )


def sort_paths(paths: Iterable[Path], sort_mode: str = "natural_name") -> list[Path]:
    if sort_mode == "name":
        return sorted(paths, key=lambda path: path.name.lower())
    return sorted(paths, key=lambda path: _natural_sort_key(path.name))


def supported_images_from_directory(
    source_path: Path,
    *,
    recursive: bool = False,
    sort_mode: str = "natural_name",
) -> list[Path]:
    iterator = source_path.rglob("*") if recursive else source_path.iterdir()
    return sort_paths(
        [
            path
            for path in iterator
            if path.is_file() and path.suffix.lower() in SUPPORTED_IMAGE_SUFFIXES
        ],
        sort_mode,
    )


def _decode_media_source_payload(payload: object) -> list[object]:
    if payload is None:
        return []
    if isinstance(payload, dict):
        if "sources" in payload:
            sources = payload["sources"]
            if not isinstance(sources, (list, tuple)):
                raise ValueError("Media sources must be a list")
            return list(sources)
        return [payload]
    if isinstance(payload, (str, Path)):
        value = str(payload or "").strip()
        if not value:
            return []
        try:
            decoded = json.loads(value)
        except json.JSONDecodeError:
            return [value]
        return _decode_media_source_payload(decoded)
    if isinstance(payload, Iterable):
        return list(payload)
    return []


def _coerce_media_source_spec(item: object) -> MediaSourceSpec | None:
    if isinstance(item, MediaSourceSpec):
        return item
    if isinstance(item, dict):
        path = str(item.get("path") or item.get("source_path") or "").strip()
        if not path:
            return None
        kind = str(item.get("kind") or "").strip() or _infer_source_kind(path)
        raw_fingerprint = item.get("fingerprint")
        fingerprint = raw_fingerprint if isinstance(raw_fingerprint, dict) else {}
        return MediaSourceSpec(
            kind=kind,
            path=path,
            asset_id=str(item.get("asset_id") or "").strip()
            or new_media_asset_id(),
            asset_revision_id=str(item.get("asset_revision_id") or "").strip()
            or new_media_asset_revision_id(),
            clip_id=str(item.get("clip_id") or "").strip()
            or new_timeline_clip_id(),
            derived_from_clip_id=str(item.get("derived_from_clip_id") or "").strip(),
            fingerprint_algorithm=str(fingerprint.get("algorithm") or "").strip(),
            fingerprint_digest=str(fingerprint.get("digest") or "").strip(),
            fingerprint_size_bytes=max(
                0, _metadata_int(fingerprint.get("size_bytes"), default=0)
            ),
            fingerprint_modified_ns=max(
                0, _metadata_int(fingerprint.get("modified_ns"), default=0)
            ),
            fingerprint_verification_level=str(
                fingerprint.get("verification_level") or ""
            ).strip(),
            recursive=item.get("recursive", False),
            enabled=item.get("enabled", True),
            sort=str(item.get("sort") or "natural_name"),
            frame_count=max(0, _metadata_int(item.get("frame_count"), default=0)),
            duration_seconds=max(
                0.0,
                _metadata_float(item.get("duration_seconds"), default=0.0),
            ),
            fps=max(0.0, _metadata_float(item.get("fps"), default=0.0)),
            width=max(0, _metadata_int(item.get("width"), default=0)),
            height=max(0, _metadata_int(item.get("height"), default=0)),
            source_start_frame=max(
                0,
                _metadata_int(item.get("source_start_frame"), default=0),
            ),
            segment_frame_count=max(
                0,
                _metadata_int(item.get("segment_frame_count"), default=0),
            ),
            resolved_frame_paths=item.get("resolved_frame_paths", ()),
            frame_timing=(MediaTimeMap.from_dict(item["frame_timing"])
                          if item.get("frame_timing") is not None else None),
            timing_issue=item.get("timing_issue", ""),
            label=item.get("label", ""),
            description=item.get("description", ""),
        )
    path_text = str(item or "").strip()
    if not path_text:
        return None
    return media_source_spec_from_path(path_text)


def _infer_source_kind(path_text: str, *, allow_disk: bool = False) -> str:
    path = Path(path_text)
    suffix = path.suffix.lower()
    if suffix in SUPPORTED_IMAGE_SUFFIXES:
        return SOURCE_KIND_IMAGE_FILE
    if suffix in SUPPORTED_VIDEO_SUFFIXES:
        return SOURCE_KIND_VIDEO_FILE
    
    if allow_disk:
        try:
            if path.exists() and path.is_dir():
                return SOURCE_KIND_IMAGE_FOLDER
        except OSError:
            pass
            
    if not suffix:
        return SOURCE_KIND_IMAGE_FOLDER
        
    return SOURCE_KIND_UNKNOWN


def _validate_image_file(spec: MediaSourceSpec) -> MediaSourceValidation:
    path = Path(spec.path)
    if path.suffix.lower() not in SUPPORTED_IMAGE_SUFFIXES:
        return MediaSourceValidation(
            spec=spec,
            status=SOURCE_STATUS_ERROR,
            message=translate(
                "CaptureMessages",
                "Формат изображения не поддерживается: {suffix}",
            ).format(suffix=path.suffix or path.name),
        )
    reader = QImageReader(str(path))
    if not reader.canRead():
        error = reader.errorString() or translate(
            "CaptureMessages",
            "Qt не смог прочитать изображение",
        )
        return MediaSourceValidation(
            spec=spec,
            status=SOURCE_STATUS_ERROR,
            message=error,
            unreadable_count=1,
            details=[f"{spec.path}: {error}"],
        )
    return MediaSourceValidation(
        spec=spec,
        status=SOURCE_STATUS_VALID,
        message="OK",
        frame_count=1,
        total_scanned=1,
    )


def _validate_image_folder(
    spec: MediaSourceSpec,
    *,
    strict_folder_contents: bool,
    progress: Callable[[int, int], None] | None,
    cancelled: Callable[[], bool] | None = None,
) -> MediaSourceValidation:
    folder = Path(spec.path)
    iterator = folder.rglob("*") if spec.recursive else folder.iterdir()
    frame_count = 0
    total_scanned = 0
    unsupported_count = 0
    unreadable_count = 0
    skipped_subfolders = 0
    details: list[str] = []
    resolved_frame_paths: list[str] = []

    # A persisted sequence is a frozen timeline placement. Validate exactly
    # those paths and keep their order; do not silently replace or renumber it.
    if spec.resolved_frame_paths:
        try:
            for raw_path in spec.resolved_frame_paths:
                _check_validation_cancelled(cancelled)
                path = Path(raw_path)
                total_scanned += 1
                if not path.is_file() or path.suffix.lower() not in SUPPORTED_IMAGE_SUFFIXES:
                    unreadable_count += 1
                    if len(details) < 20:
                        details.append(translate(
                            "CaptureMessages",
                            "{path}: файл отсутствует или формат не поддерживается",
                        ).format(path=path))
                    continue
                reader = QImageReader(str(path))
                if reader.canRead():
                    resolved_frame_paths.append(str(path))
                else:
                    unreadable_count += 1
                    if len(details) < 20:
                        details.append(f"{path}: {reader.errorString()}")
                if progress is not None and total_scanned % 100 == 0:
                    progress(total_scanned, len(resolved_frame_paths))
            _check_validation_cancelled(cancelled)
            if progress is not None:
                progress(total_scanned, len(resolved_frame_paths))
        except MediaSourceValidationCancelled:
            raise
        except Exception as exc:
            logger.exception("Failed to check the frozen sequence: %s", spec.path)
            return MediaSourceValidation(
                spec=spec,
                status=SOURCE_STATUS_ERROR,
                message=translate(
                    "CaptureMessages",
                    "Не удалось проверить замороженную последовательность: {exc}",
                ).format(exc=exc),
                frame_count=len(resolved_frame_paths),
                total_scanned=total_scanned,
                unreadable_count=unreadable_count,
                resolved_frame_paths=tuple(str(path) for path in spec.resolved_frame_paths),
                details=details,
            )
        if unreadable_count:
            return MediaSourceValidation(
                spec=spec,
                status=SOURCE_STATUS_ERROR,
                message=translate(
                    "CaptureMessages",
                    "Замороженная последовательность содержит отсутствующие или нечитаемые "
                    "кадры",
                ),
                frame_count=len(resolved_frame_paths),
                total_scanned=total_scanned,
                unreadable_count=unreadable_count,
                resolved_frame_paths=tuple(str(path) for path in spec.resolved_frame_paths),
                details=details,
            )
        return MediaSourceValidation(
            spec=spec,
            status=SOURCE_STATUS_VALID,
            message="OK",
            frame_count=len(resolved_frame_paths),
            total_scanned=total_scanned,
            resolved_frame_paths=tuple(resolved_frame_paths),
        )

    try:
        for path in iterator:
            _check_validation_cancelled(cancelled)
            if path.is_dir():
                if not spec.recursive:
                    skipped_subfolders += 1
                continue
            if not path.is_file():
                continue
            total_scanned += 1
            suffix = path.suffix.lower()
            if suffix not in SUPPORTED_IMAGE_SUFFIXES:
                unsupported_count += 1
            else:
                reader = QImageReader(str(path))
                if reader.canRead():
                    frame_count += 1
                    resolved_frame_paths.append(str(path))
                else:
                    unreadable_count += 1
                    if len(details) < 20:
                        details.append(f"{path}: {reader.errorString()}")
            if progress is not None and total_scanned % 100 == 0:
                progress(total_scanned, frame_count)
    except MediaSourceValidationCancelled:
        raise
    except Exception as exc:
        logger.exception("Failed to scan the source folder: %s", spec.path)
        return MediaSourceValidation(
            spec=spec,
            status=SOURCE_STATUS_ERROR,
            message=translate(
                "CaptureMessages",
                "Не удалось просканировать папку: {exc}",
            ).format(exc=exc),
            frame_count=frame_count,
            total_scanned=total_scanned,
            unsupported_count=unsupported_count,
            unreadable_count=unreadable_count,
            skipped_subfolders=skipped_subfolders,
            resolved_frame_paths=tuple(resolved_frame_paths),
            details=details,
        )

    _check_validation_cancelled(cancelled)
    if progress is not None:
        progress(total_scanned, frame_count)

    if total_scanned == 0:
        return MediaSourceValidation(
            spec=spec,
            status=SOURCE_STATUS_ERROR,
            message=translate("CaptureMessages", "Папка пуста"),
            total_scanned=total_scanned,
            skipped_subfolders=skipped_subfolders,
            resolved_frame_paths=tuple(resolved_frame_paths),
        )
    if frame_count <= 0:
        return MediaSourceValidation(
            spec=spec,
            status=SOURCE_STATUS_ERROR,
            message=translate("CaptureMessages", "Нет поддерживаемых изображений"),
            total_scanned=total_scanned,
            unsupported_count=unsupported_count,
            unreadable_count=unreadable_count,
            skipped_subfolders=skipped_subfolders,
            resolved_frame_paths=tuple(resolved_frame_paths),
            details=details,
        )
    if strict_folder_contents and unsupported_count:
        return MediaSourceValidation(
            spec=spec,
            status=SOURCE_STATUS_ERROR,
            message=translate(
                "CaptureMessages",
                "В папке есть неподдерживаемые файлы: {unsupported_count}",
            ).format(unsupported_count=unsupported_count),
            frame_count=frame_count,
            total_scanned=total_scanned,
            unsupported_count=unsupported_count,
            unreadable_count=unreadable_count,
            skipped_subfolders=skipped_subfolders,
            resolved_frame_paths=tuple(resolved_frame_paths),
            details=details,
        )
    status = SOURCE_STATUS_WARNING if unreadable_count else SOURCE_STATUS_VALID
    message = "OK" if status == SOURCE_STATUS_VALID else translate(
        "CaptureMessages",
        "Есть нечитаемые изображения",
    )
    return MediaSourceValidation(
        spec=spec,
        status=status,
        message=message,
        frame_count=frame_count,
        total_scanned=total_scanned,
        unsupported_count=unsupported_count,
        unreadable_count=unreadable_count,
        skipped_subfolders=skipped_subfolders,
        resolved_frame_paths=tuple(
            str(path)
            for path in sort_paths((Path(path) for path in resolved_frame_paths), spec.sort)
        ),
        details=details,
    )


def _validate_video_file(spec: MediaSourceSpec, *, backend: str) -> MediaSourceValidation:
    path = Path(spec.path)
    if path.suffix.lower() not in SUPPORTED_VIDEO_SUFFIXES:
        return MediaSourceValidation(
            spec=spec,
            status=SOURCE_STATUS_ERROR,
            message=translate(
                "CaptureMessages",
                "Формат видео не поддерживается: {suffix}",
            ).format(suffix=path.suffix or path.name),
        )
    try:
        import cv2
    except Exception as exc:
        return MediaSourceValidation(
            spec=spec,
            status=SOURCE_STATUS_ERROR,
            message=translate(
                "CaptureMessages",
                "OpenCV недоступен для проверки видео: {exc}",
            ).format(exc=exc),
        )

    capture = None
    try:
        backend_id = _resolve_cv2_backend(cv2, backend)
        capture = (
            cv2.VideoCapture(str(path))
            if backend_id == cv2.CAP_ANY
            else cv2.VideoCapture(str(path), backend_id)
        )
        if not capture or not capture.isOpened():
            return MediaSourceValidation(
                spec=spec,
                status=SOURCE_STATUS_ERROR,
                message=translate("CaptureMessages", "Видео не открылось через OpenCV"),
            )
        frame_count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        fps = _metadata_float(capture.get(cv2.CAP_PROP_FPS), default=0.0)
        width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        if frame_count <= 0:
            return MediaSourceValidation(
                spec=spec,
                status=SOURCE_STATUS_ERROR,
                message=translate("CaptureMessages", "Видео открылось, но кадры не найдены"),
            )
        return MediaSourceValidation(
            spec=spec,
            status=SOURCE_STATUS_VALID,
            message="OK",
            frame_count=frame_count,
            total_scanned=1,
            duration_seconds=(frame_count / fps) if fps > 0 else 0.0,
            fps=fps,
            width=width,
            height=height,
        )
    except Exception as exc:
        logger.exception("Failed to check the video source: %s", spec.path)
        return MediaSourceValidation(
            spec=spec,
            status=SOURCE_STATUS_ERROR,
            message=translate("CaptureMessages", "Ошибка проверки видео: {exc}").format(exc=exc),
        )
    finally:
        if capture is not None:
            capture.release()


def _resolve_cv2_backend(cv2, backend_name: str):
    normalized = str(backend_name or "auto").strip().lower()
    names = {"auto": "CAP_ANY", "msmf": "CAP_MSMF", "dshow": "CAP_DSHOW",
             "ffmpeg": "CAP_FFMPEG", "gstreamer": "CAP_GSTREAMER"}
    if normalized not in names or not hasattr(cv2, names[normalized]):
        raise ValueError(f"Unsupported video backend: {backend_name!r}")
    return getattr(cv2, names[normalized])


def _metadata_int(value: object, *, default: int) -> int:
    if value is None:
        return default
    if isinstance(value, bool):
        raise ValueError("Media source metadata must be an integer, not boolean")
    try:
        result = int(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Media source metadata must be an integer") from exc
    if result < 0 or (not isinstance(value, str) and result != value):
        raise ValueError("Media source metadata must be a non-negative integer")
    return result


def _metadata_float(value: object, *, default: float) -> float:
    if value is None:
        return default
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Media source metadata must be a finite number") from exc
    if isinstance(value, bool) or not math.isfinite(result) or result < 0:
        raise ValueError("Media source metadata must be a finite non-negative number")
    return result


def _natural_sort_key(value: str) -> tuple[object, ...]:
    parts = re.split(r"(\d+)", value.lower())
    return tuple(int(part) if part.isdigit() else part for part in parts)


def _format_duration(seconds: float) -> str:
    if seconds <= 0:
        return ""
    total_seconds = int(round(seconds))
    minutes, seconds = divmod(total_seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}"
    return f"{minutes:02d}:{seconds:02d}"


def _format_fps(fps: float) -> str:
    if fps <= 0:
        return ""
    return f"{fps:.2f}".rstrip("0").rstrip(".") + " fps"
