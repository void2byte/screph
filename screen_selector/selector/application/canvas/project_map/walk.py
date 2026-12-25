"""Choose what one map scene shows: a neighbourhood of its centre, cut at a number of nodes.

A plain walk in width gives that number to whatever is most numerous, and on a real project
these are the boxes and the CV of other frames. The walk here keeps places, contents and the
lineage of data in separate queues, nearest first, and shares the room between them.
"""

from __future__ import annotations

from heapq import heappop, heappush
from itertools import count, islice
from math import inf
from typing import TYPE_CHECKING, Iterable

if TYPE_CHECKING:
    from .model import Link, ProjectMap, Ref, View


PLACES = frozenset({"frame", "clip", "clip_group", "project", "track"})
LINEAGE = frozenset({"dataset", "dataset_model", "dataset_version", "training_run", "trained_model"})
# One of these serves many frames. Two frames are not neighbours because they share it.
SHARED = frozenset({"method", "class", "project"}) | LINEAGE - {"training_run"}
# Nodes with many links of one sort. A link to one of them is looked up from its other end.
HUBS = PLACES - {"frame"} | LINEAGE | {"method", "class"}


class SceneWalk:
    """``distance`` holds the shown nodes, ``links`` the relations between them."""

    def __init__(self, graph: ProjectMap, view: View, focus: Ref):
        self.graph, self.view, self.focus = graph, view, focus
        self.distance: dict[Ref, int] = {focus: 0}
        self.links: tuple[Link, ...] = ()
        self.truncated = False
        self.next_offset: int | None = None
        self._tree: list[Link] = []
        self._queues = {"place": [], "content": [], "lineage": []}
        self._queued: dict[Ref, int] = {}
        self._order = count()
        # Timeline position the sections are read around, and a clip that no frame led to.
        self._near: int | None = None
        self._entry: dict[Ref, int] = {}  # clip -> the position of the frame that led to it
        home = focus if focus.kind == "frame" else graph.home(focus)
        self._standalone = home is not None and home.scope == "material"
        if view.hops:
            self._walk()
            self._measure()

    def _walk(self):
        view, limit = self.view, self.view.limit
        rows = tuple(islice(self.graph.centre_links(self.focus, view), view.offset, view.offset + 4 * limit + 1))
        cut = len(rows) > 4 * limit
        rows = rows[:4 * limit]
        for link in rows:
            self._offer(link.other(self.focus), link, 1)
        if rows and limit > 1:
            self._show(rows[0].other(self.focus), rows[0], 1)  # every page moves on
        if self.focus.kind in SHARED:
            # Where it is used comes first, then the objects that use it.
            self._fill(limit, place=1, lineage=view.hops)
            self._fill(limit, content=1)
        else:
            # The own markup and CV of the centre leave an eighth of the room to its surroundings.
            self._fill(limit // 2 if self._queues["content"] else limit, place=1)
            self._fill(limit - limit // 8, content=1)
            self._fill(limit, place=view.hops, content=2, lineage=view.hops)
        self._fill(limit, place=view.hops, content=view.hops, lineage=view.hops)
        left = next((i for i, link in enumerate(rows) if link.other(self.focus) not in self.distance),
                    len(rows) if cut else None)
        self.next_offset = view.offset + left if left else None
        self.truncated |= left is not None or any(
            row[-2] not in self.distance for queue in self._queues.values() for row in queue)
        self._connect(rows)

    def _offer(self, ref: Ref, link: Link, distance: int):
        if distance >= min(self.distance.get(ref, inf), self._queued.get(ref, inf)):
            return
        if ref in self.distance:  # shown earlier by a longer way
            self.distance[ref] = distance
            self._expand(ref)
            return
        self._queued[ref] = distance
        side = "place" if ref.kind in PLACES else "lineage" if ref.kind in LINEAGE else "content"
        # One method or class names many boxes. A class goes before the boxes that stand as near, a method
        # right after the first CV that runs it: a frame can have more boxes than there is room for.
        rank = distance - (ref.kind == "method"), ref.kind not in {"method", "class"}
        heappush(self._queues[side], (*rank, next(self._order), distance, ref, link))

    def _fill(self, cap: int, **reach: int):
        """Show the nearest node of each side in turn, no farther than its reach."""
        moved = True
        while moved:
            moved = False
            for side, furthest in reach.items():
                queue = self._queues[side]
                while queue and queue[0][-2] in self.distance:
                    heappop(queue)
                if len(self.distance) >= cap or not queue or queue[0][0] > furthest:
                    continue
                *_, distance, ref, link = heappop(queue)
                self._show(ref, link, distance)
                moved = True

    def _show(self, ref: Ref, link: Link, distance: int):
        hops, limit = self.view.hops, self.view.limit
        # A box without its image says nothing. It brings the image along or stays out. A view of
        # one step cannot reach the image, and the first node of a page is shown in any case.
        home = self.graph.home_link(ref, self.view)
        frame = home and home.other(ref)
        reach = min(distance + 1, self._queued.get(frame, inf))   # a nearer way to it may be known
        if frame in self.distance:
            home = None
        if home and (reach > hops or len(self.distance) + 2 > limit):
            if hops > 1 and len(self.distance) > 1:
                self._queued.pop(ref, None)
                self.truncated |= reach <= hops
                return
            home = None
        self.distance[ref] = distance
        self._tree.append(link)
        if link.kind == "in_clip":
            if self._near is None:
                self._near = link.index
            if ref.kind == "clip":
                self._entry[ref] = link.index
        if home:
            self._show(frame, home, reach)
        self._expand(ref)

    def _expand(self, ref: Ref):
        distance = self.distance[ref] + 1
        if distance > self.view.hops:
            return
        for position, link in enumerate(self._ways(ref)):
            if position == 4 * self.view.limit:
                self.truncated = True
                break
            self._offer(link.other(ref), link, distance)

    def _ways(self, ref: Ref) -> Iterable[Link]:
        """The links of a shown node that the walk follows."""
        if ref.kind in SHARED and not (ref.kind == "project" and self._standalone):
            # Read apart from its users, there can be thousands of them.
            return (link for link in self.graph.hub_links(ref, self.view) if link.other(ref).kind in LINEAGE)
        links = self.graph.links(ref, self.view, near=self._entry.get(ref, self._near))
        if ref.kind == "project":
            return (link for link in links if link.other(ref).scope == "material")
        if self.focus.kind not in SHARED:
            return links
        # Around a shared centre stand the frames that use it, not their neighbours. How they
        # use a method is said by the link to it, so their CV would repeat the same name.
        if ref.kind in {"clip", "clip_group"}:
            return ()
        return (link for link in links if not ref.kind == link.other(ref).kind == "frame"
                and not (self.focus.kind == "method" and link.other(ref).kind == "cv_binding"))

    def _connect(self, rows):
        """Every relation between shown nodes, the ones that led to them first."""
        found = {link for link in rows if link.other(self.focus) in self.distance}
        for ref in self.distance:
            for link in self.graph.outgoing(ref, self.view):
                if link.source in self.distance and link.target in self.distance:
                    found.add(link)
        room = 4 * self.view.limit - len(self._tree)
        # Without the link to its frame markup would leave the picture.
        rest = sorted(found.difference(self._tree),
                      key=lambda link: (link.kind not in {"on_frame", "observed_on"}, self.graph.priority(link)))
        self.truncated |= len(rest) > room
        self.links = (*self._tree, *rest[:room])

    def _measure(self):
        """The room was shared, so a node may stand nearer than the way that found it."""
        neighbours: dict[Ref, list[Ref]] = {ref: [] for ref in self.distance}
        for link in self.links:
            neighbours[link.source].append(link.target)
            neighbours[link.target].append(link.source)
        steps = {self.focus: 0}
        layer = [self.focus]
        while layer:
            following = []
            for ref in layer:
                for other in neighbours[ref]:
                    if other not in steps:
                        steps[other] = steps[ref] + 1
                        following.append(other)
            layer = following
        self.distance = steps
