"""Independent coin annotations and published files verify the executed program."""
import csv
from hashlib import sha256
import json
import math
from pathlib import Path

import cv2
import numpy as np

from ..applied_cv_demo.photo_contracts import CONTRACTS


def verify_outputs(root, *, photo_sha256):
    root = Path(root).resolve(strict=True)
    source_path = root / "images" / "coins.png"
    source_digest = sha256(source_path.read_bytes()).hexdigest()
    contract = CONTRACTS["coins"]
    if source_digest != photo_sha256 or source_digest != contract.sha256:
        raise AssertionError("Program input differs from the independently annotated photograph")
    result_dir = root / "results"
    summary_path, csv_path = result_dir / "summary.json", result_dir / "counts.csv"
    if summary_path.stat().st_size > 128_000 or csv_path.stat().st_size > 16_000:
        raise AssertionError("Program output exceeds the bounded photo task")
    document = json.loads(summary_path.read_text(encoding="utf-8"))
    rows = document.get("results") if isinstance(document, dict) else None
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        raise AssertionError("Program must publish one result for the one photograph")
    row = rows[0]
    if Path(str(row.get("file") or "")).name != "coins.png" or type(row.get("count")) is not int:
        raise AssertionError("Program result belongs to another photograph")
    circles = row.get("circles")
    if (not isinstance(circles, list) or len(circles) != len(contract.centers)
            or row["count"] != len(circles)):
        raise AssertionError("Published count does not match twelve coin geometries")
    coordinates = []
    for circle in circles:
        if (not isinstance(circle, dict) or not {"x", "y", "r"} <= circle.keys()
                or any(type(circle[key]) not in {int, float} or not math.isfinite(circle[key])
                       for key in ("x", "y", "r")) or circle["r"] <= 0):
            raise AssertionError("Program circle geometry is invalid")
        coordinates.append(tuple(float(circle[key]) for key in ("x", "y", "r")))
    remaining, matches = list(coordinates), []
    for (x, y), radius in zip(contract.centers, contract.radii, strict=True):
        index = min(range(len(remaining)), key=lambda i: math.hypot(remaining[i][0]-x, remaining[i][1]-y))
        actual = remaining.pop(index)
        distance, radius_error = math.hypot(actual[0]-x, actual[1]-y), abs(actual[2]-radius)
        if distance > 25 or radius_error > 20:
            raise AssertionError("Published circle does not match an independently marked coin")
        matches.append(dict(center_error_px=distance, radius_error_px=radius_error))
    with csv_path.open(encoding="utf-8-sig", newline="") as stream:
        csv_rows = list(csv.DictReader(stream))
    if (len(csv_rows) != 1 or set(csv_rows[0]) != {"file", "count"}
            or Path(csv_rows[0]["file"]).name != "coins.png" or csv_rows[0]["count"] != "12"):
        raise AssertionError("CSV and JSON results disagree")
    annotated_paths = list(result_dir.glob("annotated*coins.png"))
    if len(annotated_paths) != 1:
        raise AssertionError("Program must publish one annotated coin photograph")
    annotated_path = annotated_paths[0]
    if not annotated_path.resolve(strict=True).is_relative_to(root):
        raise AssertionError("Annotated output is outside the owned workspace")
    source, annotated = cv2.imread(str(source_path)), cv2.imread(str(annotated_path))
    if source is None or annotated is None or source.shape != annotated.shape:
        raise AssertionError("Annotated output dimensions differ from the photograph")
    changed = np.any(source != annotated, axis=2)
    fraction = float(changed.mean())
    if not 0 < fraction < 0.15:
        raise AssertionError("Annotated output does not retain the source photograph")
    yy, xx = np.ogrid[:source.shape[0], :source.shape[1]]
    for x, y, radius in coordinates:
        ring = np.abs(np.hypot(xx-x, yy-y)-radius) <= 8
        if np.count_nonzero(changed & ring) < 20:
            raise AssertionError("Annotated photograph does not mark each reported circle")
    return dict(source_sha256=source_digest, manually_visible_coins=len(contract.centers),
                count=row["count"], circles_source_px=[list(circle) for circle in coordinates],
                independent_geometry=matches, changed_fraction=fraction,
                summary_path=str(summary_path), summary_sha256=sha256(summary_path.read_bytes()).hexdigest(),
                csv_path=str(csv_path), csv_sha256=sha256(csv_path.read_bytes()).hexdigest(),
                annotated_path=str(annotated_path),
                annotated_sha256=sha256(annotated_path.read_bytes()).hexdigest())
