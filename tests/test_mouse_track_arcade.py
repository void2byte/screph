from __future__ import annotations

import math
import random
from collections import Counter

from mouse_track_collector.absurd_numbers import AbsurdTotal, LARGE_NUMBERS, Reward
from mouse_track_collector.hamster import HamsterFortune
from mouse_track_collector.tank_report import TankReport


def test_play_balance_handles_cents_debt_and_extreme_powers_without_expansion():
    balance = AbsurdTotal()
    balance.apply(Reward("cash", 500))
    balance.apply(Reward("cash", 5))
    assert balance.numeric_text() == "5.05"
    balance.apply(Reward("multiply", 2))
    assert balance.numeric_text() == "10.10"
    balance.apply(Reward("negative"))
    assert balance.numeric_text() == "−10.10"
    balance.apply(Reward("cash", 500))
    assert balance.numeric_text() == "−5.10"
    balance.apply(Reward("power", 2))
    assert balance.sign == 1
    balance.apply(Reward("number", "googolplex"))
    for _ in range(10000):
        balance.apply(Reward("power", "googol"))
    balance.apply(Reward("negative"))
    assert balance.sign == -1 and math.isfinite(balance.power)
    assert "−" in balance.numeric_text() and len(balance.numeric_text()) < 100
    assert not hasattr(balance, "operations")
    balance.apply(Reward("divide", 1_000_000))
    assert balance.coefficient == -6
    balance.apply(Reward("number", "rayo"))
    assert balance.sign == 1 and balance.number.key == "rayo"


def test_random_prizes_include_every_catalog_entry_and_effects_stay_bounded():
    fortune = HamsterFortune(random.Random(27))
    found = set()
    kinds = set()
    for index in range(3000):
        fortune.reward((100, 100))
        reward = fortune.payouts[-1].reward
        kinds.add((reward.kind, reward.value))
        if reward.kind == "number":
            found.add(reward.value)
        if index % 7 == 0:
            fortune.lose((120, 140))
        fortune.advance(0.02)
    assert found == {number.key for number in LARGE_NUMBERS}
    assert {
        ("cash", 5),
        ("cash", 500),
        ("power", "googol"),
        ("power", 2),
        ("power", 3),
    } <= kinds
    assert len(fortune.stamps) == fortune.WALL_ROWS * fortune.WALL_COLUMNS
    assert len(fortune.coins) <= fortune.MAX_COINS
    assert len(fortune.payouts) <= fortune.MAX_PAYOUTS
    for _ in range(20):
        fortune.advance(0.1)
    assert not fortune.coins and fortune.payouts
    for _ in range(40):
        fortune.advance(0.1)
    assert not fortune.payouts
    assert fortune.stamps
    fortune.reset()
    assert not fortune.balance.sign and not fortune.stamps and not fortune.clicks


def test_tank_reports_keep_rare_objects_and_huge_death_star_claims_rare():
    report = TankReport(random.Random(17))
    seen, huge = Counter(), Counter()
    for _ in range(30000):
        report.hit((100, 100))
        claim = report.popups[-1]
        seen[claim.object_key] += 1
        huge[claim.object_key] += claim.reward.kind == "number"
        if claim.object_key == "death_star" and claim.reward.kind == "count":
            assert claim.reward.value in (1, 2)
    assert seen["servo_skull"] > seen["leman_russ"] > 10 * seen["death_star"] > 0
    assert huge["servo_skull"] / seen["servo_skull"] > 0.6
    assert 0.15 < huge["leman_russ"] / seen["leman_russ"] < 0.35
    assert huge["death_star"] / seen["death_star"] < 0.01
    assert report.hits == 30000 and len(report.totals) == 7
    assert len(report.stamps) == report.MAX_STAMPS
    assert len(report.popups) <= report.MAX_POPUPS
    for _ in range(50):
        report.advance(0.1)
    assert report.popups
    for _ in range(5):
        report.advance(0.1)
    assert not report.popups
    assert all(
        len(total.numeric_text(decimals=0)) < 100 for total in report.totals.values()
    )
    report.reset()
    assert not report.hits and not report.stamps
    assert all(total.sign == 0 for total in report.totals.values())
