"""The whole project as one map scene.

A neighbourhood changes with its centre: opening another frame shows other nodes. This scene
follows neither the open frame nor the camera, only the project and the filters of the view.
"""

from __future__ import annotations

from collections import Counter, deque

from .model import Link, ProjectMap, Ref, Scene, View, VisibleNode
from .walk import LINEAGE, PLACES

NODE_LIMIT = 1500   # nodes that stand on the map by themselves, markup inside its frame is not counted
# What a part of a project consists of. Neighbours in time, relations of markup and what many frames
# share (methods, classes) run between the parts: they are drawn and do not gather nodes.
_CONTENTS = frozenset({
    "on_frame", "observed_on", "in_clip", "in_section", "project_image", "bound_to", "result", "owns",
    "track_observation", "sample_of", "annotation_of", "dataset_model", "model_for", "version_of",
    "train", "validation", "test", "run_version", "published_model", "active_model",
})


def gathers(link: Link) -> bool:
    """The layout of the whole project keeps the ends of this relation together."""
    return link.kind in _CONTENTS


def whole_scene(graph: ProjectMap, view: View, centre: Ref | None = None) -> Scene:
    """Every node the filters of ``view`` leave and all relations between them.

    ``centre`` is where the layout starts. It is chosen from the project, so the same project
    looks the same, and the caller keeps it while it exists.
    """
    nodes = {ref for ref in graph.nodes if ref.kind not in view.hidden_nodes}
    hosted = {ref: home.other(ref) for ref in nodes if (home := graph.home_link(ref, view)) is not None
              and home.kind in {"on_frame", "observed_on"}}
    apart = nodes - hosted.keys()
    truncated = len(apart) > NODE_LIMIT
    if truncated:
        # Places first, so what stays out is markup without its frame, samples and CV.
        rank = {**dict.fromkeys(PLACES, 0), **dict.fromkeys(LINEAGE, 0), "method": 1, "class": 1, "cv_binding": 2}
        apart = set(sorted(apart, key=lambda ref: (rank.get(ref.kind, 3), ref))[:NODE_LIMIT])
        nodes = apart | {ref for ref, frame in hosted.items() if frame in apart}
    links = tuple(dict.fromkeys(link for ref in sorted(nodes) for link in graph.outgoing(ref, view)
                                if link.source in nodes and link.target in nodes))
    if centre not in apart:
        members = Counter(link.source if link.kind == "project_image" else link.target for link in links
                          if link.kind in {"in_section", "in_clip", "project_image"})
        centre = min(apart, key=lambda ref: (-members[ref], ref.kind != "frame", ref), default=None)
    neighbours = {ref: [] for ref in nodes}
    for link in links:
        neighbours[link.source].append(link.target)
        neighbours[link.target].append(link.source)
    steps = {}
    for start in (centre, *sorted(nodes)):   # the parts that nothing connects with the centre follow it
        if start is None or start in steps:
            continue
        first = 0 if start == centre else 1
        steps[start], queue = first, deque([start])
        while queue:
            ref = queue.popleft()
            for other in neighbours[ref]:
                if other not in steps:
                    steps[other] = steps[ref] + 1
                    queue.append(other)
    # Nothing here is nearer than the rest: a depth would shrink frames only for standing far from the centre.
    return Scene(centre, tuple(VisibleNode(graph.nodes[ref], hops, 0.0) for ref, hops in steps.items()),
                 links, truncated, graph.issues)
