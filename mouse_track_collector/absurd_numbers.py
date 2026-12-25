"""Cheap approximate arithmetic for imaginary arcade rewards."""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class LargeNumber:
    key: str
    symbol: str
    log_value: float = 0
    tier: int = 0


# Tiers are a game scale, not a theorem comparing every named number.
# See README for sources and conventions. Symbols are never evaluated.
LARGE_NUMBERS = (
    LargeNumber("million", "10^6", 6),
    LargeNumber("billion", "10^9", 9),
    LargeNumber("trillion", "10^12", 12),
    LargeNumber("quadrillion", "10^15", 15),
    LargeNumber("quintillion", "10^18", 18),
    LargeNumber("trilliard", "10^21", 21),
    LargeNumber("sextillion", "10^21", 21),
    LargeNumber("million_billions", "10^15", 15),
    LargeNumber("trillion_thousands", "10^15", 15),
    LargeNumber("hundred_thousand_thousands", "10^8", 8),
    LargeNumber("thousand_thousands", "10^6", 6),
    LargeNumber("million_billion_billions", "10^24", 24),
    LargeNumber("lots_of_millions", "10^11", 11),
    LargeNumber("septillion", "10^24", 24),
    LargeNumber("octillion", "10^27", 27),
    LargeNumber("nonillion", "10^30", 30),
    LargeNumber("decillion", "10^33", 33),
    LargeNumber("vigintillion", "10^63", 63),
    LargeNumber("centillion", "10^303", 303),
    LargeNumber("googol", "10^100", 100),
    LargeNumber("googolplex", "10^(10^100)", tier=1),
    LargeNumber("skewes", "e^(e^(e^79))", tier=2),
    LargeNumber("skewes2", "10^(10^(10^1000))", tier=3),
    LargeNumber("graham", "g64", tier=4),
    LargeNumber("tree", "TREE(3)", tier=5),
    LargeNumber("beaver", "BB(11111)", tier=6),
    LargeNumber("rayo", "Rayo(10^100)", tier=7),
)
NUMBER_BY_KEY = {number.key: number for number in LARGE_NUMBERS}


@dataclass(frozen=True)
class Reward:
    kind: str
    value: int | str = 0


class AbsurdTotal:
    """Constant-size display state; giant named values use a symbolic scale.

    Ordinary amounts use log10 units. Beyond those, retain a named magnitude,
    a logarithmic power, a coefficient and a sign. Tiny credits round away in
    the approximate total, but each payout is still shown. No expression tree,
    giant integers, Decimal powers, or growing transaction history.
    """

    def __init__(self) -> None:
        self.sign = 0
        self.number: LargeNumber | None = None
        self.power = 0.0
        self.coefficient = 0.0

    @property
    def tier(self) -> int:
        return self.number.tier if self.number else 0

    def apply(self, reward: Reward) -> None:
        if reward.kind in ("cash", "count", "number", "subtract"):
            number = (
                NUMBER_BY_KEY[str(reward.value)]
                if reward.kind in ("number", "subtract")
                else None
            )
            other_tier = number.tier if number else 0
            other_coefficient = (
                number.log_value
                if number
                else math.log10(
                    int(reward.value) / (100 if reward.kind == "cash" else 1)
                )
            )
            other_sign = -1 if reward.kind == "subtract" else 1
            current = (self.tier, self.power)
            incoming = (other_tier, 0.0)
            if not self.sign or incoming > current:
                self.sign, self.number = other_sign, number
                self.power, self.coefficient = 0.0, other_coefficient
            elif incoming == current:
                # Signed log-sum-exp also handles a credit reducing an old debt.
                high = max(self.coefficient, other_coefficient)
                total = self.sign * 10 ** (
                    self.coefficient - high
                ) + other_sign * 10 ** (other_coefficient - high)
                if abs(total) < 1e-14:
                    self.__init__()
                else:
                    self.sign = 1 if total > 0 else -1
                    self.coefficient = high + math.log10(abs(total))
        elif reward.kind == "negative":
            self.sign = -abs(self.sign)
        elif reward.kind in ("multiply", "divide"):
            self.coefficient += math.log10(int(reward.value)) * (
                1 if reward.kind == "multiply" else -1
            )
        elif reward.kind == "power" and self.sign:
            degree_log = (
                100.0 if reward.value == "googol" else math.log10(int(reward.value))
            )
            if not self.tier:
                self.coefficient *= 10**degree_log
                if abs(self.coefficient) > 1e200:
                    self.number = NUMBER_BY_KEY["googolplex"]
                    self.power = math.log10(abs(self.coefficient)) - 100
                    self.coefficient = 0.0
            else:
                self.power += degree_log
            if reward.value != 3:
                self.sign = abs(self.sign)

    def numeric_text(self, *, decimals: int = 2) -> str:
        if not self.sign:
            return f"{0:.{decimals}f}"
        prefix = "−" if self.sign < 0 else ""
        if self.tier:
            symbol = self.number.symbol
            if self.power:
                symbol = f"({symbol})^(10^{self.power:.2f})"
            if abs(self.coefficient) > 0.005:
                symbol = f"10^{self.coefficient:.2f} × {symbol}"
            return f"≈ {prefix}{symbol}"
        if -3 <= self.coefficient < 15:
            return prefix + f"{10**self.coefficient:,.{decimals}f}".replace(",", " ")
        exponent = math.floor(self.coefficient)
        if abs(exponent) < 1_000_000:
            mantissa = 10 ** (self.coefficient - exponent)
            if round(mantissa, 2) >= 10:
                mantissa, exponent = 1, exponent + 1
            return f"≈ {prefix}{mantissa:.2f} × 10^{exponent}"
        return f"≈ {prefix}10^({self.coefficient:.2e})"
