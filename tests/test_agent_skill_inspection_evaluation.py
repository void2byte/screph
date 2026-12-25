"""Exercise the shipped original example, including cases hidden by aggregates."""
from pathlib import Path
import runpy

import pytest


EXAMPLE = runpy.run_path(str(Path(__file__).resolve().parents[1] /
    "runtime/agent_skills/builtin/industrial-inspection-program/references/evaluation.py.txt"))
report = EXAMPLE["fixed_threshold_report"]
split = EXAMPLE["assert_disjoint"]


def test_all_cases_remain_visible_and_threshold_is_inclusive():
    result = report([("a", True, .5), ("b", False, .7), ("c", True, .1),
                     ("d", False, .1), ("e", True, None), ("f", None, .2)], threshold=.5)
    assert [result[k] for k in ("tp", "fp", "fn", "tn", "unobserved", "unknown_truth")] == [1]*6
    assert result["assigned"] == 6 and result["evaluated"] == 4
    assert result["coverage"] == 4/6
    assert result["false_accept"] == result["false_reject"] == .5


def test_undefined_denominators_are_not_success():
    assert report([], threshold=.5)["coverage"] is None
    result = report([("clean", False, .1)], threshold=.5)
    assert result["false_accept"] is None and result["false_reject"] == 0


@pytest.mark.parametrize("score", [float("nan"), float("inf"), True])
def test_invalid_score_is_rejected(score):
    with pytest.raises(ValueError):
        report([("a", True, score)], threshold=.5)


def test_duplicates_cannot_inflate_denominator():
    with pytest.raises(ValueError):
        report([("a", True, .2)]*2, threshold=.5)


@pytest.mark.parametrize("holdout", [[("part1", "different")], [("part2", "hash1")], [("", "x")], []])
def test_leakage_and_unknown_identity_rejected(holdout):
    with pytest.raises(ValueError):
        split([("part1", "hash1")], holdout)


def test_separate_parts_and_content_accepted():
    split([("part1", "hash1"), ("part1", "hash2")], [("part2", "hash3")])
