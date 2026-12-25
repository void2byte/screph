"""ffmpeg executable resolution for recognizers."""

from __future__ import annotations

from functools import lru_cache

from utils.ffmpeg_runtime import resolve_ffmpeg_executable


@lru_cache(maxsize=1)
def get_ffmpeg_executable() -> str:
    return resolve_ffmpeg_executable()


@lru_cache(maxsize=1)
def get_ffmpeg_path_alias() -> str:
    """Compatibility name for callers that now receive the verified source."""

    return get_ffmpeg_executable()


def prepend_ffmpeg_to_path() -> str:
    """Compatibility shim; never copy binaries or mutate process PATH."""

    return get_ffmpeg_path_alias()
