"""Model for managing frames and storing them."""

import logging
import bisect
import time
from collections import OrderedDict
from dataclasses import replace
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Iterable, List, Optional

import numpy as np
from PySide6.QtCore import QCoreApplication, QObject, Signal, QTimer
from PySide6.QtGui import QImage, QPixmap

from .frame_store import CapturedFrameStore, FrameEncoding
from .frame_store_lifetime import retain_frame_store
from .timeline_session_state import TimelineSessionState, remap_reordered_frame
from utils.app_paths import get_runtime_file
from .external_sources import (
    SOURCE_KIND_IMAGE_FILE,
    SOURCE_KIND_IMAGE_FOLDER,
    SOURCE_KIND_VIDEO_FILE,
    SUPPORTED_IMAGE_SUFFIXES,
    SUPPORTED_VIDEO_SUFFIXES,
    MediaSourceSpec,
    TimelineMediaClip,
    media_asset_id,
    normalize_media_source_specs,
    supported_images_from_directory,
)
from .temporal_identity import (
    TimelineMappingService,
    SourceFrameRef,
    new_media_asset_id,
    new_media_asset_revision_id,
    new_timeline_clip_id,
    new_timeline_id,
)

logger = logging.getLogger(__name__)
_FRAME_FETCH_SLOW_MS = 40.0


def _elapsed_ms(start: float) -> float:
    return (time.perf_counter() - start) * 1000.0


def _path_label(path: object) -> str:
    value = str(path or "").strip()
    if not value:
        return ""
    return Path(value).name or value


class _FrameSource:
    def get_frame_path(self, frame_index: int) -> Path | None:
        """Resolve an image member without opening it; video has no image path."""
        raise NotImplementedError

    def get_total_frames(self) -> int:
        raise NotImplementedError

    def get_frame(self, frame_index: int) -> Optional[QPixmap]:
        raise NotImplementedError


class _ImageSequenceSource(_FrameSource):
    def __init__(
        self,
        source_path: Path,
        *,
        recursive: bool = False,
        sort_mode: str = "natural_name",
        resolved_frames: Iterable[Path] | None = None,
    ):
        self._frames = (
            list(resolved_frames)
            if resolved_frames is not None
            else supported_images_from_directory(
                source_path,
                recursive=recursive,
                sort_mode=sort_mode,
            )
        )
        if not self._frames:
            raise ValueError(
                QCoreApplication.translate(
                    "CaptureMessages",
                    "Папка не содержит поддерживаемых изображений: {path_label}",
                ).format(path_label=_path_label(source_path))
            )

    def get_total_frames(self) -> int:
        return len(self._frames)

    def get_frame_path(self, frame_index: int) -> Path | None:
        return self._frames[frame_index] if 0 <= frame_index < len(self._frames) else None

    def get_frame(self, frame_index: int) -> Optional[QPixmap]:
        if 0 <= frame_index < len(self._frames):
            image = QImage(str(self._frames[frame_index]))
            if image.isNull():
                return None
            return QPixmap.fromImage(image)
        return None


class _ImageFilesSource(_FrameSource):
    def __init__(self, image_paths: List[Path]):
        self._frames = list(image_paths)
        if not self._frames:
            raise ValueError(QCoreApplication.translate(
                "CaptureMessages",
                "Не выбраны поддерживаемые изображения",
            ))
        unsupported = [
            str(path)
            for path in self._frames
            if path.suffix.lower() not in SUPPORTED_IMAGE_SUFFIXES
        ]
        if unsupported:
            raise ValueError(
                QCoreApplication.translate(
                    "CaptureMessages",
                    "Неподдерживаемые файлы изображений: ",
                ) + "; ".join(unsupported)
            )

    def get_total_frames(self) -> int:
        return len(self._frames)

    def get_frame_path(self, frame_index: int) -> Path | None:
        return self._frames[frame_index] if 0 <= frame_index < len(self._frames) else None

    def get_frame(self, frame_index: int) -> Optional[QPixmap]:
        if 0 <= frame_index < len(self._frames):
            image = QImage(str(self._frames[frame_index]))
            if image.isNull():
                logger.error(
                    "Failed to read an image from the frame source: %s",
                    self._frames[frame_index],
                )
                return None
            return QPixmap.fromImage(image)
        return None


class _VideoFileSource(_FrameSource):
    def get_frame_path(self, frame_index: int) -> Path | None:
        return None

    def __init__(self, source_path: Path, *, frame_count: int):
        self._source_path = source_path
        self._frame_count = max(0, int(frame_count or 0))
        if self._frame_count <= 0:
            raise ValueError(
                QCoreApplication.translate(
                    "CaptureMessages",
                    "Для видеоисточника нет метаданных о кадрах. Подключайте видео через "
                    "асинхронный импорт SourceController.",
                )
            )

    def get_total_frames(self) -> int:
        return max(0, self._frame_count)

    def get_frame(self, frame_index: int) -> Optional[QPixmap]:
        logger.debug(
            "Synchronous video frame request skipped: source=%s frame=%s",
            _path_label(self._source_path),
            frame_index,
        )
        return None


class _CompositeFrameSource(_FrameSource):
    def __init__(self, sources: List[_FrameSource]):
        self._sources = [source for source in sources if source.get_total_frames() > 0]
        if not self._sources:
            raise ValueError(QCoreApplication.translate(
                "CaptureMessages",
                "Выбранные источники не содержат кадров",
            ))

        self._frame_offsets: List[int] = []
        total = 0
        for source in self._sources:
            total += source.get_total_frames()
            self._frame_offsets.append(total)

    def get_total_frames(self) -> int:
        return self._frame_offsets[-1] if self._frame_offsets else 0

    def get_frame_path(self, frame_index: int) -> Path | None:
        if not 0 <= frame_index < self.get_total_frames():
            return None
        source_index = bisect.bisect_right(self._frame_offsets, frame_index)
        offset = 0 if source_index == 0 else self._frame_offsets[source_index - 1]
        return self._sources[source_index].get_frame_path(frame_index - offset)

    def get_frame(self, frame_index: int) -> Optional[QPixmap]:
        if frame_index < 0 or frame_index >= self.get_total_frames():
            return None
        source_index = bisect.bisect_right(self._frame_offsets, frame_index)
        previous_offset = 0 if source_index == 0 else self._frame_offsets[source_index - 1]
        return self._sources[source_index].get_frame(frame_index - previous_offset)


class _FrameSliceSource(_FrameSource):
    def __init__(self, source: _FrameSource, start_frame: int, frame_count: int):
        self._source = source
        self._start_frame = max(0, int(start_frame))
        self._frame_count = max(0, int(frame_count))

    def get_total_frames(self) -> int:
        return self._frame_count

    def get_frame_path(self, frame_index: int) -> Path | None:
        if 0 <= frame_index < self._frame_count:
            return self._source.get_frame_path(self._start_frame + frame_index)
        return None

    def get_frame(self, frame_index: int) -> Optional[QPixmap]:
        if 0 <= frame_index < self._frame_count:
            return self._source.get_frame(self._start_frame + int(frame_index))
        return None


def _frame_source_from_spec(spec: MediaSourceSpec) -> _FrameSource:
    path = Path(spec.path)
    if not path.exists():
        raise FileNotFoundError(QCoreApplication.translate(
            "CaptureMessages",
            "Источник кадров не найден: {path}",
        ).format(path=path))
    if path.is_dir() or spec.kind == SOURCE_KIND_IMAGE_FOLDER:
        resolved_frames = (
            [Path(frame_path) for frame_path in spec.resolved_frame_paths]
            if spec.resolved_frame_paths
            else None
        )
        source = _ImageSequenceSource(
            path,
            recursive=spec.recursive,
            sort_mode=spec.sort,
            resolved_frames=resolved_frames,
        )
    else:
        if not path.is_file():
            raise ValueError(QCoreApplication.translate(
                "CaptureMessages",
                "Источник кадров не является файлом или папкой: {path}",
            ).format(path=path))

        suffix = path.suffix.lower()
        if spec.kind == SOURCE_KIND_IMAGE_FILE or suffix in SUPPORTED_IMAGE_SUFFIXES:
            source = _ImageFilesSource([path])
        elif spec.kind == SOURCE_KIND_VIDEO_FILE or suffix in SUPPORTED_VIDEO_SUFFIXES:
            source = _VideoFileSource(path, frame_count=spec.frame_count)
        else:
            raise ValueError(QCoreApplication.translate(
                "CaptureMessages",
                "Неподдерживаемый файл источника кадров: {path}",
            ).format(path=path))

    if spec.source_start_frame > 0 or spec.segment_frame_count > 0:
        segment_count = spec.segment_frame_count or source.get_total_frames() - spec.source_start_frame
        segment_end = spec.source_start_frame + segment_count
        if segment_count <= 0 or segment_end > source.get_total_frames():
            raise ValueError(
                QCoreApplication.translate(
                    "CaptureMessages",
                    "Сегмент источника выходит за пределы файла: {path_label} "
                    "[{source_start_frame}, {segment_end})",
                ).format(
                    path_label=_path_label(spec.path),
                    source_start_frame=spec.source_start_frame,
                    segment_end=segment_end,
                )
            )
        return _FrameSliceSource(
            source,
            spec.source_start_frame,
            segment_count,
        )
    return source


class FrameManager(QObject):
    """Manages the collection of captured frames."""

    # Signals
    frame_added = Signal(int)  # frame_number
    frames_cleared = Signal()
    frame_count_changed = Signal(int)  # new_count
    current_frame_changed = Signal(int)  # frame_index
    timeline_revision_changed = Signal(object)
    storage_failed = Signal(str)
    storage_settled = Signal()
    storage_frame_ready = Signal(int)

    def __init__(self, parent=None):
        # A standalone manager also needs a Qt owner: its active timer must not
        # be garbage-collected on a background encoder thread.
        super().__init__(parent if parent is not None else QCoreApplication.instance())

        # Frame data
        self._captured_frames: list[int] = []
        self._frame_store = CapturedFrameStore()
        self._storage_encoding = FrameEncoding()
        self._storage_output_dir = None
        self._storage_memory_limit_mb = 1024
        self._storage_finishing = False
        self._storage_timer = QTimer(self)
        self._storage_timer.setInterval(100)
        self._storage_timer.timeout.connect(self._poll_storage)
        self._frame_timestamps: List[datetime] = []
        self._frame_metadata: List[dict] = []
        self._current_frame = 0
        self._frame_source: Optional[_FrameSource] = None
        self._frame_cache: "OrderedDict[int, QPixmap]" = OrderedDict()
        self._cache_bytes = 0
        self._frame_image_cache: "OrderedDict[int, QImage]" = OrderedDict()
        self._image_cache_bytes = 0
        self._external_cache_lru: "OrderedDict[tuple[str, int], None]" = OrderedDict()
        self._cache_max_bytes = 0
        self._cache_flush_threshold = 0.8
        self._cache_auto_flush = True
        self._last_external_source_error = ""
        self._timeline_media_clips: list[TimelineMediaClip] = []
        self._timeline_frame_sources: list[_FrameSource] = []
        self._timeline_source_specs: list[MediaSourceSpec] = []
        self._clip_groups: list[dict] = []
        self._external_source_generation = 0
        self._timeline_id = new_timeline_id()
        self._timeline_revision = 0
        self._session_history_epoch = 0
        self._time_map_cache = None
        self._captured_asset_id = new_media_asset_id()
        self._captured_asset_revision_id = new_media_asset_revision_id()
        self._captured_clip_id = new_timeline_clip_id()
        self._captured_source_start_frame = 0

    @property
    def frame_timestamps(self) -> List[datetime]:
        """Returns the list of frame timestamps."""
        return self._frame_timestamps

    @property
    def current_frame(self) -> int:
        """Returns the current frame number."""
        return self._current_frame

    @property
    def external_source_generation(self) -> int:
        return self._external_source_generation

    @property
    def timeline_id(self) -> str:
        return self._timeline_id

    @property
    def timeline_revision(self) -> int:
        return self._timeline_revision

    @property
    def source_session(self) -> tuple[str, int]:
        """A new value once frames are captured, imported or cleared.

        Timeline edits keep it: the project history counts and undoes them.
        """
        return self._timeline_id, self._session_history_epoch

    def iter_placement_clips(self):
        """Detached rows for one revision, including a live recording's synthetic clip."""
        for clip in self._timeline_media_clips:
            yield clip.to_dict()
        if not self._timeline_media_clips and self._captured_frames:
            yield {
                "clip_id": self._captured_clip_id,
                "asset_id": self._captured_asset_id,
                "asset_revision_id": self._captured_asset_revision_id,
                "start_frame": 0,
                "end_frame": len(self._captured_frames) - 1,
                "frame_count": len(self._captured_frames),
                "source_start_frame": self._captured_source_start_frame,
                "label": "",
                "derived_from_clip_id": "",
            }

    def timeline_mapping_service(self) -> TimelineMappingService:
        return TimelineMappingService(
            timeline_id=self._timeline_id,
            timeline_revision=self._timeline_revision,
            clips=self.iter_placement_clips(),
            time_map=self.get_timeline_time_map(),
        )

    def restore_timeline_identity(self, timeline_id: str, revision: int) -> None:
        normalized_id = str(timeline_id or "").strip()
        if not normalized_id:
            raise ValueError("timeline_id must not be empty.")
        normalized_revision = int(revision)
        if normalized_revision < 0:
            raise ValueError("timeline revision must be non-negative.")
        self._timeline_id = normalized_id
        self._timeline_revision = normalized_revision
        self._session_history_epoch += 1
        self._time_map_cache = None
        self.timeline_revision_changed.emit(
            {
                "timeline_id": self._timeline_id,
                "timeline_revision": self._timeline_revision,
                "reason": "timeline_identity_restored",
            }
        )

    def _bump_timeline_revision(self, reason: str) -> None:
        from .clip_groups import retain_clip_groups
        self._clip_groups = retain_clip_groups(self._clip_groups, self.get_timeline_media_clips())
        if reason not in {"delete_captured_frame_ranges", "delete_external_frame_ranges",
                          "reorder_media_clips", "restore_session_edit", "clip_groups_changed",
                          "insert_media_clip", "replace_media_clip_source", "describe_media_clip"}:
            self._session_history_epoch += 1
        self._time_map_cache = None
        self._timeline_revision += 1
        logger.info(
            "frame_manager.timeline_revision.bump timeline_id=%s revision=%s reason=%s",
            self._timeline_id,
            self._timeline_revision,
            reason,
        )
        self.timeline_revision_changed.emit(
            {
                "timeline_id": self._timeline_id,
                "timeline_revision": self._timeline_revision,
                "reason": str(reason or "timeline_changed"),
            }
        )

    def _bump_external_source_generation(self, reason: str) -> None:
        self._time_map_cache = None
        self._external_source_generation += 1
        logger.debug(
            "frame_manager.external_source_generation.bump generation=%s reason=%s",
            self._external_source_generation,
            reason,
        )

    @current_frame.setter
    def current_frame(self, value: int):
        """Sets the current frame number."""
        if 0 <= value < self.get_frame_count():
            old_frame = self._current_frame
            self._current_frame = value
            if old_frame != value:
                self.current_frame_changed.emit(value)

    def get_current_frame_number(self) -> int:
        """Returns the current frame number."""
        return self._current_frame

    def set_current_frame(self, frame_index: int) -> bool:
        """Sets the current frame by index.

        Args:
            frame_index: Frame index

        Returns:
            True if the frame was set successfully, False otherwise
        """
        if 0 <= frame_index < self.get_frame_count():
            old_frame = self._current_frame
            self._current_frame = frame_index
            if old_frame != frame_index:
                self.current_frame_changed.emit(frame_index)
            return True
        return False

    @property
    def total_frames(self) -> int:
        """Returns the total number of frames."""
        return self.get_frame_count()

    def add_frame(self, pixmap: QPixmap, metadata: Optional[dict] = None) -> int:
        """Adds a new frame.

        Args:
            pixmap: Frame to add

        Returns:
            Number of the added frame
        """
        if pixmap.isNull():
            raise ValueError("Cannot retain an empty capture frame")
        return self._append_frame_image(pixmap.toImage(), metadata, self._storage_encoding)

    def add_derived_frame(self, image: QImage, metadata: Optional[dict] = None) -> int:
        """Append an edited still as lossless PNG that keeps its alpha channel.

        Series encoding settings describe how screen pixels are recorded; an
        explicit edit (transparency, a mask) must not be re-encoded by them.
        The frame is appended, so earlier SourceFrameRef ordinals stay intact.
        """
        if not isinstance(image, QImage) or image.isNull():
            raise ValueError("Cannot retain an empty derived frame")
        encoding = replace(
            self._storage_encoding, fmt="PNG", strip_alpha=False,
            grayscale=False, channel="none",
        )
        return self._append_frame_image(image, metadata, encoding)

    def _append_frame_image(self, image: QImage, metadata: Optional[dict], encoding) -> int:
        if self._frame_source is not None:
            raise RuntimeError("External timeline replacement requires an explicit Capture operation")
        if not self._frame_store.accepting:
            self.begin_storage_series()
        retain_frame_store(self._frame_store, self)
        key = self._frame_store.append(image, encoding)
        self._captured_frames.append(key)
        self._storage_timer.start()
        self._frame_timestamps.append(datetime.now())
        self._frame_metadata.append(deepcopy(metadata or {}))

        frame_number = len(self._captured_frames) - 1

        # Emit signals
        self._bump_timeline_revision("captured_frame_added")
        self.frame_added.emit(frame_number)
        self.frame_count_changed.emit(self.total_frames)

        logger.debug(f"Added frame {frame_number}, total frames: {self.total_frames}")
        return frame_number

    def recorded_timeline_snapshot(self):
        """Detach exact accepted frames; the writer never reads this manager."""
        frames = []
        directories = set()
        for index, key in enumerate(self._captured_frames):
            path = self._frame_store.state(key)["path"]
            directories.add(Path(path).parent)
            frames.append({"path": path, "series_root": str(Path(path).parent),
                "timestamp": self._frame_timestamps[index].isoformat(),
                "metadata": deepcopy(self._frame_metadata[index]),
                "source_frame_ref": SourceFrameRef(self._captured_asset_id,
                    self._captured_asset_revision_id, self._captured_source_start_frame + index).to_dict()})
        sidecars = []
        for directory in sorted(directories):
            # Only the explicit series directories belong to this snapshot.
            for path in sorted(directory.rglob("*")):
                if path.is_file() and path.suffix.lower() in {".json", ".jsonl", ".md", ".txt"}:
                    sidecars.append({"path": str(path), "series_root": str(directory)})
        return ({"asset_id": self._captured_asset_id,
            "asset_revision_id": self._captured_asset_revision_id,
            "clip_id": self._captured_clip_id,
            "source_start_frame": self._captured_source_start_frame,
            "frames": frames, "sidecars": sidecars},
            self._frame_store.retain_snapshot(tuple(self._captured_frames)))

    def replace_external_with_captured_frame(self, pixmap, metadata=None):
        """Admit the replacement before releasing an external timeline."""
        if not self.has_external_source():
            return self.add_frame(pixmap, metadata)
        candidate = CapturedFrameStore(memory_limit_mb=self._storage_memory_limit_mb)
        candidate.begin(self._storage_output_dir or get_runtime_file("screen_selector", "capture", "captures"))
        try:
            key = candidate.append(pixmap.toImage(), self._storage_encoding)
        except BaseException:
            candidate.close()
            raise
        previous = self._frame_store
        self.clear_frames()
        previous.close()
        self._frame_store = candidate
        retain_frame_store(candidate, self)
        self._captured_frames = [key]
        self._frame_timestamps = [datetime.now()]
        self._frame_metadata = [deepcopy(metadata or {})]
        self._storage_timer.start()
        self._bump_timeline_revision("captured_frame_replaced_external")
        self.frame_added.emit(0)
        self.frame_count_changed.emit(1)
        return 0

    def restore_recorded_timeline(self, state, *, current_image=None):
        """Commit a worker-verified series while keeping original identity."""
        payload = state.recorded
        candidate = CapturedFrameStore(memory_limit_mb=self._storage_memory_limit_mb)
        keys = candidate.restore_files([item["path"] for item in payload["frames"]],
            cached_index=state.current_frame, cached_image=current_image)
        previous = self._frame_store
        self.clear_frames()
        previous.close()
        self._frame_store = candidate
        self._captured_frames = keys
        self._frame_timestamps = [datetime.fromisoformat(item["timestamp"]) for item in payload["frames"]]
        self._frame_metadata = [deepcopy(item["metadata"]) for item in payload["frames"]]
        self._captured_asset_id = payload["asset_id"]
        self._captured_asset_revision_id = payload["asset_revision_id"]
        self._captured_clip_id = payload["clip_id"]
        self._captured_source_start_frame = payload["source_start_frame"]
        self._current_frame = state.current_frame
        self.restore_timeline_identity(state.timeline_id, state.timeline_revision)
        self.frame_count_changed.emit(len(self._captured_frames))
        self._current_frame = state.current_frame
        self.current_frame_changed.emit(self._current_frame)

    def get_frame(self, frame_number: int) -> Optional[QPixmap]:
        """Returns a frame by number.

        Args:
            frame_number: Frame number

        Returns:
            Frame, or None if the number is invalid
        """
        fetch_started = time.perf_counter()
        if self._frame_source is not None:
            cache_hit = int(frame_number) in self._frame_cache
            frame = self._get_frame_from_source(frame_number)
            self._log_frame_fetch_timing(
                frame_number,
                source="external_source",
                elapsed_ms=_elapsed_ms(fetch_started),
                frame=frame,
                cache_hit=cache_hit,
            )
            return frame
        if 0 <= frame_number < len(self._captured_frames):
            image = self._frame_store.image(self._captured_frames[frame_number])
            frame = QPixmap.fromImage(image) if image is not None else None
            self._log_frame_fetch_timing(
                frame_number, source="automatic_storage",
                elapsed_ms=_elapsed_ms(fetch_started), frame=frame, cache_hit=False,
            )
            return frame
        self._log_frame_fetch_timing(
            frame_number,
            source="invalid",
            elapsed_ms=_elapsed_ms(fetch_started),
            frame=None,
            cache_hit=False,
        )
        return None

    def _log_frame_fetch_timing(
        self,
        frame_number: int,
        *,
        source: str,
        elapsed_ms: float,
        frame: Optional[QPixmap],
        cache_hit: bool,
        encoded_bytes: int = 0,
    ) -> None:
        pixmap_size = (
            f"{frame.width()}x{frame.height()}"
            if frame is not None and not frame.isNull()
            else "null"
        )
        log_method = logger.warning if elapsed_ms >= _FRAME_FETCH_SLOW_MS else logger.debug
        log_method(
            "frame_fetch.done frame=%s source=%s cache_hit=%s pixmap=%s "
            "encoded_bytes=%s elapsed_ms=%.1f cache_entries=%s cache_bytes=%s",
            frame_number,
            source,
            cache_hit,
            pixmap_size,
            int(encoded_bytes or 0),
            elapsed_ms,
            len(self._frame_cache),
            self._cache_bytes,
        )

    def get_current_frame(self) -> Optional[QPixmap]:
        """Returns the current frame."""
        return self.get_frame(self._current_frame)

    def get_frame_metadata(self, frame_number: int) -> dict:
        if self._frame_source is not None:
            return {}
        if 0 <= frame_number < len(self._frame_metadata):
            return dict(self._frame_metadata[frame_number] or {})
        return {}

    def get_current_frame_metadata(self) -> dict:
        return self.get_frame_metadata(self._current_frame)

    def get_frame_array(
        self, frame_number: int, color_format: str = "bgr"
    ) -> Optional[np.ndarray]:
        if self._is_uncached_video_frame(frame_number):
            self._record_uncached_video_access(frame_number, "get_frame_array")
            return None
        pixmap = self.get_frame(frame_number)
        if pixmap is None or pixmap.isNull():
            return None
        return self._pixmap_to_numpy(pixmap, color_format)

    def get_current_frame_array(
        self, color_format: str = "bgr"
    ) -> Optional[np.ndarray]:
        pixmap = self.get_current_frame()
        if pixmap is None or pixmap.isNull():
            return None
        return self._pixmap_to_numpy(pixmap, color_format)

    def get_captured_frame_array(
        self,
        source_frame_ordinal: int,
        color_format: str = "bgr",
        *,
        asset_id: str,
        asset_revision_id: str,
    ) -> Optional[np.ndarray]:
        """Resolve a frozen source ordinal against the retained capture buffer."""
        if (
            self._frame_source is not None
            or asset_id != self._captured_asset_id
            or asset_revision_id != self._captured_asset_revision_id
        ):
            return None
        start = self._captured_source_start_frame
        image = self.get_frame_array(int(source_frame_ordinal) - start, color_format)
        if (
            start != self._captured_source_start_frame
            or asset_id != self._captured_asset_id
            or asset_revision_id != self._captured_asset_revision_id
            or self._frame_source is not None
        ):
            return None
        return image

    def get_frames_array(
        self,
        start: int = 0,
        end: Optional[int] = None,
        step: int = 1,
        color_format: str = "bgr",
    ) -> List[np.ndarray]:
        if end is None or end > self.total_frames:
            end = self.total_frames
        result: List[np.ndarray] = []
        for i in range(start, end, step):
            frame = self.get_frame_array(i, color_format)
            if frame is not None:
                result.append(frame)
        return result

    def clear_frames(self, *, keep_storage=False):
        """Clears all frames."""
        self.clear_external_source()
        self._captured_frames.clear()
        self._frame_store.clear(reset_series=not keep_storage)
        self._frame_timestamps.clear()
        self._frame_metadata.clear()
        self._current_frame = 0
        self._clear_external_frame_caches()
        self._captured_asset_id = new_media_asset_id()
        self._captured_asset_revision_id = new_media_asset_revision_id()
        self._captured_clip_id = new_timeline_clip_id()
        self._captured_source_start_frame = 0
        self._bump_timeline_revision("captured_frames_cleared")

        # Emit signals
        self.frames_cleared.emit()
        self.frame_count_changed.emit(0)

        logger.info("All frames cleared")

    def get_frame_timestamp(self, frame_number: int) -> Optional[datetime]:
        """Returns a frame's timestamp.

        Args:
            frame_number: Frame number

        Returns:
            Timestamp, or None if the number is invalid
        """
        if 0 <= frame_number < len(self._frame_timestamps):
            return self._frame_timestamps[frame_number]
        return None

    def get_recording_duration(self) -> float:
        """Returns the recording duration in seconds.

        Returns:
            Recording duration, or 0 if there are no frames
        """
        if len(self._frame_timestamps) < 2:
            return 0.0

        start_time = self._frame_timestamps[0]
        end_time = self._frame_timestamps[-1]
        return (end_time - start_time).total_seconds()

    def get_frame_count(self) -> int:
        """Returns the number of frames.

        Returns:
            Number of frames
        """
        if self._frame_source is not None:
            return self._frame_source.get_total_frames()
        return len(self._captured_frames)

    def set_frames_from_list(
        self, frames: List[QPixmap], timestamps: Optional[List[datetime]] = None
    ):
        """Sets frames from a list (for loading from a file).

        Args:
            frames: List of frames
            timestamps: List of timestamps (optional)
        """
        self.clear_frames()
        for frame in frames:
            self.add_frame(frame)
        if timestamps and len(timestamps) == len(frames):
            self._frame_timestamps = timestamps.copy()
        else:
            # Generate timestamps using the current time
            current_time = datetime.now()
            self._frame_timestamps = [current_time for _ in frames]

        self._current_frame = 0

        # Emit signals
        self._captured_asset_id = new_media_asset_id()
        self._captured_asset_revision_id = new_media_asset_revision_id()
        self._captured_clip_id = new_timeline_clip_id()
        self._captured_source_start_frame = 0
        self._bump_timeline_revision("captured_frames_replaced")
        self.frame_count_changed.emit(self.total_frames)

        logger.info(f"Loaded {len(frames)} frames")

    def set_external_source(
        self,
        source_path: str,
        size_mb: int,
        auto_flush: bool,
        flush_threshold: float,
    ) -> bool:
        return self.set_external_sources(
            [source_path],
            size_mb,
            auto_flush,
            flush_threshold,
        )

    def set_external_sources(
        self,
        source_paths: List[str],
        size_mb: int,
        auto_flush: bool,
        flush_threshold: float,
    ) -> bool:
        return self.set_external_media_sources(
            source_paths,
            size_mb,
            auto_flush,
            flush_threshold,
        )

    def set_external_media_sources(
        self,
        source_specs: Iterable[MediaSourceSpec | dict | str],
        size_mb: int,
        auto_flush: bool,
        flush_threshold: float,
    ) -> bool:
        self._last_external_source_error = ""
        specs = [
            spec
            for spec in normalize_media_source_specs(source_specs)
            if spec.enabled and spec.path
        ]
        if not specs:
            self._last_external_source_error = (
                QCoreApplication.translate(
                    "CaptureMessages",
                    "Не выбраны файлы или папки для источника кадров",
                )
            )
            logger.error(self._last_external_source_error)
            return False

        try:
            sources: list[_FrameSource] = []
            timeline_clips: list[TimelineMediaClip] = []
            start_frame = 0
            for source_index, spec in enumerate(specs):
                source = _frame_source_from_spec(spec)
                frame_count = source.get_total_frames()
                if frame_count <= 0:
                    raise ValueError(
                        QCoreApplication.translate(
                            "CaptureMessages",
                            "Источник не содержит кадров: {path}",
                        ).format(path=spec.path)
                    )
                end_frame = start_frame + frame_count - 1
                sources.append(source)
                timeline_clips.append(replace(
                    self._media_clip_for_spec(spec, source), source_index=source_index,
                    start_frame=start_frame, end_frame=end_frame))
                start_frame = end_frame + 1
            frame_source = sources[0] if len(sources) == 1 else _CompositeFrameSource(sources)
        except Exception as e:
            self._last_external_source_error = str(e)
            logger.exception("Error connecting the frame source: %s", e)
            return False
        self._frame_source = frame_source
        self._timeline_media_clips = timeline_clips
        self._timeline_frame_sources = sources
        self._timeline_source_specs = specs
        self._time_map_cache = None
        self._cache_max_bytes = max(1, int(size_mb)) * 1024 * 1024
        self._cache_auto_flush = bool(auto_flush)
        self._cache_flush_threshold = max(0.1, min(1.0, float(flush_threshold)))
        self._clear_external_frame_caches()
        self._current_frame = 0
        self._captured_frames.clear()
        self._frame_store.clear()
        self._frame_timestamps.clear()
        self._frame_metadata.clear()
        self.frames_cleared.emit()
        self.frame_count_changed.emit(self.get_frame_count())
        self._bump_external_source_generation("set_external_media_sources")
        self._bump_timeline_revision("set_external_media_sources")
        return True

    def clear_external_source(self):
        if self._frame_source is None:
            had_timeline = bool(self._timeline_media_clips or self._timeline_frame_sources)
            self._timeline_media_clips.clear()
            self._timeline_frame_sources.clear()
            self._timeline_source_specs.clear()
            self._clear_external_frame_caches()
            if had_timeline:
                self._bump_external_source_generation("clear_external_source_empty")
                self._session_history_epoch += 1
                self._time_map_cache = None
            return
        self._frame_source = None
        self._timeline_media_clips.clear()
        self._timeline_frame_sources.clear()
        self._timeline_source_specs.clear()
        self._clear_external_frame_caches()
        self._cache_max_bytes = 0
        self._current_frame = 0
        self._bump_external_source_generation("clear_external_source")
        self._session_history_epoch += 1
        self._time_map_cache = None

    def has_external_source(self) -> bool:
        return self._frame_source is not None

    def get_timeline_media_clips(self) -> list[dict[str, object]]:
        return [clip.to_dict() for clip in self._timeline_media_clips]

    def get_timeline_media_source_specs(self) -> tuple[MediaSourceSpec, ...]:
        return tuple(self._timeline_source_specs)

    def get_clip_groups(self) -> list[dict]:
        return list(self.iter_clip_groups())

    def iter_clip_groups(self):
        for group in self._clip_groups:
            yield deepcopy(group)

    def set_clip_groups(self, groups, *, restore=False) -> None:
        from .clip_groups import normalize_clip_groups
        normalized = normalize_clip_groups(groups, self.get_timeline_media_clips())
        if normalized == self._clip_groups:
            return
        self._clip_groups = normalized
        if not restore:
            self._bump_timeline_revision("clip_groups_changed")

    def get_timeline_time_map(self):
        from .media_timing import TimelineTimeMap
        if not self._timeline_media_clips:
            return None
        if self._time_map_cache is None:
            self._time_map_cache = TimelineTimeMap(
                clips=self.get_timeline_media_clips(),
                specs=self.get_timeline_media_source_specs(),
            )
        return self._time_map_cache

    def get_frame_duration_ns(self, frame_index: int) -> int | None:
        mapping = self.get_timeline_time_map()
        if mapping is not None:
            timing = mapping.frame_timing(frame_index)
            return timing.duration_ns if timing is not None else None
        index = int(frame_index)
        if 0 <= index < len(self._frame_timestamps) - 1:
            duration = round((self._frame_timestamps[index + 1] - self._frame_timestamps[index]).total_seconds() * 1_000_000_000)
            return duration if duration > 0 else None
        return None

    def capture_session_state(self) -> TimelineSessionState:
        return TimelineSessionState(
            self._timeline_id, self._session_history_epoch, self._frame_source,
            tuple(self._timeline_frame_sources), tuple(self._timeline_media_clips),
            tuple(self._timeline_source_specs), tuple(self._captured_frames),
            self._frame_store.retain_snapshot(self._captured_frames),
            tuple(self._frame_timestamps), tuple(deepcopy(self._frame_metadata)),
            (self._captured_asset_id, self._captured_asset_revision_id,
             self._captured_clip_id, self._captured_source_start_frame),
            self._current_frame, tuple(deepcopy(self._clip_groups)),
        )

    def validate_session_state(self, state: TimelineSessionState) -> None:
        if state.timeline_id != self._timeline_id or state.epoch != self._session_history_epoch:
            raise RuntimeError("Timeline history belongs to a replaced source session")
        self._frame_store.validate_retained_snapshot(state.retained_frames)

    def restore_session_state(self, state: TimelineSessionState) -> None:
        self.validate_session_state(state)
        self._frame_store.restore_retained_snapshot(state.retained_frames)
        self._frame_source = state.frame_source
        self._timeline_frame_sources = list(state.sources)
        self._timeline_media_clips = list(state.clips)
        self._timeline_source_specs = list(state.specs)
        self._clip_groups = list(deepcopy(state.clip_groups))
        self._captured_frames = list(state.captured_keys)
        self._frame_timestamps = list(state.timestamps)
        self._frame_metadata = list(deepcopy(state.metadata))
        (self._captured_asset_id, self._captured_asset_revision_id,
         self._captured_clip_id, self._captured_source_start_frame) = state.captured_identity
        self._current_frame = min(state.current_frame, max(0, self.get_frame_count() - 1))
        self._clear_external_frame_caches()
        self._bump_external_source_generation("restore_session_edit")
        self._bump_timeline_revision("restore_session_edit")
        self.frame_count_changed.emit(self.get_frame_count())
        self.current_frame_changed.emit(self._current_frame)

    def reorder_media_clip(self, clip_id: str, target_index: int) -> tuple:
        """Move an admitted clip before a slot; no source re-import or decode."""
        count = len(self._timeline_media_clips)
        old_index = next((i for i, clip in enumerate(self._timeline_media_clips)
                          if clip.clip_id == clip_id), -1)
        if old_index < 0 or not 0 <= int(target_index) <= count:
            raise ValueError("Invalid timeline clip or insertion position")
        target = int(target_index)
        if target in {old_index, old_index + 1}:
            return ()
        rows = list(zip(self._timeline_media_clips, self._timeline_frame_sources,
                        self._timeline_source_specs))
        moved = rows.pop(old_index)
        rows.insert(target - (target > old_index), moved)
        clips, segments = [], []
        offset = 0
        for clip, _source, _spec in rows:
            segments.append((clip.start_frame, clip.end_frame, offset))
            clips.append(replace(clip, start_frame=offset, end_frame=offset + clip.frame_count - 1))
            offset += clip.frame_count
        self._timeline_media_clips = clips
        self._timeline_frame_sources = [row[1] for row in rows]
        self._timeline_source_specs = [row[2] for row in rows]
        self._frame_source = _CompositeFrameSource(self._timeline_frame_sources)
        self._current_frame = remap_reordered_frame(self._current_frame, segments)
        self._clear_external_frame_caches()
        self._bump_external_source_generation("reorder_media_clips")
        self._bump_timeline_revision("reorder_media_clips")
        self.frame_count_changed.emit(self.get_frame_count())
        self.current_frame_changed.emit(self._current_frame)
        return tuple(segments)

    def _media_clip_for_spec(self, spec: MediaSourceSpec, source: "_FrameSource") -> TimelineMediaClip:
        frame_count = source.get_total_frames()
        if frame_count <= 0:
            raise ValueError(QCoreApplication.translate(
                "CaptureMessages",
                "Источник не содержит кадров: {path}",
            ).format(path=spec.path))
        return TimelineMediaClip(
            clip_id=spec.clip_id, asset_id=media_asset_id(spec),
            asset_revision_id=spec.asset_revision_id, source_index=0,
            source_kind=spec.kind, source_path=spec.path, start_frame=0,
            end_frame=frame_count - 1, frame_count=frame_count,
            label=spec.label or Path(spec.path).name or spec.path, recursive=spec.recursive,
            sort=spec.sort, source_start_frame=spec.source_start_frame,
            derived_from_clip_id=spec.derived_from_clip_id, fps=spec.fps,
            width=spec.width, height=spec.height, description=spec.description,
        )

    def _commit_media_rows(self, rows: list, reason: str) -> None:
        """Publish an edited clip list without re-importing unchanged sources."""
        clips = []
        offset = 0
        for index, (clip, _source, _spec) in enumerate(rows):
            clips.append(replace(clip, source_index=index, start_frame=offset,
                                 end_frame=offset + clip.frame_count - 1))
            offset += clip.frame_count
        self._timeline_media_clips = clips
        self._timeline_frame_sources = [row[1] for row in rows]
        self._timeline_source_specs = [row[2] for row in rows]
        self._frame_source = (self._timeline_frame_sources[0] if len(rows) == 1
                              else _CompositeFrameSource(self._timeline_frame_sources))
        self._clear_external_frame_caches()
        self._bump_external_source_generation(reason)
        self._bump_timeline_revision(reason)

    def insert_media_clip(self, spec: MediaSourceSpec, target_index: int) -> tuple:
        """Admit one new source as a clip before a slot.

        Existing clips keep their IDs, assets and source frames; only timeline
        positions after the slot shift. Returns the (old start, old end, new
        start) pieces of the clips that were already there.
        """
        count = len(self._timeline_media_clips)
        if self._frame_source is None or not count:
            raise ValueError("Timeline has no media clips to insert between")
        target = int(target_index)
        if not 0 <= target <= count:
            raise ValueError("Invalid timeline clip or insertion position")
        if any(clip.clip_id == spec.clip_id for clip in self._timeline_media_clips):
            raise ValueError("Timeline clip is already admitted")
        source = _frame_source_from_spec(spec)
        added = self._media_clip_for_spec(spec, source)
        rows = list(zip(self._timeline_media_clips, self._timeline_frame_sources,
                        self._timeline_source_specs))
        rows.insert(target, (added, source, spec))
        segments = []
        offset = 0
        for clip, _source, _spec in rows:
            if clip is not added:
                segments.append((clip.start_frame, clip.end_frame, offset))
            offset += clip.frame_count
        self._current_frame = remap_reordered_frame(self._current_frame, segments)
        self._commit_media_rows(rows, "insert_media_clip")
        self.frame_count_changed.emit(self.get_frame_count())
        self.current_frame_changed.emit(self._current_frame)
        return tuple(segments)

    def replace_media_clip_source(self, clip_id: str, spec: MediaSourceSpec) -> TimelineMediaClip:
        """Put another source revision under one clip of the same length.

        The clip keeps its ID and asset and gets the revision of ``spec``, so
        its place in the timeline and in clip groups is unchanged while every
        frame reference of the clip names the new content.
        """
        index = next((i for i, clip in enumerate(self._timeline_media_clips)
                      if clip.clip_id == clip_id), -1)
        if index < 0:
            raise ValueError("Unknown timeline clip")
        previous = self._timeline_media_clips[index]
        if (spec.clip_id != previous.clip_id or media_asset_id(spec) != previous.asset_id
                or spec.asset_revision_id == previous.asset_revision_id):
            raise ValueError("A replaced clip keeps its clip and asset and gets a new revision")
        source = _frame_source_from_spec(spec)
        replaced = self._media_clip_for_spec(spec, source)
        if replaced.frame_count != previous.frame_count:
            raise ValueError("A replaced clip must keep its frame count")
        rows = list(zip(self._timeline_media_clips, self._timeline_frame_sources,
                        self._timeline_source_specs))
        rows[index] = (replaced, source, spec)
        self._commit_media_rows(rows, "replace_media_clip_source")
        self.frame_count_changed.emit(self.get_frame_count())
        self.current_frame_changed.emit(self._current_frame)
        return self._timeline_media_clips[index]

    def describe_media_clip(self, clip_id: str, *, label: str | None = None,
                            description: str | None = None) -> bool:
        """Name a clip and say what it is for; pieces cut from the same source follow."""
        rows = list(zip(self._timeline_media_clips, self._timeline_source_specs))
        chosen = next((clip for clip, _spec in rows if clip.clip_id == clip_id), None)
        if chosen is None:
            raise ValueError("Unknown timeline clip")
        changes = {name: text.strip() for name, text in (("label", label), ("description", description))
                   if text is not None}
        clips, specs = [], []
        for clip, spec in rows:
            if (clip.asset_id, clip.asset_revision_id) == (chosen.asset_id, chosen.asset_revision_id):
                spec = replace(spec, **changes)
                clip = replace(clip, label=spec.label or Path(spec.path).name or spec.path,
                               description=spec.description)
            clips.append(clip)
            specs.append(spec)
        if clips == self._timeline_media_clips and specs == self._timeline_source_specs:
            return False
        self._timeline_media_clips, self._timeline_source_specs = clips, specs
        self._bump_timeline_revision("describe_media_clip")
        return True

    def update_timeline_source_verification(
        self, enriched: MediaSourceSpec, *, expected: MediaSourceSpec | None = None,
    ) -> bool:
        matches = [
            index for index, item in enumerate(self._timeline_source_specs)
            if item.asset_id == enriched.asset_id
            and item.asset_revision_id == enriched.asset_revision_id
            and (expected is None or item.clip_id == enriched.clip_id)
        ]
        if not matches:
            if expected is not None:
                return False
            raise LookupError(
                "No current timeline source matches the fingerprint asset revision."
            )
        if any(
            self._timeline_source_specs[index].path != enriched.path
            or self._timeline_source_specs[index].resolved_frame_paths != enriched.resolved_frame_paths
            for index in matches
        ):
            if expected is not None:
                return False
            raise ValueError("Fingerprint completion cannot change source paths or member order.")
        fields = ("fingerprint_algorithm", "fingerprint_digest", "fingerprint_size_bytes",
                  "fingerprint_modified_ns", "fingerprint_verification_level")
        if expected is not None and any(
            any(getattr(self._timeline_source_specs[index], field) != getattr(expected, field) for field in fields)
            for index in matches
        ):
            return False
        for index in matches:
            self._timeline_source_specs[index] = replace(
                self._timeline_source_specs[index],
                fingerprint_algorithm=enriched.fingerprint_algorithm,
                fingerprint_digest=enriched.fingerprint_digest,
                fingerprint_size_bytes=enriched.fingerprint_size_bytes,
                fingerprint_modified_ns=enriched.fingerprint_modified_ns,
                fingerprint_verification_level=enriched.fingerprint_verification_level,
            )
        return True

    def has_video_external_source(self) -> bool:
        return any(
            clip.source_kind == SOURCE_KIND_VIDEO_FILE
            for clip in self._timeline_media_clips
        )

    def video_frame_request_for_index(self, frame_index: int) -> dict[str, object] | None:
        normalized_frame = int(frame_index)
        for clip in self._timeline_media_clips:
            if clip.source_kind != SOURCE_KIND_VIDEO_FILE:
                continue
            if clip.start_frame <= normalized_frame <= clip.end_frame:
                return {
                    "source_path": clip.source_path,
                    "global_frame_index": normalized_frame,
                    "local_frame_index": (
                        int(clip.source_start_frame)
                        + normalized_frame
                        - clip.start_frame
                    ),
                    "clip_id": clip.clip_id,
                    "asset_id": clip.asset_id,
                    "asset_revision_id": clip.asset_revision_id,
                    "source_generation": self._external_source_generation,
                }
        return None

    def delete_frame_ranges(self, ranges: Iterable[tuple[int, int]], *, whole_clips=()) -> int:
        """Remove frames. A cut clip falls into pieces with the frame references of the original.

        ``whole_clips`` names folder clips whose references nobody holds: such a clip stays one
        clip and gets a new revision without the removed frames.
        """
        normalized_ranges = self._normalize_delete_ranges(ranges)
        if not normalized_ranges:
            return 0
        if self.get_frame_count() <= 0:
            return 0
        if self._frame_source is not None:
            deleted = self._delete_external_frame_ranges(normalized_ranges, frozenset(whole_clips))
        else:
            deleted = self._delete_captured_frame_ranges(normalized_ranges)
        if deleted <= 0:
            return 0
        frame_count = self.get_frame_count()
        if frame_count <= 0:
            self._current_frame = 0
        else:
            first_deleted = normalized_ranges[0][0]
            self._current_frame = max(0, min(first_deleted, frame_count - 1))
        self.frame_count_changed.emit(frame_count)
        if frame_count > 0:
            self.current_frame_changed.emit(self._current_frame)
        return deleted

    def _delete_captured_frame_ranges(self, ranges: list[tuple[int, int]]) -> int:
        frame_count = self.get_frame_count()
        delete_indices = self._delete_indices_for_ranges(ranges, frame_count)
        if not delete_indices:
            return 0
        for index in reversed(delete_indices):
            removed = self._captured_frames.pop(index)
            self._frame_store.release(removed)
            if index < len(self._frame_timestamps):
                self._frame_timestamps.pop(index)
            if index < len(self._frame_metadata):
                self._frame_metadata.pop(index)
        self._clear_external_frame_caches()
        self._captured_asset_revision_id = new_media_asset_revision_id()
        self._captured_clip_id = new_timeline_clip_id()
        self._captured_source_start_frame = 0
        self._bump_timeline_revision("delete_captured_frame_ranges")
        logger.info("Recording frames deleted: %s", len(delete_indices))
        return len(delete_indices)

    def _delete_external_frame_ranges(self, ranges: list[tuple[int, int]],
                                      whole_clips: frozenset[str] = frozenset()) -> int:
        if not self._timeline_media_clips or not self._timeline_frame_sources:
            self._last_external_source_error = (
                QCoreApplication.translate(
                    "CaptureMessages",
                    "Нельзя удалить кадры: источник таймлайна не содержит клипов",
                )
            )
            logger.error(self._last_external_source_error)
            return 0
        new_sources: list[_FrameSource] = []
        new_clips: list[TimelineMediaClip] = []
        new_specs: list[MediaSourceSpec] = []
        deleted = 0
        next_frame = 0
        for clip, source, spec in zip(
            self._timeline_media_clips,
            self._timeline_frame_sources,
            self._timeline_source_specs,
        ):
            keep_segments = self._kept_segments_for_clip(clip.start_frame, clip.end_frame, ranges)
            kept_frames_for_clip = sum(end - start + 1 for start, end in keep_segments)
            deleted += max(0, int(clip.frame_count) - kept_frames_for_clip)
            # A clip the deletion does not touch keeps its durable identity (clip
            # groups and agents refer to it); only cut segments get new IDs.
            untouched = keep_segments == [(clip.start_frame, clip.end_frame)]
            if (clip.clip_id in whole_clips and keep_segments and not untouched
                    and spec.kind == SOURCE_KIND_IMAGE_FOLDER):
                paths = tuple(str(source.get_frame_path(index - clip.start_frame))
                              for start, end in keep_segments for index in range(start, end + 1))
                spec = replace(
                    spec, asset_revision_id=new_media_asset_revision_id(), resolved_frame_paths=paths,
                    frame_count=len(paths), source_start_frame=0, segment_frame_count=0,
                    fingerprint_algorithm="", fingerprint_digest="", fingerprint_size_bytes=0,
                    fingerprint_modified_ns=0, fingerprint_verification_level="")
                source = _frame_source_from_spec(spec)
                new_sources.append(source)
                new_specs.append(spec)
                new_clips.append(replace(
                    self._media_clip_for_spec(spec, source), source_index=clip.source_index,
                    start_frame=next_frame, end_frame=next_frame + len(paths) - 1))
                next_frame += len(paths)
                continue
            for segment_start, segment_end in keep_segments:
                segment_count = segment_end - segment_start + 1
                source_offset = segment_start - clip.start_frame
                segment_source_start = int(clip.source_start_frame) + source_offset
                segment_clip_id = clip.clip_id if untouched else new_timeline_clip_id()
                derived_from = clip.derived_from_clip_id if untouched else clip.clip_id
                new_sources.append(_FrameSliceSource(source, source_offset, segment_count))
                new_specs.append(
                    replace(
                        spec,
                        clip_id=segment_clip_id,
                        derived_from_clip_id=derived_from,
                        source_start_frame=segment_source_start,
                        segment_frame_count=segment_count,
                    )
                )
                new_clips.append(replace(
                    clip, clip_id=segment_clip_id, start_frame=next_frame,
                    end_frame=next_frame + segment_count - 1, frame_count=segment_count,
                    source_start_frame=segment_source_start, derived_from_clip_id=derived_from))
                next_frame += segment_count
        if deleted <= 0:
            return 0
        self._timeline_frame_sources = new_sources
        self._timeline_media_clips = new_clips
        self._timeline_source_specs = new_specs
        self._frame_source = (
            None
            if not new_sources
            else new_sources[0]
            if len(new_sources) == 1
            else _CompositeFrameSource(new_sources)
        )
        self._clear_external_frame_caches()
        self._bump_external_source_generation("delete_external_frame_ranges")
        self._bump_timeline_revision("delete_external_frame_ranges")
        logger.info("External timeline frames removed virtually: %s", deleted)
        return deleted

    @staticmethod
    def _normalize_delete_ranges(ranges: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
        normalized: list[tuple[int, int]] = []
        for raw_start, raw_end in ranges or ():
            try:
                start = int(raw_start)
                end = int(raw_end)
            except (TypeError, ValueError):
                continue
            if end < start:
                start, end = end, start
            if end < 0:
                continue
            normalized.append((max(0, start), max(0, end)))
        if not normalized:
            return []
        normalized.sort()
        merged: list[tuple[int, int]] = []
        for start, end in normalized:
            if not merged or start > merged[-1][1] + 1:
                merged.append((start, end))
                continue
            previous_start, previous_end = merged[-1]
            merged[-1] = (previous_start, max(previous_end, end))
        return merged

    @staticmethod
    def _delete_indices_for_ranges(
        ranges: list[tuple[int, int]],
        frame_count: int,
    ) -> list[int]:
        delete_indices: list[int] = []
        max_frame = max(0, int(frame_count) - 1)
        for start, end in ranges:
            if start >= frame_count or end < 0:
                continue
            bounded_start = max(0, int(start))
            bounded_end = max(bounded_start, min(int(end), max_frame))
            delete_indices.extend(range(bounded_start, bounded_end + 1))
        return delete_indices

    @staticmethod
    def _kept_segments_for_clip(
        clip_start: int,
        clip_end: int,
        delete_ranges: list[tuple[int, int]],
    ) -> list[tuple[int, int]]:
        segments: list[tuple[int, int]] = []
        cursor = int(clip_start)
        clip_end = int(clip_end)
        for delete_start, delete_end in delete_ranges:
            if delete_end < cursor:
                continue
            if delete_start > clip_end:
                break
            if delete_start > cursor:
                segments.append((cursor, min(delete_start - 1, clip_end)))
            cursor = max(cursor, delete_end + 1)
            if cursor > clip_end:
                break
        if cursor <= clip_end:
            segments.append((cursor, clip_end))
        return segments

    def get_cached_external_frame(self, frame_index: int) -> Optional[QPixmap]:
        normalized_frame = int(frame_index)
        cached = self._frame_cache.get(normalized_frame)
        if cached is not None:
            self._external_cache_lru.move_to_end(("pixmap", normalized_frame))
        return cached

    def get_cached_external_frame_image(self, frame_index: int) -> Optional[QImage]:
        normalized_frame = int(frame_index)
        cached = self._frame_image_cache.get(normalized_frame)
        if cached is not None:
            self._external_cache_lru.move_to_end(("image", normalized_frame))
        return cached

    def cache_external_frame(
        self,
        frame_index: int,
        pixmap: QPixmap,
        *,
        source_generation: int | None = None,
        preserve_image_cache: bool = False,
    ) -> bool:
        if self._frame_source is None:
            return False
        if (
            source_generation is not None
            and int(source_generation) != self._external_source_generation
        ):
            logger.error(
                "Rejected stale external frame cache insert: frame=%s "
                "request_generation=%s current_generation=%s",
                frame_index,
                source_generation,
                self._external_source_generation,
            )
            return False
        normalized_frame = int(frame_index)
        if normalized_frame < 0 or normalized_frame >= self.get_frame_count():
            return False
        if pixmap is None or pixmap.isNull():
            return False
        if not preserve_image_cache:
            self._remove_cached_external_frame_image(normalized_frame)
        self._remove_cached_external_frame(normalized_frame)
        self._frame_cache[normalized_frame] = pixmap
        self._cache_bytes += self._estimate_pixmap_bytes(pixmap)
        self._external_cache_lru[("pixmap", normalized_frame)] = None
        self._enforce_cache_limit()
        return True

    def promote_cached_external_frame_image(
        self,
        frame_index: int,
        *,
        source_generation: int | None = None,
    ) -> Optional[QPixmap]:
        normalized_frame = int(frame_index)
        image = self.get_cached_external_frame_image(normalized_frame)
        if image is None or image.isNull():
            return None
        pixmap = QPixmap.fromImage(image)
        if pixmap.isNull():
            logger.error(
                "Failed to promote external frame image cache to pixmap: frame=%s",
                normalized_frame,
            )
            return None
        if not self.cache_external_frame(
            normalized_frame,
            pixmap,
            source_generation=source_generation,
            preserve_image_cache=True,
        ):
            return None
        return pixmap

    def cache_external_frame_image(
        self,
        frame_index: int,
        image: QImage,
        *,
        source_generation: int | None = None,
    ) -> bool:
        if self._frame_source is None:
            return False
        if (
            source_generation is not None
            and int(source_generation) != self._external_source_generation
        ):
            logger.error(
                "Rejected stale external frame image cache insert: frame=%s "
                "request_generation=%s current_generation=%s",
                frame_index,
                source_generation,
                self._external_source_generation,
            )
            return False
        normalized_frame = int(frame_index)
        if normalized_frame < 0 or normalized_frame >= self.get_frame_count():
            return False
        if image is None or image.isNull():
            return False
        cached_image = image.copy()
        if cached_image.isNull():
            return False
        self._remove_cached_external_frame_image(normalized_frame)
        self._frame_image_cache[normalized_frame] = cached_image
        self._image_cache_bytes += self._estimate_image_bytes(cached_image)
        self._external_cache_lru[("image", normalized_frame)] = None
        self._enforce_cache_limit()
        return True

    def is_uncached_video_frame(self, frame_index: int) -> bool:
        return self._is_uncached_video_frame(frame_index)

    @property
    def last_external_source_error(self) -> str:
        return self._last_external_source_error

    def _is_uncached_video_frame(self, frame_index: int) -> bool:
        return (
            self.video_frame_request_for_index(int(frame_index)) is not None
            and self.get_cached_external_frame(int(frame_index)) is None
        )

    def _record_uncached_video_access(self, frame_index: int, caller: str) -> None:
        request = self.video_frame_request_for_index(int(frame_index)) or {}
        frame_number = int(frame_index) + 1
        source = _path_label(request.get("source_path")) or "unknown"
        message = (
            QCoreApplication.translate(
                "CaptureMessages",
                "Видео-кадр ещё не декодирован: frame={value}, source={path_label}, "
                "caller={caller}. Используйте асинхронный декодер видео.",
            ).format(
                value=frame_number,
                path_label=source,
                caller=caller,
            )
        )
        self._last_external_source_error = message
        logger.error(
            "Video frame has not been decoded yet: frame=%s source=%s caller=%s. Use the asynchronous video decoder.",
            frame_number, source, caller,
        )

    def _get_frame_from_source(self, frame_index: int) -> Optional[QPixmap]:
        if frame_index < 0:
            return None
        cached = self.get_cached_external_frame(frame_index)
        if cached is not None:
            return cached
        promoted = self.promote_cached_external_frame_image(frame_index)
        if promoted is not None:
            return promoted
        if self._frame_source is None:
            return None
        frame = self._frame_source.get_frame(frame_index)
        if frame is None:
            return None
        self.cache_external_frame(frame_index, frame)
        return frame

    def _estimate_pixmap_bytes(self, pixmap: QPixmap) -> int:
        # Same value as toImage().sizeInBytes(), without converting the whole
        # frame on every cache insert and eviction (rows are 32-bit aligned).
        row_bytes = ((pixmap.width() * max(1, pixmap.depth()) + 31) // 32) * 4
        return int(row_bytes * pixmap.height())

    def _estimate_image_bytes(self, image: QImage) -> int:
        return int(image.sizeInBytes())

    def _clear_external_frame_caches(self) -> None:
        self._frame_cache.clear()
        self._cache_bytes = 0
        self._frame_image_cache.clear()
        self._image_cache_bytes = 0
        self._external_cache_lru.clear()

    def _remove_cached_external_frame(self, frame_index: int) -> None:
        normalized_frame = int(frame_index)
        cached = self._frame_cache.pop(normalized_frame, None)
        if cached is not None:
            self._cache_bytes -= self._estimate_pixmap_bytes(cached)
            self._external_cache_lru.pop(("pixmap", normalized_frame), None)

    def _remove_cached_external_frame_image(self, frame_index: int) -> None:
        normalized_frame = int(frame_index)
        cached = self._frame_image_cache.pop(normalized_frame, None)
        if cached is not None:
            self._image_cache_bytes -= self._estimate_image_bytes(cached)
            self._external_cache_lru.pop(("image", normalized_frame), None)

    def _enforce_cache_limit(self):
        if self._cache_max_bytes <= 0:
            return
        limit = self._cache_max_bytes
        target = (
            limit * self._cache_flush_threshold if self._cache_auto_flush else limit
        )
        if self._cache_bytes + self._image_cache_bytes <= limit:
            return
        # Keep the newest frame when even one representation exceeds the budget.
        while (
            self._cache_bytes + self._image_cache_bytes > target
            and len(self._external_cache_lru) > 1
        ):
            kind, frame_index = next(iter(self._external_cache_lru))
            if kind == "pixmap":
                self._remove_cached_external_frame(frame_index)
            else:
                self._remove_cached_external_frame_image(frame_index)

    def configure_storage(
        self, *, memory_limit_mb=1024, output_dir=None, fmt="PNG", quality=95,
        compression_level=1, strip_alpha=True, grayscale=False, channel="none",
        filename_template="capture_{timestamp}_{index:06d}",
    ):
        self._frame_store.set_memory_limit(memory_limit_mb)
        self._storage_memory_limit_mb = memory_limit_mb
        self._storage_output_dir = output_dir
        self._storage_encoding = FrameEncoding(
            fmt=fmt, quality=quality, compression_level=compression_level,
            strip_alpha=strip_alpha, grayscale=grayscale, channel=channel,
            filename_template=filename_template,
        )

    def begin_storage_series(self, output_dir=None, *, replace_frames=False):
        self._storage_finishing = False
        root = output_dir or self._storage_output_dir or get_runtime_file(
            "screen_selector", "capture", "captures",
        )
        directory = self._frame_store.begin(root)
        if replace_frames:
            self.clear_frames(keep_storage=True)
        return directory

    @property
    def storage_directory(self):
        return self._frame_store.directory

    @property
    def storage_pending(self):
        return bool(self._frame_store.pending)

    def get_frame_path(self, frame_index):
        return self.get_frame_storage_state(frame_index)["path"]

    def get_frame_storage_state(self, frame_index):
        return self._frame_store.state(self._captured_frames[int(frame_index)])

    def get_captured_preview_source(self, frame_index):
        """Return cached QImage/path for worker-side decoding, never read a file."""
        return self._frame_store.preview_source(self._captured_frames[int(frame_index)])

    def get_timeline_preview_source(self, frame_index: int) -> QImage | Path | None:
        """Read-only input for worker-side previews; never decode or seek here.

        None means captured storage is pending or an external video needs the
        Capture thumbnail scheduler. Image paths retain Capture's member order
        and slicing, rather than reconstructing the source in the consumer.
        """
        index = int(frame_index)
        if not 0 <= index < self.get_frame_count():
            raise IndexError(index)
        if self._frame_source is None:
            return self.get_captured_preview_source(index)
        image = self.get_cached_external_frame_image(index)
        if image is not None:
            return QImage(image)
        pixmap = self.get_cached_external_frame(index)
        if pixmap is not None:
            return pixmap.toImage()
        return self._frame_source.get_frame_path(index)

    def storage_diagnostics(self):
        return self._frame_store.diagnostics()

    def finish_storage(self):
        self._frame_store.finish()
        self._storage_finishing = True
        self._storage_timer.start()
        retain_frame_store(self._frame_store, self)

    def flush_storage(self, timeout=30.0):
        """Blocking drain for worker/test callers, never a GUI stop handler."""
        self._frame_store.flush(timeout)

    def cleanup_storage(self):
        self._frame_store.close()
        self._storage_timer.stop()

    def _poll_storage(self):
        self._frame_store.maintain()
        for error in self._frame_store.take_errors():
            self.storage_failed.emit(error)
        completed = set(self._frame_store.take_completed())
        if completed:
            for index, key in enumerate(self._captured_frames):
                if key in completed:
                    self.storage_frame_ready.emit(index)
        if self._storage_finishing and not self.storage_pending:
            self._storage_finishing = False
            self.storage_settled.emit()
        if not self._captured_frames and not self.storage_pending:
            self._storage_timer.stop()

    def _pixmap_to_numpy(
        self, pixmap: QPixmap, color_format: str
    ) -> Optional[np.ndarray]:
        try:
            image = pixmap.toImage()
            if color_format == "gray":
                image = image.convertToFormat(QImage.Format_Grayscale8)
                width = image.width()
                height = image.height()
                buffer_size = image.bytesPerLine() * height
                ptr = image.bits()
                arr = np.frombuffer(ptr, dtype=np.uint8, count=buffer_size).reshape(
                    (height, image.bytesPerLine())
                )
                return arr[:, :width].copy()
            image = image.convertToFormat(QImage.Format_RGB888)
            width = image.width()
            height = image.height()
            buffer_size = image.bytesPerLine() * height
            ptr = image.bits()
            arr = np.frombuffer(ptr, dtype=np.uint8, count=buffer_size).reshape(
                (height, image.bytesPerLine())
            )
            rgb = arr[:, : width * 3].reshape((height, width, 3)).copy()
            if color_format == "rgb":
                return rgb
            if color_format == "bgr":
                return rgb[:, :, ::-1].copy()
            return rgb
        except Exception:
            logger.exception("Error converting a frame to an array")
            return None
