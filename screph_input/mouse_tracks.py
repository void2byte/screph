"""Mouse trajectory data, passive recording and the shared XML file contract.

Coordinates are local to the recording surface; timestamps are milliseconds.
The same codec is used by the collector and every relative-input backend.
"""

from __future__ import annotations

import math
import os
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree as XML

from defusedxml import ElementTree as SafeXML
from defusedxml.common import DefusedXmlException

MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_TRACK_POINTS = 20_000


class MouseTrackError(ValueError):
    """A trajectory set cannot be recorded, read or saved."""


@dataclass(frozen=True)
class MouseTrack:
    points: tuple[tuple[int, int], ...]
    times: tuple[int, ...]
    button_rect: tuple[int, int, int, int] | None = None
    # End vertex and original elapsed milliseconds of each measured edge.
    # The origin (0, 0) is implicit. Unprocessed recordings use times directly.
    recorded_clock: tuple[tuple[int, int], ...] = ()

    @property
    def direct_distance(self) -> float:
        return (
            math.dist(self.points[0], self.points[-1]) if len(self.points) >= 2 else 0.0
        )

    @property
    def curve_length(self) -> float:
        return sum(math.dist(a, b) for a, b in zip(self.points, self.points[1:]))

    @property
    def duration_ms(self) -> int:
        return self.times[-1] - self.times[0] if self.times else 0

    def validate(self) -> None:
        if not 2 <= len(self.points) <= MAX_TRACK_POINTS or len(self.points) != len(
            self.times
        ):
            raise MouseTrackError(
                "A track needs 2..20000 matching positions and timestamps"
            )
        if any(
            len(p) != 2
            or any(type(v) is not int or not -(2**31) <= v < 2**31 for v in p)
            for p in self.points
        ):
            raise MouseTrackError(
                "Track positions must be signed 32-bit integer coordinate pairs"
            )
        if any(type(t) is not int or not 0 <= t < 2**63 for t in self.times):
            raise MouseTrackError(
                "Track timestamps must be non-negative integer milliseconds"
            )
        self.validate_motion()
        if self.button_rect is not None:
            if (
                len(self.button_rect) != 4
                or any(type(v) is not int for v in self.button_rect)
                or min(self.button_rect[2:]) <= 0
            ):
                raise MouseTrackError(
                    "Target rectangle must have positive integer dimensions"
                )

    def validate_motion(self) -> None:
        """Shared checks after the XML or binary reader has verified types, ranges and counts."""
        if self.duration_ms <= 0 or any(
            a > b for a, b in zip(self.times, self.times[1:])
        ):
            raise MouseTrackError(
                "Track timestamps must increase and duration must be positive"
            )
        if self.duration_ms > 60_000:
            raise MouseTrackError("A mouse track cannot exceed 60 seconds")
        if self.direct_distance == 0:
            raise MouseTrackError("Track start and end must differ")
        if self.recorded_clock:
            index = elapsed = 0
            for end, stamp in self.recorded_clock:
                if (type(end) is not int or type(stamp) is not int or
                        not index < end < len(self.points) or not elapsed < stamp <= 60_000):
                    raise MouseTrackError("Invalid recorded clock anchor")
                index, elapsed = end, stamp
            if index != len(self.points) - 1 or any(a == b for a, b in zip(self.times, self.times[1:])):
                raise MouseTrackError("Recorded clock does not match the sampled path")


def load_mouse_tracks(path: Path) -> list[MouseTrack]:
    path = Path(path)
    try:
        with path.open("rb") as stream:
            payload = stream.read(MAX_FILE_BYTES + 1)
        if len(payload) > MAX_FILE_BYTES:
            raise MouseTrackError("Mouse track XML exceeds 32 MiB")
        root = SafeXML.fromstring(payload)
        if root.tag != "Data" or root.find("Clicks") is None:
            raise MouseTrackError("Expected Data/Clicks in mouse track XML")
        tracks = []
        for index, click in enumerate(root.findall("./Clicks/Click"), 1):
            try:
                points, times = [], []
                for move in click.findall("./MouseMoves/MouseMove"):
                    pos = move.find("Position")
                    if pos is None:
                        raise MouseTrackError("Missing mouse position")
                    points.append((int(pos.attrib["x"]), int(pos.attrib["y"])))
                    times.append(int(move.findtext("MoveTime", "")))
                rect_node = click.find("ButtonRect")
                rect = (
                    tuple(
                        int(rect_node.attrib[key])
                        for key in ("x", "y", "width", "height")
                    )
                    if rect_node is not None
                    else None
                )
                clock = tuple(tuple(map(int, item.split(":"))) for item in
                              click.findtext("RecordedClock", "").split())
                track = MouseTrack(tuple(points), tuple(times), rect, clock)
                track.validate()
                tracks.append(track)
            except (ValueError, KeyError) as exc:
                raise MouseTrackError(f"Invalid track #{index}: {exc}") from exc
        if not tracks:
            raise MouseTrackError("Mouse track set is empty")
        return tracks
    except (OSError, XML.ParseError, DefusedXmlException, ValueError) as exc:
        raise MouseTrackError(f"Cannot load mouse tracks from {path}: {exc}") from exc


def save_mouse_tracks(path: Path, tracks: list[MouseTrack]) -> Path:
    """Validate before writing, then atomically replace the user-selected file."""
    path = Path(path).resolve()
    if not tracks:
        raise MouseTrackError("Cannot save an empty mouse track set")
    root = XML.Element("Data")
    clicks = XML.SubElement(root, "Clicks")
    for track in tracks:
        track.validate()
        click = XML.SubElement(clicks, "Click")
        if track.button_rect is not None:
            x, y, width, height = track.button_rect
            XML.SubElement(
                click,
                "ButtonRect",
                x=str(x),
                y=str(y),
                width=str(width),
                height=str(height),
            )
            XML.SubElement(
                click,
                "ClickPosition",
                x=str(track.points[-1][0] - x),
                y=str(track.points[-1][1] - y),
            )
        XML.SubElement(
            click,
            "WindowPosition",
            x=str(track.points[-1][0]),
            y=str(track.points[-1][1]),
        )
        XML.SubElement(click, "ClickTime").text = str(track.times[-1])
        if track.recorded_clock:
            XML.SubElement(click, "RecordedClock").text = " ".join(
                f"{end}:{stamp}" for end, stamp in track.recorded_clock)
        moves = XML.SubElement(click, "MouseMoves")
        for (x, y), elapsed in zip(track.points, track.times):
            move = XML.SubElement(moves, "MouseMove")
            XML.SubElement(move, "Position", x=str(x), y=str(y))
            XML.SubElement(move, "MoveTime").text = str(elapsed)
    XML.indent(root)
    payload = XML.tostring(root, encoding="utf-8", xml_declaration=True)
    if len(payload) > MAX_FILE_BYTES:
        raise MouseTrackError(
            "Mouse track XML exceeds 32 MiB; save fewer tracks per set"
        )
    temporary = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            dir=path.parent, suffix=".tmp", delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except OSError as exc:
        raise MouseTrackError(f"Cannot save mouse tracks to {path}: {exc}") from exc
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return path


class TrackRecorder:
    """One click-to-click segment. No hooks, timers or input injection."""

    def __init__(self, clock=time.monotonic) -> None:
        self._clock = clock
        self.points: list[tuple[int, int]] = []
        self.times: list[int] = []
        self._started: float | None = None

    def cancel(self) -> None:
        self.points.clear()
        self.times.clear()
        self._started = None

    @property
    def elapsed_ms(self) -> int | None:
        if self._started is None:
            return None
        return round((self._clock() - self._started) * 1000)

    def begin(self, point: tuple[int, int]) -> None:
        self.cancel()
        self._started = self._clock()
        self.points.append(point)
        self.times.append(0)

    def sample(self, point: tuple[int, int]) -> None:
        if self._started is None:
            return
        elapsed = round((self._clock() - self._started) * 1000)
        if elapsed > 60_000 or len(self.points) >= MAX_TRACK_POINTS:
            self.cancel()
            raise MouseTrackError(
                "Recording limit reached; click the target to start again"
            )
        if point != self.points[-1]:
            if elapsed == self.times[-1]:
                # One observed position per millisecond. Preserve the initial
                # click anchor; later samples in the same tick replace its end.
                if len(self.points) > 1:
                    self.points[-1] = point
                return
            self.points.append(point)
            self.times.append(elapsed)

    def finish(
        self, point: tuple[int, int], rect: tuple[int, int, int, int]
    ) -> MouseTrack | None:
        if self._started is None:
            return None
        self.sample(point)
        track = MouseTrack(tuple(self.points), tuple(self.times), rect)
        self.cancel()
        track.validate()
        return track
