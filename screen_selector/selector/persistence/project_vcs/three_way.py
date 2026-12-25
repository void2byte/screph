"""Three-way merge of JSON values by identity.

Only changes that do not overlap are combined. A value changed differently on
both sides, or changed on one side and deleted on the other, becomes a
``Conflict``; the caller decides, nothing is guessed.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

MISSING = object()


@dataclass
class Conflict:
    subject: str  # "element 1173", "edge <id>", "field capture_context"
    path: str  # leaf path inside the subject
    kind: str  # both_changed | changed_deleted
    ours: Any = None
    theirs: Any = None

    def as_dict(self):
        def show(value):
            return "<deleted>" if value is MISSING else value
        return {"subject": self.subject, "path": self.path, "kind": self.kind,
                "ours": show(self.ours), "theirs": show(self.theirs)}


@dataclass
class MergeContext:
    subject: str
    conflicts: list = field(default_factory=list)
    scalar_sets: frozenset = frozenset()  # keys whose lists merge as ordered sets

    def conflict(self, path, ours, theirs):
        kind = "changed_deleted" if MISSING in (ours, theirs) else "both_changed"
        self.conflicts.append(Conflict(self.subject, path, kind, ours, theirs))


def merge_value(base, ours, theirs, path, context: MergeContext):
    if ours == theirs:
        return ours
    if ours == base:
        return theirs
    if theirs == base:
        return ours
    if isinstance(ours, dict) and isinstance(theirs, dict) and (base is MISSING or isinstance(base, dict)):
        base = {} if base is MISSING else base
        result = {}
        for key in list(ours) + [key for key in theirs if key not in ours]:
            value = merge_value(base.get(key, MISSING), ours.get(key, MISSING), theirs.get(key, MISSING),
                                f"{path}.{key}" if path else str(key), context)
            if value is not MISSING:
                result[key] = value
        return result
    leaf = path.rsplit(".", 1)[-1]
    if leaf in context.scalar_sets and all(isinstance(v, list) for v in (ours, theirs)) and (
            base is MISSING or isinstance(base, list)):
        return merge_ordered_set([] if base is MISSING else base, ours, theirs)
    context.conflict(path, ours, theirs)
    return ours


def merge_ordered_set(base, ours, theirs):
    """Ours order; drop what theirs removed; append what theirs added."""
    def key(value):
        return repr(value) if isinstance(value, (dict, list)) else value
    base_keys = {key(v) for v in base}
    ours_keys = {key(v) for v in ours}
    theirs_keys = {key(v) for v in theirs}
    kept = [v for v in ours if not (key(v) in base_keys and key(v) not in theirs_keys)]
    added = [v for v in theirs if key(v) not in base_keys and key(v) not in ours_keys]
    return kept + added


@dataclass
class KeyedResult:
    items: list
    added: list = field(default_factory=list)  # keys taken from theirs as new
    changed: list = field(default_factory=list)  # keys changed by theirs (merged)
    deleted: list = field(default_factory=list)  # keys deleted by theirs


def merge_keyed(base: list, ours: list, theirs: list, *, key: Callable, label: Callable,
                conflicts: list, resolutions: dict, scalar_sets=frozenset()) -> KeyedResult:
    """Merge lists of objects with an identity ``key``; ``label(item)`` names a subject.

    ``resolutions`` maps a subject label to "ours" or "theirs" and replaces the
    three-way merge of that one item by the chosen side.
    """
    b = {key(item): item for item in base}
    o = {key(item): item for item in ours}
    t = {key(item): item for item in theirs}
    result = KeyedResult([])
    for identity, ours_item in o.items():
        base_item, theirs_item = b.get(identity, MISSING), t.get(identity, MISSING)
        value = _merge_item(identity, base_item, ours_item, theirs_item, label, conflicts, resolutions, scalar_sets)
        if theirs_item is MISSING and base_item is not MISSING and value is MISSING:
            result.deleted.append(identity)
        elif theirs_item is not MISSING and theirs_item != base_item and theirs_item != ours_item:
            result.changed.append(identity)
        if value is not MISSING:
            result.items.append(value)
    for identity, theirs_item in t.items():
        if identity in o:
            continue
        base_item = b.get(identity, MISSING)
        if base_item is MISSING:
            result.items.append(theirs_item)
            result.added.append(identity)
            continue
        # Deleted in ours: stays deleted unless theirs changed it.
        value = _merge_item(identity, base_item, MISSING, theirs_item, label, conflicts, resolutions, scalar_sets)
        if value is not MISSING:
            result.items.append(value)
    return result


def _merge_item(identity, base_item, ours_item, theirs_item, label, conflicts, resolutions, scalar_sets):
    subject = label(next(v for v in (ours_item, theirs_item, base_item) if v is not MISSING))
    choice = resolutions.pop(subject, None)
    if choice == "ours":
        return ours_item
    if choice == "theirs":
        return theirs_item
    context = MergeContext(subject, conflicts, frozenset(scalar_sets))
    return merge_value(base_item, ours_item, theirs_item, "", context)
