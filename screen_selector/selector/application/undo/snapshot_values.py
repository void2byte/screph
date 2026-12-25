"""Content equality for detached history values; never compare display reprs."""

from collections.abc import Mapping
from dataclasses import fields, is_dataclass

import numpy as np


def snapshot_values_equal(left: object, right: object) -> bool:
    visited: set[tuple[int, int]] = set()

    def equal(a, b) -> bool:
        if type(a) is not type(b):
            return False
        pair = id(a), id(b)
        if pair in visited:
            return True
        if type(a) is np.ndarray:
            if a.shape != b.shape or a.dtype != b.dtype:
                return False
            try:
                return bool(np.array_equal(a, b, equal_nan=a.dtype.kind in "fc"))
            except (TypeError, ValueError):
                return False
        if isinstance(a, Mapping):
            if a.keys() != b.keys():
                return False
            visited.add(pair)
            return all(equal(a[key], b[key]) for key in a)
        if isinstance(a, (tuple, list)):
            if len(a) != len(b):
                return False
            visited.add(pair)
            return all(equal(x, y) for x, y in zip(a, b))
        if is_dataclass(a) and not isinstance(a, type):
            visited.add(pair)
            declared = fields(a)
            if not all(equal(getattr(a, item.name), getattr(b, item.name))
                       for item in declared if item.compare):
                return False
            # Custom dataclass initializers can own additional canonical state
            # (ScreenElement stores polygon data in private attributes).
            # Respect explicitly excluded fields, but do not drop these values.
            names = {item.name for item in declared}
            attrs_a = getattr(a, "__dict__", {})
            attrs_b = getattr(b, "__dict__", {})
            extra_keys = attrs_a.keys() - names
            return extra_keys == attrs_b.keys() - names and all(
                equal(attrs_a[key], attrs_b[key]) for key in extra_keys
            )
        try:
            return bool(a == b)
        except (TypeError, ValueError, RecursionError):
            # An unprovable no-op must retain a history entry, not drop an edit.
            return False

    return equal(left, right)
