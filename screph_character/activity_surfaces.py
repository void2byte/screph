"""Read-only selection and tracking of visible widget top surfaces.

The actor and WidgetWorld keep ownership of motion and obstacles. Framed blocks
provide extra support edges here without turning their interiors into solids.
All rectangles and foot points exposed by this module use scene coordinates.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math
from weakref import ReferenceType, ref

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF
from PySide6.QtGui import QRegion
from PySide6.QtWidgets import (QCheckBox, QFrame, QGraphicsView, QGroupBox,
                               QRadioButton, QScrollBar, QStyle,
                               QStyleOptionGroupBox, QStyleOptionSlider, QWidget)
from shiboken6 import isValid

from .robot_interactions.geometry import (EPSILON, Point, Rect, body_rect,
                                           colliding, inside)


@dataclass(frozen=True)
class SurfaceLanding:
    feet: Point
    support_key: str
    support_fraction: float
    _support: ReferenceType[QWidget] = field(repr=False, compare=False)
    _validation: dict = field(default_factory=dict, repr=False, compare=False)

    @property
    def widget(self) -> QWidget | None:
        widget = self._support()
        return widget if widget is not None and isValid(widget) else None


@dataclass(frozen=True)
class _Surface:
    widget: QWidget
    key: str
    rect: Rect
    edges: tuple[tuple[float, float], ...]
    masks: tuple = field(repr=False, compare=False)


def _finite_rect(rect: Rect) -> bool:
    return (isinstance(rect, Rect) and rect.width > 0 and rect.height > 0
            and all(math.isfinite(v) for v in
                    (rect.left, rect.top, rect.right, rect.bottom)))


def _mapping(actor):
    inventory = actor.world
    root, view = inventory.root, inventory.ignored
    if not isValid(root) or not isValid(view) or not root.isVisible() or not view.isVisible():
        return None
    if isinstance(view, QGraphicsView):
        transform = view.viewportTransform()
        if (not transform.isAffine() or abs(transform.m12()) > EPSILON
                or abs(transform.m21()) > EPSILON
                or transform.m11() <= 0 or transform.m22() <= 0):
            return None
    host, inverse, offset, _ = inventory._coordinates()
    if host.isEmpty():
        return None
    return inventory, root, view, host, inverse, offset


def _local_support(widget: QWidget, *, obstacle: bool) -> QRect | None:
    if isinstance(widget, QScrollBar):
        if widget.minimum() == widget.maximum():
            return None
        option = QStyleOptionSlider()
        widget.initStyleOption(option)
        return widget.style().subControlRect(QStyle.ComplexControl.CC_ScrollBar,
                                            option, QStyle.SubControl.SC_ScrollBarSlider, widget)
    if obstacle:
        rect = widget.rect()
        if isinstance(widget, (QCheckBox, QRadioButton)) and widget.property("robotObstacle") is None:
            rect.setWidth(min(rect.width(), widget.sizeHint().width()))
        return rect
    if isinstance(widget, QGroupBox):
        if widget.isFlat():
            return None
        option = QStyleOptionGroupBox()
        widget.initStyleOption(option)
        return widget.style().subControlRect(QStyle.ComplexControl.CC_GroupBox,
                                            option, QStyle.SubControl.SC_GroupBoxFrame, widget)
    if isinstance(widget, QFrame) and widget.frameShape() in {
            QFrame.Shape.Box, QFrame.Shape.Panel, QFrame.Shape.StyledPanel, QFrame.Shape.WinPanel}:
        return widget.frameRect() if widget.frameWidth() > 0 else None
    return None


def _region_in_root(widget: QWidget, root: QWidget, dependencies=None) -> QRegion:
    region = QRegion(widget.rect())
    mask = widget.mask()
    if dependencies is not None:
        dependencies.append((ref(widget), mask))
    if not mask.isEmpty():
        region &= mask
    return region.translated(widget.mapTo(root, QPoint()))


def _ignored(widget: QWidget, view: QWidget) -> bool:
    return (widget is view or view.isAncestorOf(widget)
            or widget.property("robotSurfaceOverlay") is True)


def _exposed_edge(widget, local, root, view, host, inventory, dependencies, edge_clip=None):
    """Keep only actual top pixels after masks, ancestors and front siblings.

    QWidget children are listed in stacking order; transparent actor descendants
    are explicitly omitted. No clipping boundary can manufacture a new top.
    """
    edge = QRegion(QRect(local.left(), local.top(), local.width(), 1))
    if edge_clip is not None:
        edge &= QRegion(edge_clip)
    edge &= widget.visibleRegion()
    if isinstance(widget, QGroupBox):
        option = QStyleOptionGroupBox()
        widget.initStyleOption(option)
        # The painted title/checkbox interrupts the group frame's top border.
        for control in (QStyle.SubControl.SC_GroupBoxLabel, QStyle.SubControl.SC_GroupBoxCheckBox):
            if option.subControls & control:
                edge -= QRegion(widget.style().subControlRect(
                    QStyle.ComplexControl.CC_GroupBox, option, control, widget))
    edge = edge.translated(widget.mapTo(root, QPoint()))
    edge &= QRegion(host.toAlignedRect())
    # Top-level masks need an explicit clip; Qt's child visibleRegion does not
    # reliably expose the native window mask. Global mapping is valid even when
    # an ancestor lies above root, unlike mapping that ancestor into a child.
    ancestor = root.parentWidget()
    while ancestor is not None:
        mask = ancestor.mask()
        dependencies.append((ref(ancestor), mask))
        if not mask.isEmpty():
            origin = root.mapFromGlobal(ancestor.mapToGlobal(QPoint()))
            edge &= mask.translated(origin)
        ancestor = ancestor.parentWidget()
    current = widget
    while current is not None:
        if not current.isVisible():
            return QRegion()
        edge &= _region_in_root(current, root, dependencies)
        if current is root:
            break
        parent = current.parentWidget()
        if parent is not None:
            for sibling in inventory.children_near(parent, QRectF(edge.boundingRect()), above=current):
                if sibling.isVisible() and not _ignored(sibling, view):
                    edge -= _region_in_root(sibling, root, dependencies)
        current = parent
    # Descendants are clipped by their immediate parent: subtracting the direct
    # child region covers them without recursively visiting a block's contents.
    for child in inventory.children_near(widget, QRectF(edge.boundingRect())):
        if isinstance(child, QWidget) and child.isVisibleTo(root) and not _ignored(child, view):
            edge -= _region_in_root(child, root, dependencies)
    return edge


def _surface_for(widget, mapping, *, obstacle_key=None, foot_span=None):
    inventory, root, view, host, inverse, offset = mapping
    if (widget is root or not inventory._belongs(widget) or _ignored(widget, view)
            or widget.window() is not view.window() or not widget.isVisibleTo(root)
            or widget.isAncestorOf(view)):
        return None
    local = _local_support(widget, obstacle=obstacle_key is not None)
    if local is None or local.isEmpty():
        return None
    original = QRectF(local).translated(QPointF(widget.mapTo(root, QPoint())))
    rect = inventory._scene_rect(original, inverse, offset)
    edge_clip = None
    if foot_span is not None:
        fraction, half_width = foot_span
        root_half_width = half_width / inverse.m11() if inverse is not None else half_width
        center = local.left() + fraction * local.width()
        edge_clip = QRectF(center-root_half_width, local.top(), root_half_width*2, 1).toAlignedRect()
    edges = []
    dependencies = []
    for edge in _exposed_edge(widget, local, root, view, host, inventory, dependencies, edge_clip):
        mapped = inventory._scene_rect(QRectF(edge), inverse, offset)
        if abs(mapped.top - rect.top) <= EPSILON:
            edges.append((mapped.left, mapped.right))
    return (_Surface(widget, obstacle_key or f"support:{id(widget)}", rect, tuple(edges), tuple(dependencies))
            if edges else None)


def _surfaces(actor, mapping, world, region):
    inventory, root, view, host, inverse, offset = mapping
    obstacle_widgets = {id(widget): obstacle.key for obstacle in world.obstacles
                        if (widget := inventory.widget_for(obstacle.key)) is not None}
    for widget in inventory.widgets_near(region):
        surface = _surface_for(widget, mapping, obstacle_key=obstacle_widgets.get(id(widget)))
        if surface is not None:
            yield surface


def _clear(actor, feet, surface, world, protected):
    if not inside(feet, actor.body, world.bounds) or colliding(feet, actor.body, world):
        return False
    footprint = body_rect(feet, actor.body)
    return (abs(feet.y - surface.rect.top) <= EPSILON
            and any(footprint.left >= left - EPSILON and footprint.right <= right + EPSILON
                    for left, right in surface.edges)
            and not any(footprint.intersects(rect) for rect in protected))


def _candidate_x(actor, surface, activity, world, protected, search_region):
    """Finite interval boundaries suffice for every rectangular exclusion."""
    width, height = actor.body.half_width, actor.body.height
    obstacles = [obstacle.rect for obstacle in world.obstacles] + list(protected)
    for left, right in surface.edges:
        low = max(left + width, world.bounds.left + width, search_region.left)
        high = min(right - width, world.bounds.right - width, search_region.right)
        if low > high + EPSILON:
            continue
        values = {low, high, (low + high) / 2,
                  max(low, min(high, (activity.left + activity.right) / 2)),
                  max(low, min(high, actor.motion.position.x))}
        for rect in obstacles:
            if rect.top < surface.rect.top - EPSILON and rect.bottom > surface.rect.top - height + EPSILON:
                values.update(x for x in (rect.left - width, rect.right + width) if low <= x <= high)
        ordered = sorted(values)
        values.update((a + b) / 2 for a, b in zip(ordered, ordered[1:]))
        yield from sorted(values)


def _body_neighbourhood(actor, feet_region):
    """All solids that can intersect any body with feet inside this region."""
    return Rect(feet_region.left - actor.body.half_width - 1,
                feet_region.top - actor.body.height - 1,
                feet_region.right + actor.body.half_width + 1,
                feet_region.bottom + 1)


def choose_landing(actor, activity: Rect, *, protected=(), search_region=None) -> SurfaceLanding | None:
    """Choose the nearest safe top edge; protect active content explicitly.

    Only the local search region supplies candidates. By default it surrounds
    activity by twice the body height or three body widths, whichever is larger.
    None means there is no platform, never an invented floor or hovering point.
    The saved fraction is relative to the original support width, so tracking
    follows widget movement and scene scaling without accumulating drift.
    """
    if not _finite_rect(activity):
        return None
    search_region = (activity.expanded(max(actor.body.width * 3, actor.body.height * 2))
                     if search_region is None else search_region)
    if not _finite_rect(search_region):
        return None
    protected = tuple(protected)
    if any(not _finite_rect(rect) for rect in protected):
        return None
    mapping = _mapping(actor)
    if mapping is None:
        return None
    world = actor.world.snapshot_near(_body_neighbourhood(actor, search_region))
    best = None
    for surface in _surfaces(actor, mapping, world, search_region.expanded(1)):
        if not search_region.top <= surface.rect.top <= search_region.bottom:
            continue
        for x in _candidate_x(actor, surface, activity, world, protected, search_region):
            feet = Point(x, surface.rect.top)
            if not _clear(actor, feet, surface, world, protected):
                continue
            dx = max(activity.left - x, 0., x - activity.right)
            dy = max(activity.top - feet.y, 0., feet.y - activity.bottom)
            travel = math.hypot(x - actor.motion.position.x, feet.y - actor.motion.position.y)
            score = (math.hypot(dx, dy), travel, surface.key, x)
            if best is None or score < best[0]:
                best = (score, SurfaceLanding(feet, surface.key,
                        (x - surface.rect.left) / surface.rect.width, ref(surface.widget)))
    return best[1] if best else None


def resolve_landing(actor, landing: SurfaceLanding, *, protected=()) -> SurfaceLanding | None:
    """Revalidate and follow the same support; never choose a substitute."""
    if not isinstance(landing, SurfaceLanding):
        return None
    widget = landing.widget
    inventory = actor.world
    if (widget is None or not inventory._belongs(widget)
            or widget.window() is not inventory.ignored.window()
            or not inventory.root.isVisible() or not inventory.ignored.isVisible()):
        return None
    protected = tuple(protected)
    if any(not _finite_rect(rect) for rect in protected):
        return None
    if not math.isfinite(landing.support_fraction):
        return None
    validation = landing._validation
    # Qt can change a mask, scrollbar thumb, group title or frame shape without
    # a distinct geometry event. Probe only this known support's local shape.
    shape = (inventory._key(widget), _local_support(widget, obstacle=inventory._is_obstacle(widget)),
             (widget.title(), widget.isCheckable()) if isinstance(widget, QGroupBox) else None)
    region = validation.get("region", body_rect(landing.feet, actor.body).expanded(1))
    stamp = inventory.geometry_stamp(region)
    cache_key = stamp, actor.body, protected, landing.support_fraction, landing.support_key, shape
    if validation.get("key") == cache_key:
        masks = validation["masks"]
        if all((item := dependency()) is not None and isValid(item) and item.mask() == mask
               for dependency, mask in masks):
            return SurfaceLanding(validation["feet"], landing.support_key,
                                  landing.support_fraction, landing._support, validation)
    mapping = _mapping(actor)
    if mapping is None:
        validation.clear()
        return None
    key = inventory._key(widget)
    obstacle_key = key if inventory._is_obstacle(widget) else None
    surface = _surface_for(widget, mapping, obstacle_key=obstacle_key,
                           foot_span=(landing.support_fraction, actor.body.half_width))
    if surface is not None and surface.key == landing.support_key:
        feet = Point(surface.rect.left + landing.support_fraction * surface.rect.width,
                     surface.rect.top)
        world = inventory.snapshot_near(body_rect(feet, actor.body).expanded(1))
        if obstacle_key is not None and not any(obstacle.key == key for obstacle in world.obstacles):
            return None
        if _clear(actor, feet, surface, world, protected):
            region = body_rect(feet, actor.body).expanded(1)
            validation.update(key=(inventory.geometry_stamp(region), actor.body, protected,
                                   landing.support_fraction, landing.support_key, shape),
                              region=region, feet=feet, masks=surface.masks)
            return SurfaceLanding(feet, surface.key, landing.support_fraction, landing._support, validation)
    validation.clear()
    return None


def is_valid_landing(actor, landing: SurfaceLanding, *, protected=()) -> bool:
    """Whether the originally saved foot point is still supported and safe."""
    resolved = resolve_landing(actor, landing, protected=protected)
    return (resolved is not None and abs(resolved.feet.x - landing.feet.x) <= EPSILON
            and abs(resolved.feet.y - landing.feet.y) <= EPSILON)


def landing_under_feet(actor, feet: Point, *, tolerance=1.0, protected=()) -> SurfaceLanding | None:
    """Bind an existing resting pose to its actual support, within tolerance."""
    if (not math.isfinite(tolerance) or tolerance < 0
            or not all(math.isfinite(v) for v in (feet.x, feet.y))):
        return None
    protected = tuple(protected)
    if any(not _finite_rect(rect) for rect in protected):
        return None
    mapping = _mapping(actor)
    if mapping is None:
        return None
    search_region = Rect(feet.x - actor.body.half_width - 1, feet.y - tolerance - 1,
                         feet.x + actor.body.half_width + 1, feet.y + tolerance + 1)
    world = actor.world.snapshot_near(_body_neighbourhood(actor, search_region))
    candidates = []
    for surface in _surfaces(actor, mapping, world, search_region):
        distance = abs(feet.y - surface.rect.top)
        point = Point(feet.x, surface.rect.top)
        if distance <= tolerance and _clear(actor, point, surface, world, protected):
            landing = SurfaceLanding(point, surface.key,
                      (point.x - surface.rect.left) / surface.rect.width, ref(surface.widget))
            candidates.append((distance, surface.key, landing))
    return min(candidates, key=lambda item: item[:2])[2] if candidates else None
