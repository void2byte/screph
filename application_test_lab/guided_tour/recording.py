"""QWidget capture of the managed window only; only bytes are passed to the worker."""
from __future__ import annotations
from pathlib import Path
import re
import shutil
from PySide6.QtCore import QObject, QPoint, QTimer, Qt
from PySide6.QtGui import QImage, QPainter
from .io_utils import digest, write_json
from .movie_io import PngWriter, concat_text, srt_text
from .window_observation import WindowObservation
from .window_capture import capture_window


def rgba_bytes(image: QImage) -> bytes:
    image = image.convertToFormat(QImage.Format.Format_RGBA8888)
    raw = bytes(image.constBits())
    stride, width = image.bytesPerLine(), image.width() * 4
    if len(raw) < stride * image.height():
        raise RuntimeError('Qt вернул неполный пиксельный буфер')
    return b''.join(raw[y * stride:y * stride + width] for y in range(image.height()))


def image_digest(image: QImage) -> str:
    return digest(rgba_bytes(image))


class TourRecording(QObject):
    def __init__(self, execution, *, video: bool, viewport=(1600, 1000), fps: int = 12,
                 max_bytes: int = 2_000_000_000):
        super().__init__(execution)
        self.execution = execution
        self.root = execution.output
        self.viewport = tuple(viewport)
        self.fps = fps
        requested_steps = getattr(execution, 'parameters', {}).get('video_steps', '')
        self.video_steps = frozenset(part.strip() for part in requested_steps.split(',') if part.strip())
        if any(not re.fullmatch(r'[A-Za-z0-9_-]+', step) for step in self.video_steps):
            raise ValueError('Недопустимый идентификатор шага видеозаписи')
        self.frames: list[dict] = []
        self.segments: list[dict] = []
        self.audio_clips: list[dict] = []
        self.current_audio = None
        self.current = None
        self.last_time = 0.0
        self.error = ''
        self.closed = False
        self.observation = (WindowObservation(execution, pixels=rgba_bytes, parent=self)
                            if getattr(execution, "parameters", {}).get("debug_capture_actions", False)
                            else None)
        self.backpressure_events = 0
        self.duplicate_frames = 0
        self._last_frame_pixels = None
        self._last_frame_metadata = None
        self.writer = PngWriter(self.root, max_bytes=max_bytes) if video else None
        self.timer = QTimer(self)
        self.timer.setInterval(round(1000 / fps))
        self.timer.timeout.connect(self._tick)
        if video:
            self.timer.start()

    def start_step(self, step, narration: str, *, record: bool):
        self.end_step()
        record = record and (not self.video_steps or step['id'] in self.video_steps
                             or step['id'] == 'introduction')
        self._trace_step = step['id']
        self._trace_narration = narration
        self._trace_started = self.execution.clock.elapsed()
        from ..demo_timing import emit_timing
        emit_timing(self.execution, "step_start", recorded=bool(record and self.writer is not None))
        if not record or self.writer is None:
            return
        now = self.execution.clock.elapsed()
        self.current = {'id': step['id'], 'narration': narration, 'start': now,
                        'first_frame': len(self.frames), 'duration': 0.0,
                        'cut_before': bool(self.segments)}
        self.last_time = now
        self._capture()

    def end_step(self):
        self.end_audio()
        if getattr(self, "_trace_step", None) is not None:
            from ..demo_timing import emit_timing
            emit_timing(self.execution, "step_end",
                        duration_s=round(self.execution.clock.elapsed() - self._trace_started, 3))
            self._trace_step = None
        if self.current is None:
            return
        now = self.execution.clock.elapsed()
        if len(self.frames) > self.current['first_frame']:
            self._finish_frame(now)
        self.current['duration'] = sum(f['duration'] for f in self.frames[self.current['first_frame']:])
        self.current['last_frame'] = len(self.frames) - 1
        self.segments.append(self.current)
        self.current = None

    def start_audio(self, path, *, source_start=0.0):
        self.end_audio()
        if self.current is None or self.writer is None:
            return
        # Playback has already started; asset I/O must not shift its timeline.
        now = self.execution.clock.elapsed()
        checksum = digest(path.read_bytes())
        relative = f'audio/{checksum}{path.suffix.lower()}'
        target = self.root / relative
        target.parent.mkdir(exist_ok=True)
        if not target.exists():
            shutil.copyfile(path, target)
        offset = sum(segment['duration'] for segment in self.segments) + now - self.current['start']
        self.current_audio = {'file': relative, 'sha256': checksum, 'start': offset,
                              'source_start': source_start, 'started_at': now}

    def end_audio(self, *, duration=None):
        if self.current_audio is None:
            return
        clip, self.current_audio = self.current_audio, None
        elapsed = max(0.0, self.execution.clock.elapsed() - clip.pop('started_at'))
        clip['duration'] = elapsed if duration is None else min(elapsed, max(0.0, duration))
        if clip['duration'] > 0:
            self.audio_clips.append(clip)

    def _tick(self):
        if self.closed or self.current is None or self.execution.clock.paused:
            return
        try:
            self._capture()
        except Exception as exc:
            self.error = f'{type(exc).__name__}: {exc}'
            self.timer.stop()

    def _capture(self):
        if self.writer is None:
            return
        if getattr(self.writer, 'error', ''):
            raise RuntimeError(self.writer.error)
        if self.writer.queue.full():
            # Do not allocate another image when the bounded writer is busy.
            # The next sample extends the preceding frame's actual duration;
            # report this reduced sampling rate instead of discarding frames.
            self.backpressure_events += 1
            return
        host = self.execution.host
        if host is None or not host.isVisible() or host.isMinimized():
            raise RuntimeError('Снимаемое окно скрыто или свёрнуто')
        trace = self._native_trace("movie_capture")
        capture = capture_window(host, trace=trace) if trace else capture_window(host)
        image = capture.image
        if image.isNull():
            raise RuntimeError('Пустой снимок окна')
        source_size = [image.width(), image.height()]
        scaled = image.scaled(self.viewport[0], self.viewport[1],
                              Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        scaled.setDevicePixelRatio(1.0)
        canvas = QImage(*self.viewport, QImage.Format.Format_RGBA8888)
        canvas.fill(host.palette().window().color())
        painter = QPainter(canvas)
        painter.drawImage(QPoint((canvas.width()-scaled.width())//2, (canvas.height()-scaled.height())//2), scaled)
        painter.end()
        now = self.execution.clock.elapsed()
        pixels = rgba_bytes(canvas)
        metadata = {'source_pixels': source_size, 'host': type(host).__name__,
                    'capture_bounds': list(capture.bounds.getRect()), 'popups': list(capture.popups),
                    'dpr': host.devicePixelRatioF()}
        has_frame = len(self.frames) > self.current['first_frame']
        if (has_frame and pixels == self._last_frame_pixels
                and metadata == self._last_frame_metadata and now - self.last_time < 110):
            # Compare the complete rendered bytes, not a lossy image metric or
            # a digest. Keep step boundaries and periodic keyframes explicit.
            self.duplicate_frames += 1
            return
        if has_frame:
            self._finish_frame(now)
        self._store_frame(pixels, metadata)
        # The first frame covers capture latency too; otherwise each cut
        # shortens the video timeline while audio retains that elapsed time.
        self.last_time = now if has_frame else self.current['start']

    def _store_frame(self, pixels, metadata):
        if len(self.frames) >= 30000:
            raise RuntimeError('Превышен лимит 30000 кадров')
        name = f'frames/{len(self.frames):06}.png'
        self.writer.submit(name, *self.viewport, pixels)
        self.frames.append({'file': name, 'duration': 1 / self.fps, **metadata})
        self._last_frame_pixels = pixels
        self._last_frame_metadata = metadata

    def _finish_frame(self, now):
        # A stalled GUI or a late close can exceed the concat contract's
        # 120-second frame limit. Represent that hold with ordinary bounded
        # writer submissions; never shorten the timeline or relax its limits.
        duration = max(0.001, now - self.last_time)
        while duration > 120:
            self.frames[-1]['duration'] = 120.0
            self._store_frame(self._last_frame_pixels, self._last_frame_metadata)
            self.last_time += 120
            duration = max(0.001, now - self.last_time)
        self.frames[-1]['duration'] = duration

    def check(self):
        if self.observation is not None:
            self.observation.check()
        if self.error or (self.writer and self.writer.error):
            raise RuntimeError(self.error or self.writer.error)

    def _native_trace(self, operation):
        """Bounded opt-in diagnostics for the unresolved GT-052 native stall."""
        if (not getattr(self.execution, "parameters", {}).get("debug_capture_actions", False)
                or getattr(self, "_trace_step", None) != "GT-052"):
            return None
        counts = getattr(self, "_native_trace_counts", None)
        if counts is None:
            self._native_trace_counts = counts = {}
        count = counts.get(operation, 0)
        limit = 512 if operation == "movie_capture" else 16
        if count >= limit:
            return None
        counts[operation] = count + 1
        def trace(phase):
            from ..demo_timing import emit_timing
            emit_timing(self.execution, "native_phase", operation=operation,
                        sample=count + 1, phase=phase)
        return trace

    def snapshot(self, name: str) -> dict:
        trace = self._native_trace("snapshot")
        if trace:
            trace("snapshot_enter")
        self.check()
        ex, host = self.execution, self.execution.host
        if Path(name).name != name or not name.endswith('.png'):
            raise ValueError('Недопустимое имя снимка')
        paths = {key: self.root / key / name for key in ('clean', 'annotated')}
        for path in paths.values():
            path.parent.mkdir(exist_ok=True)
            if path.exists():
                raise FileExistsError(path.name)
        overlay_visible = ex.overlay.isVisible()
        ex.overlay.hide()
        try:
            with ex.cursor.without_drawing():
                clean = (capture_window(host, trace=trace) if trace else capture_window(host)).image
                if clean.isNull() or not clean.save(str(paths['clean']), 'PNG'):
                    raise RuntimeError('Не удалось сохранить чистый PNG')
        finally:
            ex.overlay.setVisible(overlay_visible)
        annotated = (capture_window(host, trace=trace) if trace else capture_window(host)).image
        if annotated.isNull() or not annotated.save(str(paths['annotated']), 'PNG'):
            raise RuntimeError('Не удалось сохранить аннотированный PNG')
        if trace:
            trace("snapshot_exit")
        return {key: {'file': f'{key}/{name}', 'sha256': digest(path.read_bytes())}
                for key, path in paths.items()}

    def close(self):
        if self.closed:
            return
        self.timer.stop()
        self.closed = True
        status = 'disabled' if self.writer is None else 'passed'
        try:
            try:
                self.end_step()
            finally:
                try:
                    if self.observation is not None:
                        self.observation.close()
                finally:
                    if self.writer is not None:
                        self.writer.close()
            self.check()
        except Exception as exc:
            status = 'failed'
            self.error = f'{type(exc).__name__}: {exc}'
        write_json(self.root / 'movie.json', {
            'format': 'screph.tour-movie.v1', 'writer_status': status, 'error': self.error,
            'viewport': list(self.viewport), 'target_fps': self.fps,
            'requested_steps': sorted(self.video_steps),
            'frames': self.frames, 'segments': self.segments,
            'audio_clips': self.audio_clips,
            'frame_count': len(self.frames),
            'duration_seconds': sum(f['duration'] for f in self.frames),
            'capture_backpressure_events': self.backpressure_events,
            'capture_duplicate_frames': self.duplicate_frames,
            'actual_fps': len(self.frames) / max(.001, sum(f['duration'] for f in self.frames)),
            'pause_removed': True, 'window_only': True,
            'bytes_written': self.writer.bytes_written if self.writer else 0})
        if self.frames and status == 'passed':
            (self.root / 'movie.ffconcat').write_text(concat_text(self.frames), encoding='utf-8')
            (self.root / 'subtitles.ru.srt').write_text(srt_text(self.segments), encoding='utf-8')
        if self.error:
            raise RuntimeError(self.error)
