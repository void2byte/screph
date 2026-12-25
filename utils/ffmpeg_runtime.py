"""Shared FFmpeg executable resolution for application runtime consumers."""

from __future__ import annotations

import logging
import os
import shutil
from pathlib import Path


logger = logging.getLogger(__name__)


class FFmpegResolutionError(RuntimeError):
    """Raised when no configured FFmpeg executable can be used."""


def _existing_file(value: str) -> str:
    candidate_text = os.path.expandvars(str(value or "").strip())
    if not candidate_text:
        return ""
    candidate = Path(candidate_text).expanduser()
    if candidate.is_file():
        return str(candidate)
    discovered = shutil.which(candidate_text)
    return str(discovered or "")


def _managed_ffmpeg_executable() -> str:
    from runtime.dependencies.service import RuntimeDependencyService

    return RuntimeDependencyService().executable_path_for_component("video.runtime")


def _imageio_ffmpeg_executable() -> str:
    import imageio_ffmpeg

    return str(imageio_ffmpeg.get_ffmpeg_exe() or "").strip()


def resolve_ffmpeg_executable(*, allow_imageio_fallback: bool = True) -> str:
    """Resolve FFmpeg through one ordered policy shared by all consumers.

    The managed dependency service remains authoritative for the user's selected
    local/custom/global source. The system PATH and bundled imageio executable are
    compatibility fallbacks while Screph still supports both delivery models.
    """

    errors: list[str] = []
    explicit_value = os.environ.get("SCREPH_FFMPEG_EXE", "").strip()
    if explicit_value:
        explicit_path = _existing_file(explicit_value)
        if explicit_path:
            logger.info("Using FFmpeg from SCREPH_FFMPEG_EXE: %s", explicit_path)
            return explicit_path
        errors.append(f"SCREPH_FFMPEG_EXE is not executable: {explicit_value}")

    try:
        managed_value = _managed_ffmpeg_executable()
        managed_path = _existing_file(managed_value)
        if managed_path:
            logger.info("Using FFmpeg selected by runtime dependency manager: %s", managed_path)
            return managed_path
        errors.append(f"managed video.runtime path is not executable: {managed_value}")
    except Exception as exc:
        errors.append(f"video.runtime is not ready: {exc}")

    global_path = str(shutil.which("ffmpeg") or "")
    if global_path:
        logger.info("Using global FFmpeg from PATH: %s", global_path)
        return global_path
    errors.append("ffmpeg was not found on PATH")

    if allow_imageio_fallback:
        try:
            imageio_value = _imageio_ffmpeg_executable()
            imageio_path = _existing_file(imageio_value)
            if imageio_path:
                logger.info("Using bundled imageio-ffmpeg fallback: %s", imageio_path)
                return imageio_path
            errors.append(f"imageio-ffmpeg path is not executable: {imageio_value}")
        except Exception as exc:
            errors.append(f"imageio-ffmpeg is not ready: {exc}")

    raise FFmpegResolutionError(
        "FFmpeg executable was not found. Install or enable video.runtime, set "
        "SCREPH_FFMPEG_EXE, or add ffmpeg to PATH. Details: " + "; ".join(errors)
    )
