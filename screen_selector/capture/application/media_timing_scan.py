"""Bounded, cancellable exact-PTS preparation for the media-import worker."""
from __future__ import annotations

from fractions import Fraction
from pathlib import Path
import time
from typing import Callable

from ..domain.external_sources import MediaSourceValidationCancelled
from ..domain.media_timing import MAX_TIMING_FRAMES, MediaTimeMap


class MediaTimingUnavailable(RuntimeError):
    pass


def scan_video_timing(
    path: Path, *, expected_frames: int,
    cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int], None] | None = None,
    max_frames: int = MAX_TIMING_FRAMES, max_seconds: float = 120.0,
) -> MediaTimeMap:
    """Decode one frame at a time, retaining only PTS/duration, never pixels.

    Presentation order matches decoded source ordinals, including B-frames.
    Rational conversion avoids floating-point drift and preserves source origin.
    """
    if not 0 < expected_frames <= max_frames <= MAX_TIMING_FRAMES:
        raise MediaTimingUnavailable("Video exceeds the exact-timing frame budget")
    if max_seconds <= 0:
        raise ValueError("Timing scan budget must be positive")
    if cancelled is not None and cancelled():
        raise MediaSourceValidationCancelled("Media timing scan cancelled")
    try:
        import av
    except Exception as exc:
        raise MediaTimingUnavailable(f"PyAV exact timing is unavailable: {exc}") from exc
    pts, durations = [], []
    started = time.monotonic()
    try:
        before = path.stat()
        with av.open(str(path), timeout=(5.0, 5.0)) as container:
            stream = container.streams.video[0]
            if stream.codec_context.width * stream.codec_context.height > 40_000_000:
                raise MediaTimingUnavailable("Video exceeds the exact-timing decoded-pixel budget")
            for frame in container.decode(video=0):
                if cancelled is not None and cancelled():
                    raise MediaSourceValidationCancelled("Media timing scan cancelled")
                if len(pts) >= max_frames or time.monotonic() - started > max_seconds:
                    raise MediaTimingUnavailable("Video exceeds the exact-timing scan budget")
                if frame.pts is None or frame.time_base is None:
                    raise MediaTimingUnavailable("Video frame has no original PTS/time base")
                pts.append(round(Fraction(frame.pts) * frame.time_base * 1_000_000_000))
                duration = getattr(frame, "duration", None)
                durations.append(round(Fraction(duration) * frame.time_base * 1_000_000_000)
                                 if duration is not None and duration > 0 else None)
                if progress is not None and len(pts) % 250 == 0:
                    progress(len(pts))
        after = path.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise MediaTimingUnavailable("Video changed during exact-timing preparation")
        return MediaTimeMap(tuple(pts), tuple(durations), after.st_size, after.st_mtime_ns)
    except (MediaSourceValidationCancelled, MediaTimingUnavailable):
        raise
    except Exception as exc:
        raise MediaTimingUnavailable(f"Exact video timing could not be prepared: {exc}") from exc
