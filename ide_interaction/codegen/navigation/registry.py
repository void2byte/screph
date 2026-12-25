"""Current-process Selector endpoints; a project match must be unambiguous."""
from __future__ import annotations

import weakref

_selectors: list[weakref.ReferenceType] = []


def register_selector(adapter):
    reference = weakref.ref(adapter)
    _selectors.append(reference)
    def unregister():
        if reference in _selectors:
            _selectors.remove(reference)
    return unregister


def selector_for_project(project_id: str):
    found = []
    for reference in tuple(_selectors):
        adapter = reference()
        if adapter is None:
            _selectors.remove(reference)
            continue
        try:
            identity = getattr(adapter, "current_project_id", None)
            if (identity() if callable(identity) else adapter.catalog().project_id) == project_id:
                found.append(adapter)
        except (RuntimeError, ValueError, OSError):
            continue
    return found[0] if len(found) == 1 else None
