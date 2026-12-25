"""Visible rig bounds and nearest safe feet; geometry without animation ownership."""
from PySide6.QtGui import QTransform

from .robot_interactions.geometry import EPSILON, Point, Rect


WORK_AREA_CLEARANCE = 8.*1.2


def visible_envelope(actor, feet=None, *, settled=False):
    """Conservative paint bounds include head, hands, props, scale and transform."""
    bounds = actor.robot.paint_bounds(include_boost=not settled)
    if settled:
        # Travel's temporary lean/squash must not redefine the accepted endpoint.
        rectangle = QTransform.fromScale(actor.robot.scale(), actor.robot.scale()).mapRect(bounds)
        rectangle.translate(actor.motion.position.x,
                            actor.motion.position.y-actor.FOOT_Y*actor.character_scale)
    else:
        rectangle = actor.robot.mapRectToScene(bounds)
    rectangle = rectangle.adjusted(-4, -4, 4, 4)
    if feet is not None:
        rectangle.translate(feet.x-actor.motion.position.x, feet.y-actor.motion.position.y)
    return Rect(rectangle.left(), rectangle.top(), rectangle.right(), rectangle.bottom())


def _closest_free_y(intervals, low, high, desired, workload):
    """Closest point outside a union of open slabs; touching slabs leave a point."""
    merged = []
    for start, end in sorted(intervals):
        if merged and start < merged[-1][1]:
            merged[-1] = merged[-1][0], max(end, merged[-1][1])
        else:
            merged.append((start, end))
    workload["merged_intervals"] += len(merged)
    desired = max(low, min(high, desired))
    for start, end in merged:
        if start < desired < end:
            edges = [edge for edge in (start, end) if low <= edge <= high]
            return min(edges, key=lambda y: (abs(y-desired), y), default=None)
        if desired <= start:
            break
    return desired


def nearest_safe_feet(actor, preferred, search, protected, *, workload=None):
    """Search finite rectangle boundaries, minimizing displacement from preferred feet."""
    workload = {} if workload is None else workload
    for key in ("searches", "rig_transforms", "configuration_rectangles", "x_columns",
                "interval_tests", "interval_sort_items", "merged_intervals", "y_candidates"):
        workload.setdefault(key, 0)
    workload["searches"] += 1
    if search.width < 0 or search.height < 0:
        return None
    world = actor.world.snapshot_near(search.expanded(actor.body.width, actor.body.height))
    width, height = actor.body.half_width, actor.body.height
    cx, cy = preferred.x, preferred.y
    envelope = visible_envelope(actor, Point(0, 0), settled=True)
    workload["rig_transforms"] += 1
    search = Rect(max(search.left, world.bounds.left-envelope.left, world.bounds.left+width),
                  max(search.top, world.bounds.top-envelope.top, world.bounds.top+height),
                  min(search.right, world.bounds.right-envelope.right, world.bounds.right-width),
                  min(search.bottom, world.bounds.bottom-envelope.bottom, world.bounds.bottom))
    if search.width < 0 or search.height < 0:
        return None
    rectangles = [(o.rect, -width, -height, width, 0) for o in world.obstacles]
    rectangles += [(r, envelope.left, envelope.top, envelope.right, envelope.bottom) for r in protected]
    configurations = [(r.left-right, r.top-bottom, r.right-left, r.bottom-top)
                      for r, left, top, right, bottom in rectangles]
    workload["configuration_rectangles"] += len(configurations)
    xs = {search.left, search.right, max(search.left, min(search.right, cx))}
    for left, top, right, bottom in configurations:
        xs.update(x for x in (left, right) if search.left <= x <= search.right)
    best = None
    for x in sorted(xs):
        workload["x_columns"] += 1
        workload["interval_tests"] += len(configurations)
        intervals = [(top, bottom) for left, top, right, bottom in configurations
                     if left+EPSILON < x < right-EPSILON and top < bottom
                     and bottom > search.top and top < search.bottom]
        workload["interval_sort_items"] += len(intervals)
        y = _closest_free_y(intervals, search.top, search.bottom, cy, workload)
        if y is None:
            continue
        workload["y_candidates"] += 1
        score = (max(abs(x-cx)/world.bounds.width, abs(y-cy)/world.bounds.height),
                 (x-cx)**2+(y-cy)**2, x, y)
        if best is None or score < best[0]:
            best = score, Point(x, y)
    return best[1] if best is not None else None
