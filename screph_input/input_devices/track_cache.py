"""Binary cache of parsed and prepared trajectory sets; no device or cursor access.

Parsing the bundled 12 MB XML and preparing its clock took 15-20 s at the start of
every input process. The recordings stay the only source: an entry is addressed by
the SHA-256 of the exact XML bytes (and, for prepared clocks, of the planner's own
sources), carries the digest of its payload, and is rebuilt when anything differs.
The cache is evidence-free convenience: any failure to read or write it is ignored.
"""
from __future__ import annotations

import hashlib
import math
import os
import struct
import sys
import tempfile
from pathlib import Path

from screph_input.mouse_tracks import MAX_FILE_BYTES, MAX_TRACK_POINTS, MouseTrack, load_mouse_tracks
from screph_input.track_sampling import MAX_PACED_SAMPLES
from .protocol import HID_REPORT_MAX_MOVE_STEP

_FORMAT = b"SCRPHM\x06"
# Little endian. The XML contract bounds each track to 20,000 points and 60,000 ms.
_COUNT = struct.Struct("<I")
_LENGTH = struct.Struct("<H")
_POINT = struct.Struct("<ii")
_ANCHOR = struct.Struct("<HH")
# Source index, timing/command counts, minimum delay, curvature, forward and ordinary flags.
_CLOCK = struct.Struct("<IIIddBB")
_TIMING = struct.Struct("<dId")
_COMMAND = struct.Struct("<bbd")
MAX_PREPARED_SAMPLES = 1_000_000
_KEEP_ENTRIES = 8
_MAX_ENTRY_BYTES = 128 * 1024 * 1024
_parsed: dict[str, tuple[MouseTrack, ...]] = {}


def _directory() -> Path:
    from screph_input.track_paths import track_cache_directory
    return track_cache_directory()


def _entry(kind: str, key: str) -> Path:
    name = hashlib.sha256(_FORMAT + f"{sys.version_info[:3]}|{key}".encode("utf-8")).hexdigest()
    return _directory() / f"{name}.{kind}"


def _relative_track(track: MouseTrack) -> MouseTrack:
    """Keep only path shape and elapsed milliseconds, including duplicate ticks."""
    def origin(axis):
        # Usually the first point. Keep even a full signed-32-bit span representable.
        return max(max(axis) - (2**31 - 1), min(axis[0], min(axis) + 2**31))

    x0, y0 = map(origin, zip(*track.points))
    t0 = track.times[0]
    return MouseTrack(tuple((x - x0, y - y0) for x, y in track.points),
                      tuple(t - t0 for t in track.times), recorded_clock=track.recorded_clock)


def _pack(kind, rows):
    data = bytearray(_COUNT.pack(len(rows)))
    if kind == "tracks":
        for track in rows:
            data.extend(_LENGTH.pack(len(track.points)))
            data.extend(b"".join(_POINT.pack(*p) for p in track.points))
            data.extend(struct.pack(f"<{len(track.times)}H", *track.times))
            data.extend(_LENGTH.pack(len(track.recorded_clock)))
            data.extend(b"".join(_ANCHOR.pack(*item) for item in track.recorded_clock))
    elif kind == "prepared":
        for index, timing, minimum, commands, curvature, forward, ordinary in rows:
            data.extend(_CLOCK.pack(index, len(timing), len(commands or ()), minimum, curvature, forward, ordinary))
            data.extend(b"".join(_TIMING.pack(*row) for row in timing))
            if commands:
                data.extend(b"".join(_COMMAND.pack(*row) for row in commands))
    else:
        raise ValueError("Unknown motion cache kind")
    return data


def _unpack(kind, data):
    """Read only bounded numeric arrays. A damaged entry is rebuilt from XML."""
    count, = _COUNT.unpack_from(data)
    offset = _COUNT.size
    total = 0
    rows = []
    if kind not in ("tracks", "prepared") or not 0 < count <= MAX_PREPARED_SAMPLES // 2:
        raise ValueError("Invalid motion cache header")

    def samples(layout, size):
        nonlocal offset
        end = offset + layout.size * size
        if end > len(data):
            raise ValueError("Truncated motion cache")
        block = data[offset:end]
        offset = end
        return tuple(layout.iter_unpack(block))

    for _ in range(count):
        if kind == "tracks":
            n, = _LENGTH.unpack_from(data, offset)
            offset += _LENGTH.size
            total += n
            if not 2 <= n <= MAX_TRACK_POINTS or total > MAX_PREPARED_SAMPLES:
                raise ValueError("Invalid track length")
            points = samples(_POINT, n)
            times = struct.unpack_from(f"<{n}H", data, offset)
            offset += 2 * n
            anchors, = _LENGTH.unpack_from(data, offset)
            offset += _LENGTH.size
            if anchors >= n:
                raise ValueError("Invalid recorded clock length")
            track = MouseTrack(points, times, recorded_clock=samples(_ANCHOR, anchors))
            # The counts and <ii / <H layouts already enforce the shape and integer bounds.
            track.validate_motion()
            if times[0] != 0:
                raise ValueError("Invalid track time origin")
            rows.append(track)
            continue

        index, n, m, minimum, curvature, forward, ordinary = _CLOCK.unpack_from(data, offset)
        offset += _CLOCK.size
        total += n + 1 + m
        if (index >= count or not 0 < n < MAX_TRACK_POINTS or m >= MAX_PACED_SAMPLES
                or total > MAX_PREPARED_SAMPLES or forward > 1 or ordinary > 1
                or not 0 < minimum < math.inf or not 0 <= curvature < math.inf):
            raise ValueError("Invalid prepared track")
        timing = samples(_TIMING, n)
        commands = samples(_COMMAND, m) if m else None
        if (any(not (0 < duration < math.inf and steps and 0 < delay < math.inf)
                for duration, steps, delay in timing)
                or sum(steps for _, steps, _ in timing) >= MAX_PACED_SAMPLES):
            raise ValueError("Invalid timing")
        if commands and any(abs(x) > HID_REPORT_MAX_MOVE_STEP or abs(y) > HID_REPORT_MAX_MOVE_STEP
                            or not 0 < delay < math.inf for x, y, delay in commands):
            raise ValueError("Invalid reference command")
        rows.append((index, timing, minimum, commands, curvature, bool(forward), bool(ordinary)))
    if offset != len(data):
        raise ValueError("Unexpected data after motion cache")
    return tuple(rows)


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
        payload = memoryview(data)[header:]
        # The digest checks for corruption. The cache itself is not trusted.
        if hashlib.sha256(payload).digest() != data[len(_FORMAT):header]:
            return None
        return _unpack(kind, payload)
    except Exception:
        return None


def write_entry(kind: str, key: str, value) -> None:
    temporary = None
    try:
        path = _entry(kind, key)
        payload = _pack(kind, value)
        if len(_FORMAT) + 32 + len(payload) > _MAX_ENTRY_BYTES:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(_FORMAT + hashlib.sha256(payload).digest())
            stream.write(payload)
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
    """Load replay-only data. Authoring and export continue using the original XML codec."""
    path = Path(path)
    digest = _file_digest(path)
    if digest is None:
        return [_relative_track(t) for t in load_mouse_tracks(path)]
    tracks = _parsed.get(digest)
    if tracks is None:
        tracks = read_entry("tracks", digest)
        if tracks is None:
            tracks = tuple(_relative_track(t) for t in load_mouse_tracks(path))
            # Keep only a parse of exactly the bytes that were addressed.
            if _file_digest(path) != digest:
                return list(tracks)
            write_entry("tracks", digest, tracks)
        if len(_parsed) >= _KEEP_ENTRIES:
            _parsed.clear()
        _parsed[digest] = tracks
    return list(tracks)


def tracks_digest(tracks) -> str:
    # The loader already hashed the XML. Reuse that key only for the exact immutable set.
    for key, cached in tuple(_parsed.items()):
        if len(cached) == len(tracks) and all(a is b for a, b in zip(cached, tracks)):
            return f"xml:{key}"
    digest = hashlib.sha256()
    for track in tracks:
        digest.update(repr((track.points, track.times, track.recorded_clock)).encode("ascii"))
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
