"""Bounded play-money state and decorative hamster effects."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass

from .absurd_numbers import AbsurdTotal, LARGE_NUMBERS, Reward


@dataclass
class MoneyStamp:
    slot: int
    reward: Reward
    angle: float


@dataclass
class Coin:
    x: float
    y: float
    vx: float
    vy: float
    spin: float
    age: float = 0.0


@dataclass
class Payout:
    x: float
    y: float
    reward: Reward
    loss: bool = False
    age: float = 0.0


class HamsterFortune:
    WALL_COLUMNS, WALL_ROWS = 6, 12
    MAX_COINS, MAX_PAYOUTS = 120, 32
    POPUP_SECONDS = 5.4

    def __init__(self, rng: random.Random | None = None) -> None:
        # Decorative randomness cannot alter target distances or sampling.
        self.rng = rng or random.Random()
        self.balance = AbsurdTotal()
        self.clicks = 0
        self.events = 0
        self.stamps: dict[int, MoneyStamp] = {}
        self.coins: list[Coin] = []
        self.payouts: list[Payout] = []
        self._slots = list(range(self.WALL_COLUMNS * self.WALL_ROWS))
        self.rng.shuffle(self._slots)

    def reset(self) -> None:
        self.balance = AbsurdTotal()
        self.clicks = self.events = 0
        self.stamps.clear()
        self.clear_effects()

    def clear_effects(self) -> None:
        self.coins.clear()
        self.payouts.clear()

    def reward(self, point: tuple[float, float]) -> None:
        kind = self.rng.choices(
            ("cash", "number", "multiply", "power"), (30, 45, 15, 10), k=1
        )[0]
        if kind in ("multiply", "power") and (
            not self.balance.sign
            or (not self.balance.tier and self.balance.coefficient < 0)
        ):
            kind = "number"
        if kind == "cash":
            value = self.rng.choice((5, 500))
        elif kind == "number":
            value = self.rng.choice(LARGE_NUMBERS).key
        elif kind == "multiply":
            value = self.rng.choice((2, 10, 777))
        else:
            value = self.rng.choice((2, 3, "googol"))
        self.clicks += 1
        self._apply(Reward(kind, value), point)

    def lose(self, point: tuple[float, float]) -> None:
        if not self.balance.sign:
            return
        kind = self.rng.choice(("negative", "divide", "subtract"))
        value = (
            self.rng.choice(LARGE_NUMBERS).key
            if kind == "subtract"
            else self.rng.choice((2, 100, 1_000_000))
        )
        self._apply(Reward(kind, value), point, loss=True)

    def _apply(
        self, reward: Reward, point: tuple[float, float], *, loss: bool = False
    ) -> None:
        self.balance.apply(reward)
        self.events += 1
        slot = self._slots[(self.events - 1) % len(self._slots)]
        self.stamps[slot] = MoneyStamp(slot, reward, self.rng.uniform(-14, 14))
        self.payouts.append(Payout(*point, reward, loss))
        self.payouts = self.payouts[-self.MAX_PAYOUTS :]
        for _ in range(24 if reward.kind in ("power", "number") else 12):
            angle = self.rng.uniform(-math.pi, 0) + (math.pi if loss else 0)
            speed = self.rng.uniform(65, 235)
            self.coins.append(
                Coin(
                    *point,
                    math.cos(angle) * speed,
                    math.sin(angle) * speed,
                    self.rng.uniform(0, math.tau),
                )
            )
        self.coins = self.coins[-self.MAX_COINS :]

    def advance(self, seconds: float) -> None:
        dt = min(max(seconds, 0), 0.1)
        for coin in self.coins:
            coin.age += dt
            coin.x += coin.vx * dt
            coin.y += coin.vy * dt
            coin.vy += 190 * dt
            coin.spin += dt * 9
        for payout in self.payouts:
            payout.age += dt
        self.coins = [coin for coin in self.coins if coin.age < 1.5]
        self.payouts = [
            payout for payout in self.payouts if payout.age < self.POPUP_SECONDS
        ]
