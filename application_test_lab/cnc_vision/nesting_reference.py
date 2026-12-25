"""Independent sampled-polygon oracle for the demonstrated closed CAM shapes.

Uses source G-code, world millimetres and segment geometry. Does not call the
application's parser, placement, packing, footprint or collision functions.
"""
import math
from collections import Counter

import cv2
import numpy as np

from .batch_reference import moves, rotation


def contour(program, chord_mm=.2):
    result = []
    for move in moves(program):
        if move["kind"] == 0 or any(v is None for v in move["start"]):
            continue
        start, end = np.array(move["start"][:2]), np.array(move["end"][:2])
        if np.linalg.norm(end - start) < 1e-10:
            continue
        if not result:
            result.append(start)
        if np.linalg.norm(result[-1] - start) > 1e-6:
            raise AssertionError("Oracle requires one continuous closed cutting contour")
        if move["kind"] == 1:
            count = max(1, int(math.ceil(np.linalg.norm(end - start) / chord_mm)))
            result.extend(start + (end - start) * f for f in np.linspace(0, 1, count + 1)[1:])
        else:
            center = np.array(move["center"])
            radius = np.linalg.norm(start - center)
            a = math.atan2(*(start - center)[::-1])
            b = math.atan2(*(end - center)[::-1])
            span = (b - a) % (2 * math.pi) if move["kind"] == 3 else -((a - b) % (2 * math.pi))
            count = max(2, int(math.ceil(abs(span) * radius / chord_mm)))
            result.extend(center + radius * np.array([math.cos(t), math.sin(t)])
                          for t in np.linspace(a, a + span, count + 1)[1:])
    if len(result) < 4 or np.linalg.norm(result[0] - result[-1]) > 1e-5:
        raise AssertionError("Demonstrated product must have a closed cutting contour")
    return np.array(result)


def cross2(a, b):
    return a[..., 0] * b[..., 1] - a[..., 1] * b[..., 0]


def distance_to_segments(points, outline):
    start, vector = outline[:-1], np.diff(outline, axis=0)
    delta = points[:, None, :] - start[None, :, :]
    length2 = (vector * vector).sum(axis=1)
    fraction = np.clip((delta * vector).sum(axis=2) / np.maximum(length2, 1e-20), 0, 1)
    return float(np.linalg.norm(delta - fraction[..., None] * vector, axis=2).min())


def separation(a, b):
    """Zero for intersection/containment, otherwise nearest segment distance."""
    starts_a, starts_b = a[:-1, None, :], b[None, :-1, :]
    da, db = np.diff(a, axis=0)[:, None, :], np.diff(b, axis=0)[None, :, :]
    denominator = cross2(da, db)
    safe = np.where(abs(denominator) < 1e-15, np.nan, denominator)
    delta = starts_b - starts_a
    t, u = cross2(delta, db) / safe, cross2(delta, da) / safe
    if np.any((t >= 0) & (t <= 1) & (u >= 0) & (u <= 1)):
        return 0.
    for polygon, point in ((a, b[0]), (b, a[0])):
        if cv2.pointPolygonTest(polygon.astype(np.float32), tuple(point), False) >= 0:
            return 0.
    return min(distance_to_segments(a, b), distance_to_segments(b, a))


def verify_nesting(prepared):
    manifest = prepared["manifest"]
    packing = manifest["packing"]
    items = manifest["items"]
    actual_counts = Counter(item["type_id"] for item in items)
    missing = Counter(item["type_id"] for item in packing["unplaced"])
    for kind, requested in packing["requested"].items():
        if actual_counts[kind] != packing["placed"][kind] or actual_counts[kind] + missing[kind] != requested:
            raise AssertionError("Requested instances were silently lost or misreported")
    required = 2 * manifest["radius"] + packing["settings"]["gap_mm"]
    polygons, minimum_edge, area = [], math.inf, 0.
    for item in items:
        source = contour(item["source"])
        x, y, angle = item["placement"]["local"]
        local = source @ rotation(angle).T + [x, y]
        pose = item["pose"]
        polygon = local @ rotation(pose["angle"]).T + [pose["x"], pose["y"]]
        stock = np.array(pose["corners"], np.float32)
        edge = min(cv2.pointPolygonTest(stock, tuple(point), True) for point in polygon)
        if edge < manifest["radius"] + manifest["margin"] - .02:
            raise AssertionError("A product crosses its stock's tool and margin boundary")
        minimum_edge = min(minimum_edge, edge)
        area += abs(float(cross2(source[:-1], source[1:]).sum())) / 2
        polygons.append((item["instance_id"], polygon))
    nearest = math.inf
    for index, (name, polygon) in enumerate(polygons):
        for other_name, other in polygons[index + 1:]:
            gap = separation(polygon, other)
            if gap < required - .03:
                raise AssertionError(f"Filled products {name} and {other_name} overlap or lack clearance: {gap} mm")
            nearest = min(nearest, gap)
    return {"instances": len(items), "counts": dict(actual_counts), "unplaced": dict(missing),
            "minimum_stock_edge_mm": minimum_edge,
            "minimum_product_separation_mm": nearest if math.isfinite(nearest) else None,
            "required_product_separation_mm": required,
            "source_polygon_area_mm2": area, "sample_chord_mm": .2,
            "items_per_stock": dict(Counter(item["stock_id"] for item in items))}
