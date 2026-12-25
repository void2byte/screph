"""Independent, deliberately small G-code oracle for the film's test program.

This is verification orchestration, never delivered as the application's CAM
implementation. It evaluates the demonstrated absolute XYZ / relative IJ subset.
"""
import math
import re
from hashlib import sha256

import numpy as np


def moves(program):
    position = [None, None, None]
    result = []
    motion = None
    for number, line in enumerate(program.splitlines(), 1):
        line = re.sub(r"\([^)]*\)", "", line).split(";", 1)[0].upper()
        words = re.findall(r"([A-Z])\s*([-+]?(?:\d+(?:\.\d*)?|\.\d+))", line)
        values = {key: float(value) for key, value in words if key != "G"}
        codes = [float(value) for key, value in words if key == "G"]
        if any(code in {20, 91, 18, 19} for code in codes):
            raise AssertionError("Oracle requires absolute millimetres in XY plane")
        for code in codes:
            if code in {0, 1, 2, 3}:
                motion = int(code)
        if not any(axis in values for axis in "XYZ"):
            continue
        if motion is None:
            raise AssertionError("Motion mode is missing")
        start = list(position)
        position = [values.get(axis, previous) for axis, previous in zip("XYZ", position)]
        item = {"kind": motion, "start": start, "end": list(position), "line": number}
        if motion in {2, 3}:
            if any(value is None for value in start[:2]):
                raise AssertionError("Arc has unknown start")
            item["center"] = [start[0] + values.get("I", 0.), start[1] + values.get("J", 0.)]
        result.append(item)
    return result


def rotation(angle):
    radians = math.radians(angle)
    return np.array([[math.cos(radians), -math.sin(radians)],
                     [math.sin(radians), math.cos(radians)]])


def verify_program(prepared):
    """Check every exported endpoint and arc centre, including transfer order."""
    manifest = prepared["manifest"]
    actual = moves(prepared["program"])
    safe = manifest["safe_z"]
    expected = [{"kind": 0, "end": [None, None, safe]}]
    poses = []
    stocks = {item["stock_id"]: item["pose"] for item in manifest["stocks"]}
    identifiers = set()
    table_z = manifest.get("table_z_mm", 0.)
    for item in manifest["items"]:
        if item["instance_id"] in identifiers:
            raise AssertionError("Duplicate machining instance ID")
        identifiers.add(item["instance_id"])
        if sha256(item["source"].encode()).hexdigest() != item["source_sha256"]:
            raise AssertionError("An instance does not match its declared source CAM")
        source = moves(item["source"])
        pose = item["pose"]
        if pose != stocks[item["stock_id"]]:
            raise AssertionError("An instance uses geometry from a different stock")
        local = item["placement"]["local"]
        matrix = rotation(pose["angle"]) @ rotation(local[2])
        translation = rotation(pose["angle"]) @ np.asarray(local[:2]) + [pose["x"], pose["y"]]
        def xyz(point):
            xy = matrix @ point[:2] + translation
            return [*xy.tolist(), point[2] + item["height"] + table_z]
        first = xyz(source[0]["end"])
        if poses:
            expected.append({"kind": 0, "end": [*expected[-1]["end"][:2], safe]})
        expected.append({"kind": 0, "end": [*first[:2], safe]})
        for step in source:
            converted = {"kind": step["kind"], "end": xyz(step["end"])}
            if "center" in step:
                converted["center"] = (matrix @ step["center"] + translation).tolist()
            expected.append(converted)
        poses.append(pose)
    expected.append({"kind": 0, "end": [*expected[-1]["end"][:2], safe]})
    if len(expected) != len(actual):
        raise AssertionError(f"Expected {len(expected)} motions, exported {len(actual)}")
    errors = []
    for wanted, got in zip(expected, actual):
        if wanted["kind"] != got["kind"]:
            raise AssertionError(f"Wrong motion at line {got['line']}")
        for key in ("end", "center"):
            if (key in wanted) != (key in got):
                raise AssertionError(f"Wrong arc data at line {got['line']}")
            if key not in wanted:
                continue
            for reference, value in zip(wanted[key], got[key]):
                if reference is None or value is None:
                    if reference is not value:
                        raise AssertionError("Unexpected initial-coordinate assumption")
                else:
                    errors.append(abs(reference - value))
    if max(errors, default=0) > 4e-6:
        raise AssertionError(f"Exported coordinates differ by {max(errors)} mm")
    # A separate initial retract is a requirement, even with unknown initial XY.
    if actual[0]["end"] != [None, None, safe] or actual[0]["kind"] != 0:
        raise AssertionError("First XY motion lacks a preceding separate Z retract")
    return {"motions": len(actual), "instances": len(poses), "stocks": len(stocks),
            "types": sorted({item["type_id"] for item in manifest["items"]}),
            "maximum_coordinate_error_mm": max(errors, default=0),
            "safe_z_mm": safe, "initial_retract": True}


def verify_poses(prepared, truth, tolerance_mm=1., tolerance_deg=1.):
    detected = [item["pose"] for item in prepared["manifest"]["stocks"]]
    expected = truth["poses"]
    if len(detected) != len(expected):
        raise AssertionError("Detected part count differs from independent scene geometry")
    remaining = list(detected)
    matches = []
    for known in expected:
        found = min(remaining, key=lambda p: math.hypot(p["x"] - known["x"], p["y"] - known["y"]))
        remaining.remove(found)
        distance = math.hypot(found["x"] - known["x"], found["y"] - known["y"])
        angle = abs((found["angle"] - known["angle"] + 90) % 180 - 90)
        if distance > tolerance_mm or angle > tolerance_deg:
            raise AssertionError(f"Pose differs from independent truth: {distance} mm / {angle} deg")
        matches.append({"distance_mm": distance, "angle_deg": angle})
    return matches


def verify_fixtures(layout, case, observation, calibration):
    """Compare detected fixture pixels with the separately authored scene."""
    from collections import Counter
    known = layout["cases"][case]
    fixtures = known["fixtures"]
    counts = Counter(item["stock_id"] for item in fixtures)
    expected_ids = {item["id"] for item in known["poses"] if not item.get("debris")}
    if set(counts) != expected_ids or any(count != 3 for count in counts.values()):
        raise AssertionError("The independent scene must have three fixtures per stock")
    guides = {item["id"]: item["machine_y_mm"] for item in layout["guides"]}
    error = max(abs(item["anchor_mm"][1] - guides[item["guide_id"]]) for item in fixtures)
    if error > 1e-9:
        raise AssertionError("An authored fixture bolt is outside its visible guide")
    diagnostics = observation.clamp_diagnostics or []
    if isinstance(diagnostics,dict) and diagnostics.get('source')=='vision_map':
        import cv2
        actual=observation.vision_map.layers['fixture']
        # Count actual connected fixture regions; ignore isolated pixel noise.
        _,_,stats,_=cv2.connectedComponentsWithStats((actual>0).astype(np.uint8))
        accepted=[row for row in stats[1:] if row[cv2.CC_STAT_AREA]>=12]
    else:accepted = [item for item in diagnostics if "rejected" in item and not item["rejected"]]
    if len(accepted) != len(fixtures):
        raise AssertionError(f"Detected {len(accepted)} fixtures; scene contains {len(fixtures)}")
    pixels = np.rint(calibration.transform(
        np.asarray([p for item in fixtures for p in (item["anchor_mm"], item["toe_mm"])]), True)).astype(int)
    mask = observation.obstacle_mask
    for x, y in pixels:
        if not (0 <= x < mask.shape[1] and 0 <= y < mask.shape[0] and mask[y, x] > 0):
            raise AssertionError("A fixture anchor/contact is absent from the actual detected obstacle mask")
    return {"fixtures": len(fixtures), "per_stock": dict(counts),
            "detected_fixtures": len(accepted), "maximum_guide_error_mm": error,
            "anchor_and_toe_pixels_in_detected_mask": len(pixels)}
