"""Pure classification metrics shared by validation and final evaluation."""

from __future__ import annotations


def macro_f1(confusion: list[list[int]]) -> float:
    values: list[float] = []
    for index in range(len(confusion)):
        true_positive = confusion[index][index]
        false_positive = sum(row[index] for row in confusion) - true_positive
        false_negative = sum(confusion[index]) - true_positive
        denominator = 2 * true_positive + false_positive + false_negative
        values.append(0.0 if denominator == 0 else 2 * true_positive / denominator)
    return sum(values) / len(values) if values else 0.0


__all__ = ["macro_f1"]
