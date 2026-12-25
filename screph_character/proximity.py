"""Safe final poses near a semantic action point; no motion or frame ownership."""
from .activity_surfaces import choose_landing
from .robot_interactions.geometry import Point, Rect
from .work_area_geometry import WORK_AREA_CLEARANCE, nearest_safe_feet, visible_envelope


def feet_region(actor, region):
    """Measure proximity at the body's center while motion stores its feet."""
    offset = actor.body.height / 2
    bounds = actor.world.snapshot_near(region).bounds
    return Rect(max(bounds.left+actor.body.half_width, region.left),
                max(bounds.top+actor.body.height, region.top+offset),
                min(bounds.right-actor.body.half_width, region.right),
                min(bounds.bottom, region.bottom+offset))


def choose_proximity_pose(actor, target, near, *, protected=None, prefer_landing=True, workload=None):
    """Find the nearest visible-safe stop, then consider a strictly local support.

    The fallback uses the nearest safe body center in the actual scene. A tiny
    or completely occluded scene may have no safe pose at all. Neither case
    silently relaxes the requested range in the relocation receipt.
    """
    protected = tuple(rect.expanded(WORK_AREA_CLEARANCE) for rect in
                      ((target,) if protected is None else protected))
    preferred = Point((target.left+target.right)/2, (target.top+target.bottom)/2+actor.body.height/2)
    search = feet_region(actor, near)
    if search.width >= 0 and search.height >= 0:
        point = nearest_safe_feet(actor, preferred, search, protected, workload=workload)
        if point is not None:
            if prefer_landing:
                local = Rect(max(search.left, point.x-actor.body.width),
                             max(search.top, point.y-actor.body.height/2),
                             min(search.right, point.x+actor.body.width),
                             min(search.bottom, point.y+actor.body.height/2))
                landing = choose_landing(actor, target, protected=protected, search_region=local)
                if landing is not None:
                    envelope = visible_envelope(actor, landing.feet, settled=True)
                    bounds = actor.world.snapshot_near(local).bounds
                    if (bounds.left <= envelope.left and envelope.right <= bounds.right
                            and bounds.top <= envelope.top and envelope.bottom <= bounds.bottom
                            and not any(envelope.intersects(r) for r in protected)):
                        return landing, landing.feet, True
            return None, point, True
    bounds = actor.world.snapshot_near(near).bounds
    full = Rect(bounds.left+actor.body.half_width, bounds.top+actor.body.height,
                bounds.right-actor.body.half_width, bounds.bottom)
    point = nearest_safe_feet(actor, preferred, full, protected, workload=workload)
    return (None, point, False) if point is not None else None
