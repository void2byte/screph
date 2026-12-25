"""Small Qt-free target simulation; never observes or controls desktop input."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass

from .hamster import HamsterFortune
from .tank_report import TankReport


@dataclass
class Target:
    x: float
    y: float
    size: float
    variant: int
    phase: float

    def contains(self, x: float, y: float) -> bool:
        return abs(x - self.x) <= self.size / 2 and abs(y - self.y) <= self.size / 2

    def rect(self) -> tuple[int, int, int, int]:
        return (
            round(self.x - self.size / 2),
            round(self.y - self.size / 2),
            round(self.size),
            round(self.size),
        )


@dataclass
class Particle:
    x: float
    y: float
    vx: float
    vy: float
    life: float
    variant: int


@dataclass
class TargetArrival:
    start: tuple[float, float]
    end: tuple[float, float]
    size: float
    age: float = 0.0

    FLIGHT_SECONDS = 0.24
    TOTAL_SECONDS = 0.85


class TargetGame:
    MODES = ("classic", "cartoons", "tanks", "hamster")

    def __init__(self, rng: random.Random | None = None) -> None:
        self.rng = rng or random.Random()
        self.mode = "cartoons"
        self._distance_order: list[int] = []
        self.width, self.height = 640, 340
        self.targets: list[Target] = []
        self.particles: list[Particle] = []
        self.hits = 0
        self.hamster = HamsterFortune()
        self.tank_report = TankReport()
        self.arrival: TargetArrival | None = None

    def reset(self, width: int, height: int, mode: str) -> None:
        if mode not in self.MODES:
            raise ValueError("Unknown collector game mode")
        self.width, self.height = max(width, 100), max(height, 100)
        self.mode = mode
        self._distance_order.clear()
        self.targets.clear()
        self.particles.clear()
        self.hamster.clear_effects()
        self.tank_report.popups.clear()
        self.targets.append(self._spawn())
        target = self.targets[0]
        self.arrival = TargetArrival(
            (self.width / 2, self.height / 2), (target.x, target.y), target.size
        )

    def _spawn(self, origin: tuple[float, float] | None = None) -> Target:
        size = (
            self.rng.choice((28, 38, 48))
            if self.mode == "classic"
            else self.rng.choice(
                (56, 64, 72) if self.mode == "hamster" else (40, 48, 56)
            )
        )
        size = min(size, min(self.width, self.height) // 4)
        pad = size / 2 + 2
        if origin is None:
            x = self.rng.uniform(pad, self.width - pad)
            y = self.rng.uniform(pad, self.height - pad)
        else:
            x, y = self._balanced_position(origin, pad)
        angle = self.rng.uniform(0, math.tau)
        return Target(x, y, size, self.rng.randrange(4), angle)

    def _balanced_position(
        self, origin: tuple[float, float], pad: float
    ) -> tuple[float, float]:
        """One short, medium and long request per shuffled three-hit cycle.

        Distances span the currently reachable center rectangle. Constructing
        points on segments inside that rectangle also works for edge clicks
        and narrow canvases, without rejection loops or off-screen clamping.
        """
        left, top, right, bottom = pad, pad, self.width - pad, self.height - pad
        nearest = (min(max(origin[0], left), right), min(max(origin[1], top), bottom))
        corners = [(left, top), (right, top), (right, bottom), (left, bottom)]
        nearest_distance = math.dist(origin, nearest)
        # Keep every new target wholly away from the click, even for short
        # diagonal movements; otherwise a second click could record no movement.
        minimum = max(nearest_distance, (pad - 2) * math.sqrt(2) + 4)
        maximum = max(math.dist(origin, corner) for corner in corners)
        if not self._distance_order:
            self._distance_order = [0, 1, 2]
            self.rng.shuffle(self._distance_order)
        low, high = ((0.15, 0.30), (0.40, 0.60), (0.97, 1.0))[
            self._distance_order.pop()
        ]
        distance = minimum + self.rng.uniform(low, high) * (maximum - minimum)
        # Boundary anchors provide varied directions, with corners guaranteeing
        # that even the longest requested distance is geometrically reachable.
        anchors = list(corners)
        for _ in range(8):
            anchors.extend(
                (
                    (self.rng.uniform(left, right), top),
                    (self.rng.uniform(left, right), bottom),
                    (left, self.rng.uniform(top, bottom)),
                    (right, self.rng.uniform(top, bottom)),
                )
            )
        anchor = self.rng.choice(
            [p for p in anchors if math.dist(origin, p) >= distance]
        )
        vx, vy = anchor[0] - nearest[0], anchor[1] - nearest[1]
        nx, ny = nearest[0] - origin[0], nearest[1] - origin[1]
        squared_length = vx * vx + vy * vy
        dot = nx * vx + ny * vy
        fraction = (
            -dot
            + math.sqrt(
                dot * dot
                + squared_length
                * (distance * distance - nearest_distance * nearest_distance)
            )
        ) / squared_length
        return nearest[0] + fraction * vx, nearest[1] + fraction * vy

    def advance(self, seconds: float) -> None:
        dt = min(max(seconds, 0), 0.1)
        if self.arrival is not None:
            self.arrival.age += dt
            if self.arrival.age >= self.arrival.TOTAL_SECONDS:
                self.arrival = None
        for target in self.targets:
            target.phase += dt * 5
        for particle in self.particles:
            particle.life -= dt
            particle.x += particle.vx * dt
            particle.y += particle.vy * dt
            particle.vy += 150 * dt
        self.particles = [p for p in self.particles if p.life > 0]
        if self.mode == "hamster":
            self.hamster.advance(dt)
        elif self.mode == "tanks":
            self.tank_report.advance(dt)

    def target_at(self, x: float, y: float) -> Target | None:
        return next((t for t in reversed(self.targets) if t.contains(x, y)), None)

    def hit(
        self, target: Target, point: tuple[float, float], *, reward: bool = True
    ) -> None:
        self.hits += 1
        if self.mode == "hamster" and reward:
            self.hamster.reward(point)
        elif self.mode == "tanks" and reward:
            self.tank_report.hit(point)
        self.targets.remove(target)
        for _ in range(14):
            angle = self.rng.uniform(0, math.tau)
            speed = self.rng.uniform(35, 140)
            self.particles.append(
                Particle(
                    target.x,
                    target.y,
                    math.cos(angle) * speed,
                    math.sin(angle) * speed,
                    0.65,
                    self.rng.randrange(4),
                )
            )
        self.particles = self.particles[-200:]
        self.targets.append(self._spawn(point))
        new_target = self.targets[0]
        self.arrival = TargetArrival(
            point, (new_target.x, new_target.y), new_target.size
        )
