"""Pixel-space seam review aggregate, independent of Qt and Selector state."""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace
import hashlib
import math
import re
from typing import Any

import numpy as np

MAX_PIXELS = 16_000_000
MAX_CANDIDATES = 32
METHOD = "axis_gap_v1"
SCHEMA = "screph.welding.review"


@dataclass(frozen=True)
class Source:
    ref: str
    revision: int
    digest: str
    width: int
    height: int
    rect: tuple[float, float, float, float]

    @classmethod
    def capture(cls, snapshot: Any) -> Source:
        image = validate_image(snapshot.image)
        rect = tuple(float(v) for v in snapshot.rect)
        if len(rect) != 4 or not all(math.isfinite(v) for v in rect) or min(rect[2:]) <= 0:
            raise ValueError("Invalid source rectangle")
        if not isinstance(snapshot.source_ref, str) or not snapshot.source_ref or len(snapshot.source_ref) > 2048:
            raise ValueError("Source identity is required")
        if type(snapshot.source_revision) is not int or snapshot.source_revision < 0:
            raise ValueError("Invalid source revision")
        digest = hashlib.sha256()
        digest.update(str(image.shape).encode("ascii"))
        digest.update(image.tobytes(order="C"))
        return cls(snapshot.source_ref, snapshot.source_revision, digest.hexdigest(),
                   image.shape[1], image.shape[0], rect)

    def point(self, x: float, y: float) -> tuple[float, float]:
        return (self.rect[0] + x * self.rect[2] / self.width,
                self.rect[1] + y * self.rect[3] / self.height)


def validate_image(image: Any) -> np.ndarray:
    if not isinstance(image, np.ndarray) or image.dtype != np.uint8:
        raise ValueError("Expected an 8-bit image")
    if image.ndim not in (2, 3) or (image.ndim == 3 and image.shape[2] != 3):
        raise ValueError("Expected gray or BGR image")
    h, w = image.shape[:2]
    if min(h, w) < 8 or max(h, w) > 8192 or h * w > MAX_PIXELS:
        raise ValueError("Image must be 8..8192 pixels per side, at most 16 MP")
    return image


@dataclass(frozen=True)
class Parameters:
    min_gap: int = 2
    max_gap: int = 40
    contrast: int = 30
    support: float = 0.8

    def validate(self) -> None:
        if (type(self.min_gap) is not int or type(self.max_gap) is not int or
                not 2 <= self.min_gap <= self.max_gap <= 128 or
                type(self.contrast) is not int or not 5 <= self.contrast <= 200 or
                type(self.support) not in (float, int) or not 0.6 <= self.support <= 1):
            raise ValueError("Invalid gap extraction parameters")


@dataclass(frozen=True)
class Candidate:
    id: str
    start: tuple[float, float]
    end: tuple[float, float]
    gap_image_px: float | None
    support: float | None
    origin: str = METHOD
    status: str = "review"
    manual_edits: int = 0


@dataclass(frozen=True)
class Review:
    source: Source
    roi: tuple[int, int, int, int]
    parameters: Parameters
    candidates: tuple[Candidate, ...]
    outcome: str
    revision: int = 1
    method: str = METHOD
    coordinate_space: str = "source_image_px"

    def current(self, source: Source) -> bool:
        return self.source == source

    def edit(self, candidate_id: str, start: tuple[float, float], end: tuple[float, float]) -> Review:
        _validate_points(self.source, self.roi, start, end)
        old = next(c for c in self.candidates if c.id == candidate_id)
        new = replace(old, start=tuple(start), end=tuple(end), status="review",
                      manual_edits=old.manual_edits + 1, gap_image_px=None, support=None)
        return replace(self, candidates=tuple(new if c.id == candidate_id else c for c in self.candidates),
                       revision=self.revision + 1)

    def decide(self, candidate_id: str, status: str, current_source: Source) -> Review:
        if status not in {"accepted", "rejected"}:
            raise ValueError("Unknown review decision")
        if not self.current(current_source):
            raise ValueError("Source changed; run extraction again")
        if not any(c.id == candidate_id for c in self.candidates):
            raise ValueError("Candidate is missing")
        return replace(self, candidates=tuple(replace(c, status=status) if c.id == candidate_id else c
                                               for c in self.candidates), revision=self.revision + 1)

    def add_manual(self) -> Review:
        if len(self.candidates) >= MAX_CANDIDATES:
            raise ValueError("Candidate limit reached")
        x, y, w, h = self.roi
        existing = {c.id for c in self.candidates}
        candidate_id = next(f"manual-{n}" for n in range(1, MAX_CANDIDATES + 2) if f"manual-{n}" not in existing)
        candidate = Candidate(candidate_id, self.source.point(x + w / 2, y),
                              self.source.point(x + w / 2, y + h - 1), None, None, origin="manual")
        return replace(self, candidates=self.candidates + (candidate,), outcome="manual_review",
                       revision=self.revision + 1)

    def to_dict(self) -> dict:
        return {"schema": SCHEMA, "version": 1, **asdict(self)}


def validate_roi(source: Source, roi: tuple[int, int, int, int]) -> None:
    if len(roi) != 4 or any(type(v) is not int for v in roi):
        raise ValueError("ROI must contain four integers")
    x, y, w, h = roi
    if min(x, y) < 0 or min(w, h) < 8 or x + w > source.width or y + h > source.height:
        raise ValueError("ROI exceeds the source image")
    if w * h > 4_000_000 or max(w, h) > 4096:
        raise ValueError("ROI exceeds 4 MP or 4096 pixels per side")


def _validate_points(source: Source, roi, start, end) -> None:
    left, top = source.point(roi[0], roi[1])
    right, bottom = source.point(roi[0] + roi[2] - 1, roi[1] + roi[3] - 1)
    for point in (start, end):
        if len(point) != 2 or any(type(v) not in (float, int) or not math.isfinite(v) for v in point):
            raise ValueError("Invalid endpoint")
        if not (left <= point[0] <= right and top <= point[1] <= bottom):
            raise ValueError("Endpoints must remain inside the original ROI")
    if math.dist(start, end) < 1e-6:
        raise ValueError("Endpoints must be different")


def from_dict(data: dict) -> Review:
    """Strict v1 reader; loading never interprets paths or runs code."""
    _keys(data, {"schema", "version", "source", "roi", "parameters", "candidates", "outcome",
                 "revision", "method", "coordinate_space"})
    if data["schema"] != SCHEMA or type(data["version"]) is not int or data["version"] != 1:
        raise ValueError("Unsupported welding review schema")
    _keys(data["source"], {"ref", "revision", "digest", "width", "height", "rect"})
    source_data = data["source"]
    if (not isinstance(source_data["ref"], str) or not 1 <= len(source_data["ref"]) <= 2048 or
            type(source_data["revision"]) is not int or source_data["revision"] < 0 or
            not isinstance(source_data["digest"], str) or not re.fullmatch(r"[0-9a-f]{64}", source_data["digest"])):
        raise ValueError("Invalid source identity")
    w, h = source_data["width"], source_data["height"]
    if type(w) is not int or type(h) is not int or min(w, h) < 8 or max(w, h) > 8192 or w * h > MAX_PIXELS:
        raise ValueError("Invalid source dimensions")
    rect = _numbers(source_data["rect"], 4)
    if min(rect[2:]) <= 0:
        raise ValueError("Invalid source rectangle")
    source = Source(**{**source_data, "rect": rect})
    roi = tuple(data["roi"]) if isinstance(data["roi"], list) else ()
    validate_roi(source, roi)
    _keys(data["parameters"], {"min_gap", "max_gap", "contrast", "support"})
    params = Parameters(**data["parameters"])
    params.validate()
    if (data["method"] != METHOD or data["coordinate_space"] != "source_image_px" or
            data["outcome"] not in {"found", "empty", "ambiguous", "manual_review"} or
            type(data["revision"]) is not int or not 1 <= data["revision"] <= 1_000_000_000):
        raise ValueError("Invalid result provenance")
    if not isinstance(data["candidates"], list) or len(data["candidates"]) > MAX_CANDIDATES:
        raise ValueError("Invalid candidate collection")
    candidates = []
    ids = set()
    for item in data["candidates"]:
        _keys(item, {"id", "start", "end", "gap_image_px", "support", "origin", "status", "manual_edits"})
        if (not isinstance(item["id"], str) or not re.fullmatch(r"[a-z0-9-]{1,64}", item["id"]) or
                item["id"] in ids or item["origin"] not in {METHOD, "manual"} or
                item["status"] not in {"review", "accepted", "rejected"} or
                type(item["manual_edits"]) is not int or not 0 <= item["manual_edits"] <= 1_000_000_000):
            raise ValueError("Invalid candidate identity or review state")
        ids.add(item["id"])
        start, end = _numbers(item["start"], 2), _numbers(item["end"], 2)
        _validate_points(source, roi, start, end)
        gap, support = item["gap_image_px"], item["support"]
        if gap is not None and (type(gap) not in (float, int) or not math.isfinite(gap) or not 2 <= gap <= 128):
            raise ValueError("Invalid gap")
        if support is not None and (type(support) not in (float, int) or not math.isfinite(support) or not 0 <= support <= 1):
            raise ValueError("Invalid edge support")
        if (item["manual_edits"] or item["origin"] == "manual") and (gap is not None or support is not None):
            raise ValueError("Edited geometry cannot retain automatic measurements")
        candidates.append(Candidate(**{**item, "start": start, "end": end}))
    return Review(source, roi, params, tuple(candidates), data["outcome"], data["revision"])


def _keys(value, expected) -> None:
    if not isinstance(value, dict) or set(value) != expected:
        raise ValueError("Unexpected or missing JSON fields")


def _numbers(value, count):
    if not isinstance(value, (list, tuple)) or len(value) != count or any(
            type(v) not in (float, int) or not math.isfinite(v) for v in value):
        raise ValueError("Invalid finite coordinate array")
    return tuple(float(v) for v in value)
