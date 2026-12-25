"""Deterministic presentation of structural branches; never edits graph data."""

from __future__ import annotations


STRUCTURAL_KINDS = frozenset(("hierarchy", "owns_feature"))


def structural_forest(nodes, edges):
    """Choose a spanning forest in input order, retaining crosslinks elsewhere.

    Iterative DFS bounds work by nodes + edges and also handles malformed cycles
    and multiple parents without recursion or discarding rendered edges.
    """
    ids = [node.node_id for node in nodes]
    children = {node_id: [] for node_id in ids}
    incoming = set()
    for edge in edges:
        if (edge.kind in STRUCTURAL_KINDS and edge.source in children
                and edge.target in children and edge.source != edge.target):
            children[edge.source].append(edge.target)
            incoming.add(edge.target)
    forest = {node_id: [] for node_id in ids}
    parents = {}
    roots = []
    seen = set()
    for root in [key for key in ids if key not in incoming] + ids:
        if root in seen:
            continue
        roots.append(root)
        seen.add(root)
        stack = [(root, iter(children[root]))]
        while stack:
            parent, candidates = stack[-1]
            child = next(candidates, None)
            if child is None:
                stack.pop()
            elif child not in seen:
                seen.add(child)
                parents[child] = parent
                forest[parent].append(child)
                stack.append((child, iter(children[child])))
    return roots, forest, parents


def branch_node_ids(nodes, edges, root_id):
    """Selected structural descendants and all their root's ancestors.

    Traverse actual structural links (including DAG parents), not the spanning
    tree used solely for layout. Associations never become containment.
    """
    ids = {node.node_id for node in nodes}
    if root_id not in ids:
        return ids
    children = {key: [] for key in ids}
    parents = {key: [] for key in ids}
    for edge in edges:
        if edge.kind in STRUCTURAL_KINDS and edge.source in ids and edge.target in ids:
            children[edge.source].append(edge.target)
            parents[edge.target].append(edge.source)

    def reachable(adjacency):
        found = {root_id}
        pending = [root_id]
        while pending:
            for other in adjacency[pending.pop()]:
                if other not in found:
                    found.add(other)
                    pending.append(other)
        return found

    return reachable(children) | reachable(parents)


def compact_positions(nodes, edges, row_gap, col_gap):
    roots, children, parents = structural_forest(nodes, edges)
    positions = {}
    next_row = 0
    # Unconnected graphs retain their supplied column depths (project callers
    # may already provide a useful level), but never interleave connected trees.
    depths = {node.node_id: max(0, node.depth) for node in nodes}
    if not parents:
        rows = {}
        for node in nodes:
            depth = depths[node.node_id]
            row = rows.get(depth, 0)
            positions[node.node_id] = {"x": 24 + depth * col_gap, "y": 24 + row * row_gap}
            rows[depth] = row + 1
        return positions, parents
    for root in roots:
        stack = [(root, depths[root], False)]
        while stack:
            node_id, depth, finished = stack.pop()
            if not finished:
                stack.append((node_id, depth, True))
                stack.extend((child, depth + 1, False) for child in reversed(children[node_id]))
                continue
            if children[node_id]:
                # Keep the entry of a broad branch in view at its first row.
                # Centering a root over hundreds of leaves puts that entry
                # tens of thousands of pixels below the initial viewport.
                y = positions[children[node_id][0]]["y"]
            else:
                y = 24 + next_row * row_gap
                next_row += 1
            positions[node_id] = {"x": 24 + depth * col_gap, "y": y}
        if children[root]:
            next_row += 0.5
    return positions, parents
