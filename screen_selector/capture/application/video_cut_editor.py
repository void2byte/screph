"""Frame-accurate video cutting for selected timeline ranges."""

from __future__ import annotations

import logging
import math
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path
from typing import Callable, Iterable, Literal

from utils.ffmpeg_runtime import FFmpegResolutionError, resolve_ffmpeg_executable
from utils.file_publication import publish_staged_file, write_json_atomic

logger = logging.getLogger(__name__)


class VideoCutError(RuntimeError):
    """Raised when a video cut operation cannot be completed safely."""


class VideoCutCancelledError(VideoCutError):
    """Raised when a video cut operation is cancelled by the caller."""


@dataclass(frozen=True, slots=True)
class VideoCutRange:
    start_frame: int
    end_frame: int

    @property
    def frame_count(self) -> int:
        return max(0, int(self.end_frame) - int(self.start_frame) + 1)


@dataclass(frozen=True, slots=True)
class VideoCutRequest:
    source_path: Path
    output_path: Path
    delete_ranges: tuple[VideoCutRange, ...]
    fps: float = 0.0
    frame_count: int = 0
    codec_policy: Literal[
        "ffmpeg_frame_accurate_reencode",
        "frame_accurate_reencode",
        "fast_copy_when_safe",
    ] = "ffmpeg_frame_accurate_reencode"
    overwrite: bool = False
    write_manifest: bool = True


@dataclass(frozen=True, slots=True)
class VideoCutResult:
    output_path: Path
    manifest_path: Path | None
    kept_ranges: tuple[VideoCutRange, ...]
    deleted_ranges: tuple[VideoCutRange, ...]
    deleted_frame_count: int
    output_frame_count: int
    warnings: tuple[str, ...] = ()


ProgressCallback = Callable[[int, int], None]
CancelCheck = Callable[[], bool]


@dataclass(frozen=True, slots=True)
class VideoCutBatchItem:
    source_key: str
    source_label: str
    request: VideoCutRequest


@dataclass(frozen=True, slots=True)
class VideoCutBatchItemResult:
    source_key: str
    source_label: str
    result: VideoCutResult


@dataclass(frozen=True, slots=True)
class VideoCutBatchResult:
    success: bool
    items: tuple[VideoCutBatchItemResult, ...] = ()
    error_message: str = ""
    cancelled: bool = False


@dataclass(frozen=True, slots=True)
class TimelineVideoExportRequest:
    output_path: Path
    clips: tuple[dict[str, object], ...]
    fps: float
    overwrite: bool = False


def cut_video_batch(
    items: Iterable[VideoCutBatchItem], *,
    progress_callback: Callable[[dict], None], cancel_check: CancelCheck,
) -> VideoCutBatchResult:
    items = tuple(items)
    results: list[VideoCutBatchItemResult] = []
    editor = VideoCutEditor()
    try:
        for source_index, item in enumerate(items, start=1):
            if cancel_check():
                raise VideoCutCancelledError("Video cut was cancelled")

            def report(event: str, processed: int, total: int) -> None:
                progress_callback({
                    "event": event,
                    "source_key": item.source_key,
                    "source_label": item.source_label,
                    "source_index": source_index,
                    "source_total": len(items),
                    "processed_frames": processed,
                    "total_frames": total,
                })

            report("source_started", 0, item.request.frame_count)
            result = editor.cut_video(
                item.request,
                progress_callback=lambda current, total: report("source_progress", current, total),
                cancel_check=cancel_check,
            )
            results.append(VideoCutBatchItemResult(
                source_key=item.source_key, source_label=item.source_label, result=result,
            ))
            report("source_finished", result.output_frame_count, result.output_frame_count)
            logger.info("Video cut source finished: source=%s frames=%s", item.source_label, result.output_frame_count)
        if cancel_check():
            raise VideoCutCancelledError("Video cut was cancelled")
    except VideoCutCancelledError as exc:
        return VideoCutBatchResult(False, tuple(results), str(exc), cancelled=True)
    except Exception as exc:
        logger.exception("Video cut batch failed")
        return VideoCutBatchResult(False, tuple(results), str(exc))
    return VideoCutBatchResult(True, tuple(results))


class VideoCutEditor:
    algorithm_version = "frame_accurate_lossless_v2"

    def cut_video(
        self,
        request: VideoCutRequest,
        *,
        progress_callback: ProgressCallback | None = None,
        cancel_check: CancelCheck | None = None,
    ) -> VideoCutResult:
        if cancel_check is not None and cancel_check():
            raise VideoCutCancelledError("Video cut was cancelled")
        manifest_path = Path(request.output_path).with_suffix(
            Path(request.output_path).suffix + ".screph_cut.json"
        )
        if request.write_manifest and not request.overwrite and manifest_path.exists():
            raise VideoCutError(f"Video cut manifest already exists: {manifest_path.name}")
        if request.codec_policy == "ffmpeg_frame_accurate_reencode":
            return self._cut_video_ffmpeg(
                request,
                progress_callback=progress_callback,
                cancel_check=cancel_check,
            )
        if request.codec_policy != "frame_accurate_reencode":
            raise VideoCutError(
                f"Unsupported video cut codec policy: {request.codec_policy}"
            )
        source_path = Path(request.source_path)
        output_path = Path(request.output_path)
        if not source_path.exists():
            raise VideoCutError(f"Video source does not exist: {source_path.name}")
        if source_path.resolve() == output_path.resolve():
            raise VideoCutError("Video cut output must not overwrite the source file")
        if output_path.exists() and not request.overwrite:
            raise VideoCutError(f"Video cut output already exists: {output_path.name}")

        output_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self._temporary_output_path(output_path)

        try:
            import av
        except Exception as exc:  # pragma: no cover - depends on runtime package
            raise VideoCutError(f"PyAV is not available for video cutting: {exc}") from exc

        input_container = None
        output_container = None
        try:
            input_container = av.open(str(source_path))
            video_stream = next(
                (stream for stream in input_container.streams if stream.type == "video"),
                None,
            )
            if video_stream is None:
                raise VideoCutError(f"Video stream not found: {source_path.name}")

            source_frame_count = self._resolve_frame_count(
                request.frame_count,
                getattr(video_stream, "frames", 0),
            )
            if source_frame_count <= 0:
                raise VideoCutError("Video frame count is required for video cutting")
            delete_ranges = normalize_video_cut_ranges(
                request.delete_ranges,
                frame_count=source_frame_count,
            )
            if not delete_ranges:
                raise VideoCutError("No video frame ranges were provided for cutting")
            kept_ranges = kept_video_ranges(delete_ranges, source_frame_count)
            if source_frame_count > 0 and not kept_ranges:
                raise VideoCutError("Cannot cut all frames from a video source")

            fps = self._resolve_fps(request.fps, getattr(video_stream, "average_rate", None))
            width = int(getattr(video_stream.codec_context, "width", 0) or 0)
            height = int(getattr(video_stream.codec_context, "height", 0) or 0)
            if width <= 0 or height <= 0:
                raise VideoCutError(
                    f"Video stream size is unknown: {source_path.name}"
                )

            warnings: list[str] = []
            if any(stream.type == "audio" for stream in input_container.streams):
                warnings.append("audio_not_preserved")

            output_container = av.open(str(tmp_path), mode="w")
            output_stream = output_container.add_stream(
                self._codec_name_for_output(output_path),
                rate=fps,
            )
            output_stream.width = width
            output_stream.height = height
            output_stream.pix_fmt = "yuv420p"
            if self._codec_name_for_output(output_path) == "libx264":
                output_stream.options = {
                    "crf": "0",
                    "preset": "fast",
                }

            deleted_frame_count = 0
            output_frame_count = 0
            processed_frame_count = 0
            delete_cursor = _DeleteRangeCursor(delete_ranges)
            for frame_index, frame in enumerate(input_container.decode(video=0)):
                if cancel_check is not None and cancel_check():
                    raise VideoCutCancelledError("Video cut was cancelled")
                processed_frame_count = frame_index + 1
                if delete_cursor.contains(frame_index):
                    deleted_frame_count += 1
                    if progress_callback is not None:
                        progress_callback(processed_frame_count, source_frame_count)
                    continue
                output_frame = av.VideoFrame.from_ndarray(
                    frame.to_ndarray(format="rgb24"),
                    format="rgb24",
                ).reformat(width=width, height=height, format="yuv420p")
                output_frame.pts = None
                for packet in output_stream.encode(output_frame):
                    output_container.mux(packet)
                output_frame_count += 1
                if progress_callback is not None:
                    progress_callback(processed_frame_count, source_frame_count)

            for packet in output_stream.encode():
                output_container.mux(packet)
            output_container.close()
            output_container = None
            input_container.close()
            input_container = None

            if output_frame_count <= 0:
                raise VideoCutError("Video cut produced no frames")
            if processed_frame_count != source_frame_count:
                raise VideoCutError(
                    f"Video contained {processed_frame_count} frames; expected {source_frame_count}"
                )
            if cancel_check is not None and cancel_check():
                raise VideoCutCancelledError("Video cut was cancelled")
            self._publish_output(tmp_path, output_path, overwrite=request.overwrite)

            result = VideoCutResult(
                output_path=output_path,
                manifest_path=None,
                kept_ranges=kept_ranges,
                deleted_ranges=delete_ranges,
                deleted_frame_count=deleted_frame_count,
                output_frame_count=output_frame_count,
                warnings=tuple(warnings),
            )
            manifest_path = (
                self._write_manifest(
                    request=request,
                    result=result,
                    source_frame_count=source_frame_count,
                    source_label=source_path.name,
                )
                if request.write_manifest
                else None
            )
            logger.info(
                "Video cut completed: source=%s output=%s deleted_frames=%s "
                "output_frames=%s warnings=%s",
                source_path.name,
                output_path.name,
                deleted_frame_count,
                output_frame_count,
                len(warnings),
            )
            return VideoCutResult(
                output_path=result.output_path,
                manifest_path=manifest_path,
                kept_ranges=result.kept_ranges,
                deleted_ranges=result.deleted_ranges,
                deleted_frame_count=result.deleted_frame_count,
                output_frame_count=result.output_frame_count,
                warnings=result.warnings,
            )
        except Exception:
            if output_container is not None:
                output_container.close()
                output_container = None
            if input_container is not None:
                input_container.close()
                input_container = None
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    logger.exception(
                        "Failed to remove temporary cut output: %s",
                        tmp_path.name,
                    )
            raise
        finally:
            if output_container is not None:
                output_container.close()
            if input_container is not None:
                input_container.close()

    def export_timeline_video(
        self,
        request: TimelineVideoExportRequest,
        *,
        progress_callback: ProgressCallback | None = None,
        cancel_check: CancelCheck | None = None,
    ) -> Path:
        clips = tuple(request.clips or ())
        if not clips:
            raise VideoCutError("Timeline has no video clips to export")
        if any(
            str(clip.get("source_kind") or "") != "video_file"
            for clip in clips
        ):
            raise VideoCutError(
                "Mixed image/video timeline export is not supported yet"
            )

        output_path = Path(request.output_path)
        if output_path.exists() and not request.overwrite:
            raise VideoCutError(f"Video export already exists: {output_path.name}")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self._temporary_output_path(output_path)

        try:
            fps = float(request.fps or 0.0)
        except (TypeError, ValueError, OverflowError) as exc:
            raise VideoCutError("Invalid timeline FPS") from exc
        if not math.isfinite(fps) or fps <= 0:
            raise VideoCutError("Timeline FPS must be positive for video export")

        ffmpeg_path = self._resolve_ffmpeg_path()
        source_indices: dict[str, int] = {}
        command = [
            ffmpeg_path,
            "-hide_banner",
            "-nostdin",
            "-loglevel",
            "error",
            "-n",
        ]
        for clip in clips:
            source_path = str(clip.get("source_path") or "").strip()
            if not source_path:
                raise VideoCutError("Timeline video clip has an empty source path")
            if not Path(source_path).is_file():
                raise VideoCutError(
                    f"Timeline video source does not exist: {Path(source_path).name}"
                )
            if Path(source_path).resolve() == output_path.resolve():
                raise VideoCutError("Timeline export must not overwrite a source file")
            if source_path not in source_indices:
                source_indices[source_path] = len(source_indices)
                command.extend(["-i", source_path])

        filters: list[str] = []
        labels: list[str] = []
        expected_frames = 0
        for clip_index, clip in enumerate(clips):
            source_path = str(clip.get("source_path") or "")
            source_index = source_indices[source_path]
            source_start = max(0, int(clip.get("source_start_frame") or 0))
            frame_count = max(0, int(clip.get("frame_count") or 0))
            if frame_count <= 0:
                continue
            source_end = source_start + frame_count
            label = f"clip{clip_index}"
            labels.append(f"[{label}]")
            expected_frames += frame_count
            filters.append(
                f"[{source_index}:v]trim=start_frame={source_start}:"
                f"end_frame={source_end},"
                f"setpts=N/({fps:.8g}*TB),format=yuv420p[{label}]"
            )
        if expected_frames <= 0 or not labels:
            raise VideoCutError("Timeline video export contains no frames")
        if len(labels) == 1:
            filters.append(f"{labels[0]}null[outv]")
        else:
            filters.append(
                "".join(labels) + f"concat=n={len(labels)}:v=1:a=0[outv]"
            )

        command.extend(
            [
                "-filter_complex",
                ";".join(filters),
                "-map",
                "[outv]",
                "-an",
            ]
        )
        command.extend(self._ffmpeg_video_encoding_args(output_path))
        command.extend(
            [
                "-r",
                f"{fps:.8g}",
                "-progress",
                "pipe:1",
                "-stats_period",
                "0.25",
                str(tmp_path),
            ]
        )
        logger.info(
            "Timeline video export started: clips=%s sources=%s frames=%s output=%s",
            len(clips),
            len(source_indices),
            expected_frames,
            output_path.name,
        )
        process = self._start_ffmpeg_process(command)
        try:
            self._wait_for_ffmpeg(
                process, expected_frames=expected_frames,
                progress_callback=progress_callback, cancel_check=cancel_check,
            )
            if not tmp_path.exists() or tmp_path.stat().st_size <= 0:
                raise VideoCutError("FFmpeg timeline export produced no output")
            self._publish_output(tmp_path, output_path, overwrite=request.overwrite)
            if progress_callback is not None:
                progress_callback(expected_frames, expected_frames)
            logger.info(
                "Timeline video export completed: output=%s frames=%s",
                output_path.name,
                expected_frames,
            )
            return output_path
        except Exception:
            if process.poll() is None:
                self._terminate_process(process)
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    logger.exception(
                        "Failed to remove temporary timeline export: %s",
                        tmp_path.name,
                    )
            raise

    def _cut_video_ffmpeg(
        self,
        request: VideoCutRequest,
        *,
        progress_callback: ProgressCallback | None = None,
        cancel_check: CancelCheck | None = None,
    ) -> VideoCutResult:
        ffmpeg_path = self._resolve_ffmpeg_path()
        source_path = Path(request.source_path)
        output_path = Path(request.output_path)
        if not source_path.exists():
            raise VideoCutError(f"Video source does not exist: {source_path.name}")
        if source_path.resolve() == output_path.resolve():
            raise VideoCutError("Video cut output must not overwrite the source file")
        if output_path.exists() and not request.overwrite:
            raise VideoCutError(f"Video cut output already exists: {output_path.name}")

        source_frame_count = self._resolve_frame_count(request.frame_count)
        if source_frame_count <= 0:
            raise VideoCutError(
                "Video frame count is required for FFmpeg video cutting"
            )
        delete_ranges = normalize_video_cut_ranges(
            request.delete_ranges,
            frame_count=source_frame_count,
        )
        if not delete_ranges:
            raise VideoCutError("No video frame ranges were provided for cutting")
        kept_ranges = kept_video_ranges(delete_ranges, source_frame_count)
        if not kept_ranges:
            raise VideoCutError("Cannot cut all frames from a video source")

        output_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self._temporary_output_path(output_path)

        warnings: list[str] = []
        if self._source_has_audio(source_path):
            warnings.append("audio_not_preserved")

        expected_output_frame_count = sum(item.frame_count for item in kept_ranges)
        filter_complex = self._ffmpeg_keep_filter(kept_ranges)
        command = [
            ffmpeg_path,
            "-hide_banner",
            "-nostdin",
            "-loglevel",
            "error",
            "-n",
            "-i",
            str(source_path),
            "-filter_complex",
            filter_complex,
            "-map",
            "[outv]",
            "-an",
        ]
        command.extend(self._ffmpeg_video_encoding_args(output_path))
        try:
            fps = float(request.fps or 0.0)
        except (TypeError, ValueError, OverflowError) as exc:
            raise VideoCutError("Invalid video FPS") from exc
        if not math.isfinite(fps) or fps < 0:
            raise VideoCutError("Video FPS must be finite and non-negative")
        if fps > 0:
            command.extend(["-r", f"{fps:.8g}"])
        command.extend(
            [
                "-progress",
                "pipe:1",
                "-stats_period",
                "0.25",
                str(tmp_path),
            ]
        )
        logger.info(
            "FFmpeg video cut started: source=%s output=%s delete_ranges=%s kept_ranges=%s",
            source_path.name,
            output_path.name,
            len(delete_ranges),
            len(kept_ranges),
        )
        process = self._start_ffmpeg_process(command)
        try:
            self._wait_for_ffmpeg(
                process, expected_frames=expected_output_frame_count,
                progress_callback=progress_callback, cancel_check=cancel_check,
            )
            if not tmp_path.exists() or tmp_path.stat().st_size <= 0:
                raise VideoCutError("FFmpeg video cut produced no output")
            self._publish_output(tmp_path, output_path, overwrite=request.overwrite)
            if progress_callback is not None:
                progress_callback(
                    expected_output_frame_count,
                    expected_output_frame_count,
                )
            result = VideoCutResult(
                output_path=output_path,
                manifest_path=None,
                kept_ranges=kept_ranges,
                deleted_ranges=delete_ranges,
                deleted_frame_count=sum(item.frame_count for item in delete_ranges),
                output_frame_count=expected_output_frame_count,
                warnings=tuple(warnings),
            )
            manifest_path = (
                self._write_manifest(
                    request=request,
                    result=result,
                    source_frame_count=source_frame_count,
                    source_label=source_path.name,
                )
                if request.write_manifest
                else None
            )
            logger.info(
                "FFmpeg video cut completed: source=%s output=%s deleted_frames=%s "
                "output_frames=%s warnings=%s",
                source_path.name,
                output_path.name,
                result.deleted_frame_count,
                result.output_frame_count,
                len(warnings),
            )
            return VideoCutResult(
                output_path=result.output_path,
                manifest_path=manifest_path,
                kept_ranges=result.kept_ranges,
                deleted_ranges=result.deleted_ranges,
                deleted_frame_count=result.deleted_frame_count,
                output_frame_count=result.output_frame_count,
                warnings=result.warnings,
            )
        except Exception:
            if process.poll() is None:
                self._terminate_process(process)
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    logger.exception(
                        "Failed to remove temporary cut output: %s",
                        tmp_path.name,
                    )
            raise

    @staticmethod
    def _resolve_frame_count(*candidates: object) -> int:
        for candidate in candidates:
            try:
                frame_count = int(candidate or 0)
            except (TypeError, ValueError, OverflowError):
                continue
            if frame_count > 0:
                return frame_count
        return 0

    @staticmethod
    def _resolve_fps(request_fps: float, stream_rate: object) -> Fraction:
        try:
            requested = float(request_fps)
        except (TypeError, ValueError, OverflowError) as exc:
            raise VideoCutError("Invalid video FPS") from exc
        if not math.isfinite(requested) or requested < 0:
            raise VideoCutError("Video FPS must be finite and non-negative")
        if requested > 0:
            return Fraction(requested).limit_denominator(100000)
        try:
            native = Fraction(stream_rate).limit_denominator(100000)
        except (TypeError, ValueError, OverflowError, ZeroDivisionError) as exc:
            raise VideoCutError("Video FPS is unknown") from exc
        if native <= 0:
            raise VideoCutError("Video FPS must be positive")
        return native

    @staticmethod
    def _codec_name_for_output(output_path: Path) -> str:
        suffix = output_path.suffix.lower()
        if suffix in {".mp4", ".m4v", ".mov", ".mkv"}:
            return "libx264"
        if suffix == ".avi":
            return "ffv1"
        return "mpeg4"

    @classmethod
    def _ffmpeg_video_encoding_args(cls, output_path: Path) -> list[str]:
        codec = cls._codec_name_for_output(output_path)
        if codec == "libx264":
            return [
                "-c:v",
                codec,
                "-preset",
                "fast",
                "-crf",
                "0",
                "-pix_fmt",
                "yuv420p",
            ]
        if codec == "ffv1":
            return [
                "-c:v",
                codec,
                "-level",
                "3",
                "-coder",
                "1",
                "-context",
                "1",
            ]
        return [
            "-c:v",
            codec,
            "-q:v",
            "1",
            "-pix_fmt",
            "yuv420p",
        ]

    @staticmethod
    def _temporary_output_path(output_path: Path) -> Path:
        return output_path.with_name(
            f".{output_path.stem}.{uuid.uuid4().hex}.tmp{output_path.suffix}"
        )

    @staticmethod
    def _publish_output(staging_path: Path, output_path: Path, *, overwrite: bool) -> None:
        publish_staged_file(staging_path, output_path, overwrite=overwrite)

    @staticmethod
    def _resolve_ffmpeg_path() -> str:
        try:
            return resolve_ffmpeg_executable()
        except FFmpegResolutionError as exc:
            raise VideoCutError(str(exc)) from exc

    @staticmethod
    def _start_ffmpeg_process(command: list[str]) -> subprocess.Popen:
        creationflags = (
            subprocess.CREATE_NO_WINDOW
            if hasattr(subprocess, "CREATE_NO_WINDOW")
            else 0
        )
        return subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=creationflags,
        )

    @classmethod
    def _wait_for_ffmpeg(
        cls,
        process: subprocess.Popen,
        *,
        expected_frames: int,
        progress_callback: ProgressCallback | None = None,
        cancel_check: CancelCheck | None = None,
    ) -> None:
        """Drain both pipes without blocking the owner or growing an output queue."""
        lock = threading.Lock()
        changed = threading.Event()
        progress_done = threading.Event()
        errors_done = threading.Event()
        latest_frame = -1
        error_tail = ""
        read_errors: list[str] = []

        def read_progress() -> None:
            nonlocal latest_frame
            try:
                if process.stdout is None:
                    raise VideoCutError("FFmpeg progress pipe is unavailable")
                while line := process.stdout.readline(4096):
                    key, value = cls._parse_ffmpeg_progress_line(line)
                    if key == "frame":
                        try:
                            frame_count = int(value)
                        except ValueError:
                            continue
                        with lock:
                            latest_frame = max(latest_frame, frame_count)
                        changed.set()
            except Exception as exc:
                with lock:
                    read_errors.append(str(exc)[:1000])
            finally:
                progress_done.set()
                changed.set()

        def read_errors_pipe() -> None:
            nonlocal error_tail
            try:
                if process.stderr is None:
                    raise VideoCutError("FFmpeg error pipe is unavailable")
                while chunk := process.stderr.read(4096):
                    with lock:
                        error_tail = (error_tail + chunk)[-16384:]
            except Exception as exc:
                with lock:
                    read_errors.append(str(exc)[:1000])
            finally:
                errors_done.set()
                changed.set()

        readers = (
            threading.Thread(target=read_progress, name="ffmpeg-progress", daemon=True),
            threading.Thread(target=read_errors_pipe, name="ffmpeg-errors", daemon=True),
        )
        started: list[threading.Thread] = []
        try:
            for reader in readers:
                reader.start()
                started.append(reader)
            last_reported = -1
            drain_deadline: float | None = None
            while True:
                changed.clear()
                if cancel_check is not None and cancel_check():
                    raise VideoCutCancelledError("Video operation was cancelled")
                with lock:
                    frame_count = latest_frame
                    pipe_errors = tuple(read_errors)
                if pipe_errors:
                    raise VideoCutError("Reading FFmpeg output failed: " + "; ".join(pipe_errors))
                if frame_count >= 0 and frame_count != last_reported:
                    last_reported = frame_count
                    if progress_callback is not None:
                        progress_callback(min(frame_count, expected_frames), expected_frames)
                return_code = process.poll()
                if return_code is not None:
                    if progress_done.is_set() and errors_done.is_set():
                        break
                    if drain_deadline is None:
                        drain_deadline = time.monotonic() + 2.0
                    elif time.monotonic() >= drain_deadline:
                        raise VideoCutError("FFmpeg exited but its output pipes did not close")
                changed.wait(0.05)
            if return_code != 0:
                raise VideoCutError(
                    f"FFmpeg exited with code {return_code}: {cls._short_error(error_tail)}"
                )
            if frame_count != expected_frames:
                raise VideoCutError(
                    f"FFmpeg produced {max(0, frame_count)} frames; expected {expected_frames}"
                )
        finally:
            try:
                cls._terminate_process(process)
            finally:
                deadline = time.monotonic() + 2.0
                for reader in started:
                    reader.join(max(0.0, deadline - time.monotonic()))
                # Closing a buffered stream held by a blocked reader would hang here.
                for stream, done in (
                    (process.stdout, progress_done), (process.stderr, errors_done),
                ):
                    if stream is not None and done.is_set():
                        stream.close()

    @staticmethod
    def _terminate_process(process: subprocess.Popen) -> None:
        if process.poll() is not None:
            return
        try:
            process.terminate()
        except OSError:
            if process.poll() is None:
                raise
            return
        try:
            process.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2.0)

    @staticmethod
    def _parse_ffmpeg_progress_line(line: str) -> tuple[str, str]:
        key, separator, value = str(line or "").strip().partition("=")
        if not separator:
            return "", ""
        return key.strip(), value.strip()

    @staticmethod
    def _ffmpeg_keep_filter(kept_ranges: tuple[VideoCutRange, ...]) -> str:
        if len(kept_ranges) == 1:
            item = kept_ranges[0]
            return (
                f"[0:v]trim=start_frame={item.start_frame}:"
                f"end_frame={item.end_frame + 1},setpts=PTS-STARTPTS[outv]"
            )
        parts: list[str] = []
        labels: list[str] = []
        for index, item in enumerate(kept_ranges):
            label = f"v{index}"
            labels.append(f"[{label}]")
            parts.append(
                f"[0:v]trim=start_frame={item.start_frame}:"
                f"end_frame={item.end_frame + 1},setpts=PTS-STARTPTS[{label}]"
            )
        parts.append(
            "".join(labels) + f"concat=n={len(kept_ranges)}:v=1:a=0[outv]"
        )
        return ";".join(parts)

    @staticmethod
    def _source_has_audio(source_path: Path) -> bool:
        try:
            import av

            container = av.open(str(source_path))
            try:
                return any(stream.type == "audio" for stream in container.streams)
            finally:
                container.close()
        except Exception as exc:
            logger.warning(
                "Video cut audio probe failed: source=%s error=%s",
                source_path.name,
                exc,
            )
            return False

    @staticmethod
    def _short_error(stderr: str) -> str:
        lines = [line.strip() for line in str(stderr or "").splitlines() if line.strip()]
        if not lines:
            return "no FFmpeg error output"
        return " | ".join(lines[-4:])[:1000]

    def _write_manifest(
        self,
        *,
        request: VideoCutRequest,
        result: VideoCutResult,
        source_frame_count: int,
        source_label: str,
    ) -> Path:
        manifest_path = result.output_path.with_suffix(
            result.output_path.suffix + ".screph_cut.json"
        )
        payload = {
            "json_role": "screph_video_cut_manifest",
            "algorithm_version": self.algorithm_version,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "source": {
                "label": source_label,
                "frame_count": source_frame_count,
                "fps": float(request.fps or 0.0),
                "codec_policy": request.codec_policy,
            },
            "output": {
                "path": str(result.output_path),
                "frame_count": result.output_frame_count,
            },
            "deleted_ranges": [
                {"start_frame": item.start_frame, "end_frame": item.end_frame}
                for item in result.deleted_ranges
            ],
            "kept_ranges": [
                {"start_frame": item.start_frame, "end_frame": item.end_frame}
                for item in result.kept_ranges
            ],
            "warnings": list(result.warnings),
        }
        write_json_atomic(manifest_path, payload, overwrite=request.overwrite)
        return manifest_path


def normalize_video_cut_ranges(
    ranges: Iterable[VideoCutRange | tuple[int, int]],
    *,
    frame_count: int = 0,
) -> tuple[VideoCutRange, ...]:
    normalized: list[tuple[int, int]] = []
    max_frame = int(frame_count) - 1 if int(frame_count or 0) > 0 else None
    for raw_range in ranges or ():
        if isinstance(raw_range, VideoCutRange):
            raw_start = raw_range.start_frame
            raw_end = raw_range.end_frame
        else:
            try:
                raw_start, raw_end = raw_range
            except (TypeError, ValueError):
                continue
        try:
            start_frame = int(raw_start)
            end_frame = int(raw_end)
        except (TypeError, ValueError):
            continue
        if end_frame < start_frame:
            start_frame, end_frame = end_frame, start_frame
        if end_frame < 0:
            continue
        start_frame = max(0, start_frame)
        end_frame = max(0, end_frame)
        if max_frame is not None:
            if start_frame > max_frame:
                continue
            end_frame = min(end_frame, max_frame)
        normalized.append((start_frame, end_frame))
    if not normalized:
        return ()
    normalized.sort()
    merged: list[tuple[int, int]] = []
    for start_frame, end_frame in normalized:
        if not merged or start_frame > merged[-1][1] + 1:
            merged.append((start_frame, end_frame))
            continue
        previous_start, previous_end = merged[-1]
        merged[-1] = (previous_start, max(previous_end, end_frame))
    return tuple(VideoCutRange(start, end) for start, end in merged)


def kept_video_ranges(
    delete_ranges: Iterable[VideoCutRange | tuple[int, int]],
    frame_count: int,
) -> tuple[VideoCutRange, ...]:
    normalized = normalize_video_cut_ranges(delete_ranges, frame_count=frame_count)
    total_frames = max(0, int(frame_count or 0))
    if total_frames <= 0:
        return ()
    kept: list[VideoCutRange] = []
    cursor = 0
    for delete_range in normalized:
        if delete_range.start_frame > cursor:
            kept.append(VideoCutRange(cursor, delete_range.start_frame - 1))
        cursor = max(cursor, delete_range.end_frame + 1)
        if cursor >= total_frames:
            break
    if cursor < total_frames:
        kept.append(VideoCutRange(cursor, total_frames - 1))
    return tuple(kept)


class _DeleteRangeCursor:
    def __init__(self, ranges: tuple[VideoCutRange, ...]) -> None:
        self._ranges = ranges
        self._index = 0

    def contains(self, frame_index: int) -> bool:
        while (
            self._index < len(self._ranges)
            and frame_index > self._ranges[self._index].end_frame
        ):
            self._index += 1
        if self._index >= len(self._ranges):
            return False
        current = self._ranges[self._index]
        return current.start_frame <= frame_index <= current.end_frame
