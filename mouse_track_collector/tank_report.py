"""Fictional, deliberately inflated arcade reports; no relation to real losses."""

from __future__ import annotations

import random
from dataclasses import dataclass

from .absurd_numbers import AbsurdTotal, LARGE_NUMBERS, Reward


@dataclass(frozen=True)
class ReportObject:
    key: str
    weight: int
    huge_chance: float
    ordinary_counts: tuple[int, ...]


REPORT_OBJECTS = (
    ReportObject("servo_skull", 30, 0.75, (5, 10, 50, 100, 500)),
    ReportObject("squig", 17, 0.55, (5, 10, 25, 50)),
    ReportObject("pylon", 10, 0.35, (2, 5, 10, 20)),
    ReportObject("siege_golem", 13, 0.40, (2, 5, 10, 25)),
    ReportObject("leman_russ", 24, 0.25, (1, 5, 10, 25)),
    ReportObject("hyperion", 5, 0.04, (1, 2, 3)),
    ReportObject("death_star", 1, 0.0005, (1, 1, 1, 2)),
)


@dataclass
class ReportClaim:
    object_key: str
    reward: Reward
    x: float
    y: float
    slot: int
    age: float = 0.0


class TankReport:
    MAX_STAMPS = 72
    MAX_POPUPS = 32
    POPUP_SECONDS = 5.4

    def __init__(self, rng: random.Random | None = None) -> None:
        self.rng = rng or random.Random()
        self.hits = 0
        self.totals = {item.key: AbsurdTotal() for item in REPORT_OBJECTS}
        self.stamps: dict[int, ReportClaim] = {}
        self.popups: list[ReportClaim] = []
        self._slots = list(range(self.MAX_STAMPS))
        self.rng.shuffle(self._slots)

    def reset(self) -> None:
        self.hits = 0
        self.totals = {item.key: AbsurdTotal() for item in REPORT_OBJECTS}
        self.stamps.clear()
        self.popups.clear()

    def hit(self, point: tuple[float, float]) -> None:
        item = self.rng.choices(
            REPORT_OBJECTS, [item.weight for item in REPORT_OBJECTS], k=1
        )[0]
        reward = (
            Reward("number", self.rng.choice(LARGE_NUMBERS).key)
            if self.rng.random() < item.huge_chance
            else Reward("count", self.rng.choice(item.ordinary_counts))
        )
        self.totals[item.key].apply(reward)
        self.hits += 1
        slot = self._slots[(self.hits - 1) % self.MAX_STAMPS]
        claim = ReportClaim(item.key, reward, *point, slot)
        self.stamps[slot] = claim
        self.popups.append(claim)
        self.popups = self.popups[-self.MAX_POPUPS :]

    def advance(self, seconds: float) -> None:
        dt = min(max(seconds, 0), 0.1)
        for claim in self.popups:
            claim.age += dt
        self.popups = [claim for claim in self.popups if claim.age < self.POPUP_SECONDS]
