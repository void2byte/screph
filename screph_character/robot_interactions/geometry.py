"""Immutable desktop geometry. Feet are the centre of the body's bottom edge."""

from dataclasses import dataclass

EPSILON = 1e-7


@dataclass(frozen=True)
class Point:
    x: float
    y: float


@dataclass(frozen=True)
class Rect:
    left: float
    top: float
    right: float
    bottom: float

    @property
    def width(self) -> float:
        return self.right - self.left

    @property
    def height(self) -> float:
        return self.bottom - self.top

    def expanded(self, x: float, y: float | None = None) -> "Rect":
        y = x if y is None else y
        return Rect(self.left - x, self.top - y, self.right + x, self.bottom + y)

    def contains(self, point: Point) -> bool:
        return (self.left - EPSILON <= point.x <= self.right + EPSILON
                and self.top - EPSILON <= point.y <= self.bottom + EPSILON)

    def intersects(self, other: "Rect") -> bool:
        """Positive-area overlap; touching edges and corners are free."""
        return (self.left < other.right - EPSILON
                and self.right > other.left + EPSILON
                and self.top < other.bottom - EPSILON
                and self.bottom > other.top + EPSILON)


@dataclass(frozen=True)
class Obstacle:
    key: str
    rect: Rect
    kind: str = "control"


@dataclass(frozen=True)
class World:
    bounds: Rect
    obstacles: tuple[Obstacle, ...]
    revision: int = 0


@dataclass(frozen=True)
class Body:
    width: float
    height: float

    @property
    def half_width(self) -> float:
        return self.width / 2

    @property
    def crouch_height(self) -> float:
        return self.height * .55


def body_rect(feet: Point, body: Body, crouched: bool = False) -> Rect:
    height = body.crouch_height if crouched else body.height
    return Rect(feet.x - body.half_width, feet.y - height,
                feet.x + body.half_width, feet.y)


def colliding(feet: Point, body: Body, world: World, *,
              crouched: bool = False) -> tuple[Obstacle, ...]:
    footprint = body_rect(feet, body, crouched)
    return tuple(obstacle for obstacle in world.obstacles
                 if footprint.intersects(obstacle.rect))


def inside(feet: Point, body: Body, bounds: Rect, *,
           crouched: bool = False) -> bool:
    footprint = body_rect(feet, body, crouched)
    return (footprint.left >= bounds.left - EPSILON
            and footprint.right <= bounds.right + EPSILON
            and footprint.top >= bounds.top - EPSILON
            and footprint.bottom <= bounds.bottom + EPSILON)


def _axis_interval(start: float, end: float, low: float,
                   high: float) -> tuple[float, float] | None:
    """Parameter interval inside an open slab, with a tiny tangency tolerance."""
    low += EPSILON
    high -= EPSILON
    if low >= high:
        return None
    delta = end - start
    if abs(delta) <= EPSILON:
        return (0., 1.) if low < start < high else None
    a, b = (low - start) / delta, (high - start) / delta
    entry, leave = max(0., min(a, b)), min(1., max(a, b))
    return (entry, leave) if entry < leave else None


def swept_hit(start: Point, end: Point, body: Body, world: World, *,
              crouched: bool = False) -> Obstacle | None:
    """First solid intersected by the continuous linear sweep, not endpoint tests."""
    height = body.crouch_height if crouched else body.height
    first: tuple[float, Obstacle] | None = None
    for obstacle in world.obstacles:
        rect = obstacle.rect
        xi = _axis_interval(start.x, end.x,
                            rect.left - body.half_width, rect.right + body.half_width)
        if xi is None:
            continue
        yi = _axis_interval(start.y, end.y, rect.top, rect.bottom + height)
        if yi is None:
            continue
        entry, leave = max(xi[0], yi[0]), min(xi[1], yi[1])
        if entry < leave and (first is None or entry < first[0]):
            first = entry, obstacle
    return first[1] if first else None
