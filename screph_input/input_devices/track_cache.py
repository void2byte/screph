"""Binary cache of parsed and prepared trajectory sets; no device or cursor access.

Parsing the bundled 12 MB XML and preparing its clock took 15-20 s at the start of
every input process. The recordings stay the only source: an entry is addressed by
the SHA-256 of the exact XML bytes (and, for prepared clocks, of the planner's own
sources), carries the digest of its payload, and is rebuilt when anything differs.
The cache is evidence-free convenience: any failure to read or write it is ignored.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import sys
import tempfile
from pathlib import Path

from screph_input.mouse_tracks import MAX_FILE_BYTES, MouseTrack, load_mouse_tracks

_FORMAT = b"screph-track-cache-2\n"
_KEEP_ENTRIES = 8
_MAX_ENTRY_BYTES = 128 * 1024 * 1024
_parsed: dict[str, tuple[MouseTrack, ...]] = {}


def _directory() -> Path:
    from screph_input.track_paths import track_cache_directory
    return track_cache_directory()


def _entry(kind: str, key: str) -> Path:
    name = hashlib.sha256(f"{sys.version_info[:3]}|{key}".encode("utf-8")).hexdigest()
    return _directory() / f"{name}.{kind}"


def _numbers(value):
    """The cache holds only nested tuples of finite motion data, never Python objects."""
    if isinstance(value, list):
        return tuple(_numbers(item) for item in value)
    if value is None or type(value) in (bool, int) or (type(value) is float and math.isfinite(value)):
        return value
    raise ValueError("Invalid motion cache value")


def read_entry(kind: str, key: str):
    """Return the stored value, or None when it is absent, foreign or damaged."""
    try:
        with _entry(kind, key).open("rb") as stream:
            data = stream.read(_MAX_ENTRY_BYTES + 1)
        if len(data) > _MAX_ENTRY_BYTES:
            return None
        header = len(_FORMAT) + 32
        if not data.startswith(_FORMAT) or len(data) <= header:
            return None
        payload = data[header:]
        # The digest checks for corruption. The cache itself is not trusted.
        if hashlib.sha256(payload).digest() != data[len(_FORMAT):header]:
            return None
        rows = json.loads(payload)
        return _numbers(rows) if isinstance(rows, list) else None
    except Exception:
        return None


def write_entry(kind: str, key: str, value) -> None:
    temporary = None
    try:
        path = _entry(kind, key)
        payload = json.dumps(value, allow_nan=False, separators=(",", ":")).encode("ascii")
        if len(_FORMAT) + 32 + len(payload) > _MAX_ENTRY_BYTES:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(_FORMAT + hashlib.sha256(payload).digest() + payload)
        os.replace(temporary, path)
        temporary = None
        entries = sorted(path.parent.glob(f"*.{kind}"), key=lambda item: item.stat().st_mtime)
        for stale in entries[:-_KEEP_ENTRIES]:
            stale.unlink(missing_ok=True)
    except Exception:
        pass
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def _file_digest(path: Path) -> str | None:
    try:
        with path.open("rb") as stream:
            payload = stream.read(MAX_FILE_BYTES + 1)
    except OSError:
        return None
    if len(payload) > MAX_FILE_BYTES:
        return None
    return hashlib.sha256(payload).hexdigest()


def load_tracks(path: Path) -> list[MouseTrack]:
    """Same result and errors as load_mouse_tracks; repeated loads skip the XML parser."""
    path = Path(path)
    digest = _file_digest(path)
    if digest is None:
        return load_mouse_tracks(path)  # The codec reports the exact failure.
    tracks = _parsed.get(digest)
    if tracks is None:
        stored = read_entry("tracks", digest)
        if stored is not None:
            try:
                tracks = tuple(MouseTrack(*row) for row in stored)
                if not tracks:
                    raise ValueError("empty track set")
                for track in tracks:
                    track.validate()
            except Exception:
                tracks = None
        if tracks is None:
            tracks = tuple(load_mouse_tracks(path))
            # Keep only a parse of exactly the bytes that were addressed.
            if _file_digest(path) != digest:
                return list(tracks)
            write_entry("tracks", digest, tuple(
                (track.points, track.times, track.button_rect) for track in tracks))
        if len(_parsed) >= _KEEP_ENTRIES:
            _parsed.clear()
        _parsed[digest] = tracks
    return list(tracks)


def tracks_digest(tracks) -> str:
    digest = hashlib.sha256()
    for track in tracks:
        digest.update(repr((track.points, track.times)).encode("ascii"))
    return digest.hexdigest()


def sources_digest(*modules) -> str | None:
    """Digest of the planner's own code: a changed planner never reads an old clock."""
    try:
        digest = hashlib.sha256()
        for module in modules:
            digest.update(Path(module.__file__).read_bytes().replace(b"\r\n", b"\n"))
        return digest.hexdigest()
    except Exception:
        return None
