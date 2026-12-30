"""Prepare immutable motion data while a live session is starting. No device access."""
from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor, wait
from functools import lru_cache
from pathlib import Path
import time

from .errors import InputCancelled, InputEmulationError


# One reader per process. Concurrent sessions queue behind the same build and
# reuse its result. No thread starts until a live session requests preparation.
_reader = ThreadPoolExecutor(max_workers=1, thread_name_prefix="input-tracks")


def track_file_signature(path: Path) -> tuple:
    stat = path.stat()
    return (path, stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size)


def check_track_file(signature: tuple) -> None:
    path = signature[0]
    try:
        unchanged = track_file_signature(path) == signature
    except OSError as exc:
        raise InputEmulationError(f"Mouse track file changed while loading: {path}") from exc
    if not unchanged:
        raise InputEmulationError(f"Mouse track file changed while loading: {path}")


@lru_cache(maxsize=1)
def _prepare(signature: tuple, factor: float):
    from .motion import _load_tracks, _prepare_track_database

    tracks = tuple(_load_tracks(signature[0]))
    database = _prepare_track_database(tracks, factor)
    check_track_file(signature)
    return database


def _load_configured_tracks():
    from screph_input.settings import load_input_emulation_settings
    from screph_input.track_paths import bundled_tracks_path

    settings = load_input_emulation_settings(allow_missing=False)
    path = Path(settings["mouse_tracks_file"]) if settings["mouse_tracks_file"] else bundled_tracks_path()
    try:
        signature = track_file_signature(path)
    except OSError as exc:
        raise InputEmulationError(f"Mouse track file is unavailable: {path}") from exc
    return signature, _prepare(signature, float(settings["mouse_move_duration"]))


def start_track_preparation() -> Future:
    return _reader.submit(_load_configured_tracks)


def wait_for_tracks(job: Future, check, *, deadline=None):
    """No action lock while waiting. STOP and the opening deadline remain effective."""
    while True:
        check()
        remaining = .025 if deadline is None else min(.025, deadline - time.monotonic())
        if remaining <= 0:
            raise InputCancelled("Mouse track preparation exceeded the opening deadline")
        if job.done():
            return job.result()
        wait((job,), timeout=remaining)
