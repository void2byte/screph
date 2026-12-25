"""The whole project with a node for every frame. The frames of a clip or a section lie in one deck.

A clip is not a node beside its frames: it is the deck they lie in. A clip of one image is that
frame. Neighbours in time and membership in a clip are seen from the decks and need no arrows.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from typing import Iterable

from .model import Deck, Link, Node, ProjectMap, Ref, Scene, View, VisibleNode
from .whole import NODE_LIMIT, whole_scene

CARD_LIMIT = 60   # frames of one deck, taken evenly from a video; those with markup are always there
_REPLACED = frozenset({"clip", "clip_group"})
_PROCESSING = frozenset({"cv_binding", "cv_result"})


def deck_scene(graph: ProjectMap, view: View, centre: Ref | None = None) -> Scene:
    """Like ``whole_scene``. With clips filtered out, or without a timeline, it is that scene."""
    clips = graph.timeline.clips if graph.timeline else ()
    if not clips or {"frame", "clip"} & view.hidden_nodes or "in_clip" in view.hidden_links:
        return whole_scene(graph, view, centre)
    base = whole_scene(graph, replace(view, hidden_nodes=view.hidden_nodes | _REPLACED,
                                      hidden_links=view.hidden_links | {"next_frame"}), centre)
    nodes = {row.node.ref: row.node for row in base.nodes}
    truncated = base.truncated
    piles: dict[Ref, list[dict]] = {}
    sections = _sections(graph, view)
    for row in clips:
        piles.setdefault(sections.get(row["clip_id"], Ref("clip", row["clip_id"])), []).append(row)
    decks, order_of, deck_of, home = [], {row["clip_id"]: n for n, row in enumerate(clips)}, {}, {}
    room = NODE_LIMIT - sum(ref.kind == "frame" for ref in nodes)
    for ref, rows in piles.items():
        total = sum(row["frame_count"] for row in rows)
        frames = {}
        for row, offset in _picked(graph.timeline, rows, total):
            frame = Ref("frame", f"{row['asset_id']}@{row['asset_revision_id']}:{row['source_start_frame'] + offset}")
            if frame in deck_of or frame in frames:
                continue   # the same source frame placed again: one node, where it came first
            if frame not in nodes:
                if room <= 0:
                    truncated = True
                    continue
                room -= 1
            frames[frame] = row
        for frame, row in frames.items():
            alone = row["frame_count"] == 1
            node = nodes.get(frame) or graph.nodes.get(frame) or Node(frame)
            nodes[frame] = replace(node, label=node.label or (row["label"] if alone else ""),
                                   size=node.size or (row.get("size") if alone else None),
                                   pieces=tuple(row.get("pieces", ())) if alone else ())
        if len(frames) > 1:
            first = rows[0]
            node = graph.nodes.get(ref) or Node(ref)
            nodes[ref] = replace(node, clip_order=order_of[first["clip_id"]])
            decks.append(Deck(ref, tuple(frames), total))
        for frame in frames:
            deck_of[frame] = ref if len(frames) > 1 else frame
        for row in rows:
            home[Ref("clip", row["clip_id"])] = ref if len(frames) > 1 else next(iter(frames), None)
        home[ref] = ref if len(frames) > 1 else next(iter(frames), None)
    links = (*_without_processing(nodes, base.links, deck_of, view), *_clip_links(graph, view, nodes, home))
    hops = {row.node.ref: row.hops for row in base.nodes}
    rows = tuple(VisibleNode(node, hops.get(ref, 1), 0.0) for ref, node in nodes.items())
    places = tuple((ref, home[ref]) for ref in (Ref("clip", row["clip_id"]) for row in clips) if home[ref])
    return Scene(base.focus, rows, tuple(dict.fromkeys(links)), truncated, base.issues,
                 decks=tuple(decks), clips=places)


def _sections(graph: ProjectMap, view: View) -> dict[str, Ref]:
    """Clip -> the section it belongs to."""
    found = {}
    if "clip_group" not in view.hidden_nodes and "in_section" not in view.hidden_links:
        for ref in sorted((ref for ref in graph.nodes if ref.kind == "clip_group"),
                          key=lambda ref: (graph.nodes[ref].entry or 0, ref)):
            for link in graph.links(ref, View()):
                if link.kind == "in_section":
                    found.setdefault(link.source.id, ref)
    return found


def _picked(timeline, rows: list[dict], total: int) -> Iterable[tuple[dict, int]]:
    """Frames of a deck in the order of time: all, or an even choice and everything known of them."""
    if total <= CARD_LIMIT:
        chosen = range(total)
    else:
        chosen, start = {round(k * (total - 1) / (CARD_LIMIT - 1)) for k in range(CARD_LIMIT)}, 0
        known = set()
        for row in rows:
            known.update(start + offset for offset in timeline.known(row))
            start += row["frame_count"]
        chosen = sorted(known if len(known) >= CARD_LIMIT else known | chosen)
    start, clips = 0, iter(rows)
    row = next(clips)
    for position in chosen:
        while position >= start + row["frame_count"]:
            start += row["frame_count"]
            row = next(clips)
        yield row, position - start


def _without_processing(nodes: dict, links, deck_of, view) -> list[Link]:
    """CV of a frame in a deck has no room beside its card: it becomes a part of the frame.

    Takes those nodes out of ``nodes`` and leads the deck itself to the methods.
    """
    away, methods = set(), defaultdict(dict)
    for ref in sorted(ref for ref in nodes if ref.kind in _PROCESSING):
        frame = Ref("frame", ref.scope)
        if deck_of.get(frame, frame) == frame:
            continue
        away.add(ref)
        node = nodes.pop(ref)
        if ref.kind == "cv_binding":
            methods[frame].update(dict.fromkeys(node.steps))
    found = [link for link in links if link.source not in away and link.target not in away]
    for frame, steps in methods.items():
        nodes[frame] = replace(nodes[frame], steps=tuple(steps))
        if "uses" not in view.hidden_links:
            found += [Link("uses", deck_of[frame], method) for method in (Ref("method", name) for name in steps)
                      if method in nodes]
    return found


def _clip_links(graph: ProjectMap, view: View, nodes: dict, home: dict) -> Iterable[Link]:
    """Where a clip comes from and what a section branches off, between the nodes that show them."""
    for clip, place in home.items():
        if place is None or clip not in graph.nodes:
            continue
        for link in graph.links(clip, view):
            target = home.get(link.target, link.target)
            if (link.source == clip and link.kind in {"derived_from", "branch"}
                    and target in nodes and target != place):
                yield replace(link, source=place, target=target)
