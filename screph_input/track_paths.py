"""Locations of the bundled and personal mouse-trajectory sets."""

from pathlib import Path

from .paths import legacy_runtime_file, resource_file, runtime_file


def bundled_tracks_path() -> Path:
    return resource_file("MouseMoveData.xml")


def user_tracks_directory() -> Path:
    """Personal recordings; a directory made before the library existed is still used."""
    path = runtime_file("mouse_tracks")
    if not path.exists():
        legacy = legacy_runtime_file("mouse_tracks")
        if legacy.exists():
            return legacy
    return path


def track_cache_directory() -> Path:
    """Rebuildable binary copies of parsed sets; never a source of recordings."""
    return runtime_file("mouse_track_cache")
