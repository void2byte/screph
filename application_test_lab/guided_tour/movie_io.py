"""A bounded PNG queue and honest time-based editing; no GUI/remote eval."""
from __future__ import annotations
from pathlib import Path
from queue import Full, Queue
import re
from threading import Thread
from time import monotonic
from .io_utils import owned_path, rgba_png


class PngWriter:
    def __init__(self, root: Path, *, capacity: int = 6, max_bytes: int = 2_000_000_000):
        if type(capacity) is not int or capacity < 1 or max_bytes < 1:
            raise ValueError('Queue capacity and recording limit must be positive')
        self.root = root
        self.queue: Queue = Queue(maxsize=capacity)
        self.max_bytes = max_bytes
        self.bytes_written = 0
        self.written = 0
        self.error: str = ''
        self.closed = False
        self.thread = Thread(target=self._run, name='ScrephTourPngWriter', daemon=True)
        self.thread.start()

    def submit(self, name: str, width: int, height: int, rgba: bytes) -> None:
        if self.closed or self.error:
            raise RuntimeError(self.error or 'Recording is already closed')
        if not re.fullmatch(r'frames/\d{6}\.png', name):
            raise ValueError('Invalid video frame name')
        if type(rgba) is not bytes or len(rgba) != width * height * 4:
            raise ValueError('A detached, immutable copy of the pixels is required')
        try:
            self.queue.put_nowait((name, width, height, rgba))
        except Full as exc:
            self.error = 'Recording queue is full. Recording stopped to prevent silent frame loss.'
            raise RuntimeError(self.error) from exc

    def _run(self) -> None:
        while True:
            item = self.queue.get()
            try:
                if item is None:
                    return
                if self.error:
                    continue
                name, width, height, rgba = item
                data = rgba_png(width, height, rgba)
                if self.bytes_written + len(data) > self.max_bytes:
                    raise OSError('Movie frame size limit exceeded')
                path = owned_path(self.root, name)
                path.parent.mkdir(exist_ok=True)
                with path.open('xb') as f:
                    f.write(data)
                self.bytes_written += len(data)
                self.written += 1
            except Exception as exc:
                self.error = f'{type(exc).__name__}: {exc}'
            finally:
                self.queue.task_done()

    def close(self, timeout: float = 8.0) -> None:
        if self.closed:
            if self.thread.is_alive():
                raise RuntimeError('The writer did not stop. Shut down the managed process.')
            if self.error:
                raise RuntimeError(self.error)
            return
        self.closed = True
        deadline = monotonic() + timeout
        try:
            self.queue.put(None, timeout=max(0.01, timeout / 2))
        except Full as exc:
            raise RuntimeError('Could not close the PNG queue. Shut down the managed process.') from exc
        self.thread.join(max(0.01, deadline - monotonic()))
        if self.thread.is_alive():
            raise RuntimeError('The PNG writer timed out while stopping. Shut down the managed process.')
        if self.error:
            raise RuntimeError(self.error)


def concat_text(frames: list[dict]) -> str:
    if not frames:
        raise ValueError('No frames were recorded')
    lines = ['ffconcat version 1.0']
    for item in frames:
        if not re.fullmatch(r'frames/\d{6}\.png', item['file']):
            raise ValueError('Unsafe concat path')
        duration = float(item['duration'])
        if not 0 < duration <= 120:
            raise ValueError('Invalid video frame duration')
        # image2 defaults to 25 Hz, which quantizes packet PTS to 40 ms.
        # Match the six-decimal concat clock without changing recorded times.
        lines += [f"file '{item['file']}'", 'option framerate 1000000',
                  f'duration {duration:.6f}']
    # The last duration is taken into account by the concat demuxer only with the next packet.
    lines += [f"file '{frames[-1]['file']}'", 'option framerate 1000000']
    return '\n'.join(lines) + '\n'


def srt_text(segments: list[dict]) -> str:
    def stamp(seconds: float) -> str:
        ms = round(seconds * 1000)
        hours, ms = divmod(ms, 3_600_000)
        minutes, ms = divmod(ms, 60_000)
        seconds, ms = divmod(ms, 1000)
        return f'{hours:02}:{minutes:02}:{seconds:02},{ms:03}'
    cues, cursor = [], 0.0
    for segment in segments:
        duration = float(segment['duration'])
        if duration <= 0:
            continue
        text = segment['narration'].replace('\r', '').strip()
        cues.append(f"{len(cues)+1}\n{stamp(cursor)} --> {stamp(cursor+duration)}\n{text}\n")
        cursor += duration
    return '\n'.join(cues)
