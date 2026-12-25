"""Dependencies of the explicitly selected graph outputs."""

from __future__ import annotations

from collections.abc import Iterable


def collect_dependency_ids(roots: Iterable[str], edges: Iterable[object]) -> set[str]:
    incoming: dict[str, set[str]] = {}
    for edge in edges:
        if bool(getattr(edge, "enabled", True)):
            incoming.setdefault(str(edge.target_node_id), set()).add(str(edge.source_node_id))
    required: set[str] = set()
    pending = [str(root) for root in roots if root]
    while pending:
        node_id = pending.pop()
        if node_id in required:
            continue
        required.add(node_id)
        pending.extend(incoming.get(node_id, ()))
    return required
