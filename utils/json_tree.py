"""Copy JSON-shaped trees without the generic ``deepcopy`` machinery."""

from __future__ import annotations

import copy

_ATOMIC_TYPES = (str, int, float, bool, type(None))


def clone_json_tree(value):
    """Return an independent copy of a JSON-shaped value.

    Plain ``dict`` and ``list`` containers are rebuilt directly, which is
    several times cheaper than ``copy.deepcopy`` and allocates no memo. Any
    other value, including container subclasses, keeps the ordinary deep copy.
    Aliasing between branches of one tree is not preserved; JSON has none.
    """
    kind = type(value)
    if kind is dict:
        return {key: clone_json_tree(item) for key, item in value.items()}
    if kind is list:
        return [clone_json_tree(item) for item in value]
    if kind in _ATOMIC_TYPES:
        return value
    return copy.deepcopy(value)
