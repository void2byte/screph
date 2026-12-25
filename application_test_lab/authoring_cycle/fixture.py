"""Deterministic scene and independent detection oracle; no runtime UI imports."""

from dataclasses import dataclass
import math
from pathlib import Path

import cv2
import numpy as np


DESCRIPTION = "Найди выделенный объект на изображении с помощью настроенной операции обработки."
SEARCH_DESCRIPTION = "Область поиска."


@dataclass(frozen=True)
class DetectionCase:
    name: str
    image: np.ndarray
    expected_roi: tuple[int, int, int, int] | None


def make_cases() -> tuple[DetectionCase, ...]:
    background = np.full((512, 768, 3), 236, dtype=np.uint8)
    cv2.rectangle(background, (45, 335), (145, 407), (28, 28, 28), -1)
    cv2.circle(background, (74, 366), 12, (236, 236, 236), -1)
    cv2.circle(background, (626, 106), 42, (40, 40, 40), 7)
    cv2.rectangle(background, (321, 60), (417, 127), (45, 45, 45), 5)
    tile = np.full((96, 128, 3), 236, dtype=np.uint8)
    cv2.rectangle(tile, (12, 12), (115, 83), (25, 25, 25), -1)
    cv2.circle(tile, (40, 48), 13, (236, 236, 236), -1)
    cv2.line(tile, (75, 66), (98, 28), (236, 236, 236), 7)
    cases = []
    for name, location in (("original", (160, 155)), ("shifted", (470, 300)), ("absent", None)):
        image = background.copy()
        if location:
            x, y = location
            image[y:y+96, x:x+128] = tile
        cases.append(DetectionCase(name, image, (*location, 128, 96) if location else None))
    return tuple(cases)


def write_cases(directory: Path, cases: tuple[DetectionCase, ...]):
    directory.mkdir(parents=True, exist_ok=True)
    for case in cases:
        if not cv2.imwrite(str(directory / f"{case.name}.png"), case.image):
            raise RuntimeError(f"Could not write synthetic image: {case.name}")


def verify_detections(report, cases, *, roi_adjustment=(0, 0, 0, 0)):
    """Only the host knows expected locations; the delivered program does not."""
    results = report.get("results", [])
    if [item.get("case") for item in results] != [case.name for case in cases]:
        raise AssertionError("Final program did not process exactly the requested images")
    evidence = []
    for case, result in zip(cases, results):
        matches = result.get("matches")
        if not isinstance(matches, list):
            raise AssertionError("Each image must explicitly report a list of matches")
        if case.expected_roi is None:
            if matches:
                raise AssertionError("Final program falsely detected the absent object")
            evidence.append({"case": case.name, "detections": 0, "status": "passed"})
            continue
        if len(matches) != 1:
            raise AssertionError(f"{case.name}: expected one object, got {len(matches)}")
        expected = [value+delta for value, delta in zip(case.expected_roi, roi_adjustment)]
        actual = matches[0]["bbox"]
        if (not isinstance(actual, list) or len(actual) != 4
                or any(type(value) not in (int, float) or not math.isfinite(value) for value in actual)
                or max(abs(a-b) for a,b in zip(actual, expected)) > 2):
            raise AssertionError(f"{case.name}: detected {actual}, expected {expected}")
        score = matches[0]["score"]
        if type(score) not in (int, float) or not math.isfinite(score) or not 0 <= score <= 1:
            raise AssertionError("Detection confidence must be a finite number from 0 to 1")
        evidence.append({"case": case.name, "bbox": actual, "expected_bbox": expected,
                         "score": matches[0]["score"], "status": "passed"})
    return evidence
