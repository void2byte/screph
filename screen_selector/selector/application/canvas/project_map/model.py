"""Value objects for the project map. No images, widgets or live owner objects."""

from __future__ import annotations

from collections import ChainMap, defaultdict
from dataclasses import dataclass, replace
from itertools import chain, islice
from types import MappingProxyType
from typing import Iterable, Mapping, TYPE_CHECKING

from .walk import HUBS, LINEAGE, PLACES, SceneWalk

if TYPE_CHECKING:
    from screen_selector.capture.domain.temporal_identity import SourceFrameRef


NODE_KINDS = frozenset({
    "frame", "element", "feature", "group", "clip", "clip_group", "project",
    "dataset", "dataset_model", "class", "sample", "annotation",
    "cv_binding", "method", "cv_result",
    "track", "observation", "dataset_version", "training_run", "trained_model",
})
LINK_KINDS = frozenset({
    "on_frame", "association", "hierarchy", "owns", "member", "cross_frame", "project_image",
    "next_frame", "in_clip", "next_clip", "derived_from", "in_section", "branch",
    "dataset_model", "model_for", "assigned_dataset", "assigned_class", "class_of",
    "imported_as", "sample_of", "annotation_of", "bound_to", "uses", "result",
    "observed_on", "track_observation", "confirmed_member", "same_track", "track_origin",
    "train", "validation", "test", "version_of", "run_version", "published_model", "active_model",
})


@dataclass(frozen=True, order=True, slots=True)
class Ref:
    kind: str
    id: str
    scope: str = ""  # e.g. two datasets can both have a class "1"

    def __post_init__(self):
        if self.kind not in NODE_KINDS or not self.id:
            raise ValueError("Invalid project map reference")


@dataclass(frozen=True, slots=True)
class ObservationTarget:
    track_id: str
    source: SourceFrameRef
    revision: int
    origin: str
    tracking_state: str
    element_id: str = ""
    element_uuid: str = ""


@dataclass(frozen=True, slots=True)
class Node:
    ref: Ref
    label: str = ""
    state: str = ""
    entry: int | None = None  # verified clip start or section entry in this timeline revision
    observation: ObservationTarget | None = None
    clip_order: int | None = None  # ordinal in the complete timeline, before scene filtering
    size: tuple[int, int] | None = None  # source pixels of a frame, recorded with its markup
    steps: tuple[str, ...] = ()  # methods of one CV processing in the order they run
    members: int = 0  # elements behind a CV processing, a method, a class or a dataset
    frames: int = 0  # frames that use a method, a class or a dataset
    description: str = ""  # what the author wrote about the object
    pieces: tuple[tuple[float, float, float, float], ...] = ()  # images of a composite frame: x, y, w, h in 0..1


@dataclass(frozen=True, order=True, slots=True)
class Link:
    kind: str
    source: Ref
    target: Ref
    evidence: str = ""  # canonical edge id; the number of elements for a frame that uses a shared node
    index: int = -1     # exact timeline occurrence, zero based
    reason: str = ""    # relation behind a cross-frame projection
    revisions: tuple[int, ...] = ()  # import, receipt annotation, frozen annotation

    def other(self, ref: Ref) -> Ref:
        return self.target if self.source == ref else self.source


@dataclass(frozen=True, slots=True)
class View:
    focus: Ref | None = None  # None follows the published Canvas image
    hidden_nodes: frozenset[str] = frozenset()
    hidden_links: frozenset[str] = frozenset()
    hops: int = 4
    limit: int = 80
    depth: str = "connectivity"
    display: str = "auto"
    offset: int = 0  # first filtered link of the focus to expand

    def __post_init__(self):
        if (not self.hidden_nodes <= NODE_KINDS or not self.hidden_links <= LINK_KINDS
                or self.depth not in {"distance", "connectivity"}
                or self.display not in {"auto", "show", "hide"}
                or type(self.hops) is not int or not 0 <= self.hops <= 8
                or type(self.offset) is not int or self.offset < 0
                or type(self.limit) is not int or not 1 <= self.limit <= 256):
            raise ValueError("Invalid project map view")
        if self.focus and self.focus.kind in self.hidden_nodes:
            raise ValueError("Cannot hide the map focus")

    def widened(self, steps: int) -> View:
        """The same filters over a larger part of the project, around the current frame."""
        if steps < 1:
            return self
        return replace(self, focus=None, hops=min(8, self.hops + 2 * steps),
                       limit=min(256, self.limit * 2 ** steps))


@dataclass(frozen=True, slots=True)
class Proposal:
    """A change an agent asked to make and the user has not confirmed yet. Display only."""

    kind: str            # "membership"
    source: Ref
    target: Ref | None   # None: the agent proposes to remove the confirmation
    revision: str


@dataclass(frozen=True, slots=True)
class VisibleNode:
    node: Node
    hops: int
    depth: float


@dataclass(frozen=True, slots=True)
class Deck:
    """A clip or a section whose frames lie on the map in one pile, in the order of time."""

    ref: Ref
    frames: tuple[Ref, ...]
    total: int  # frames on the timeline, a long video shows a part of them


@dataclass(frozen=True, slots=True)
class Scene:
    focus: Ref | None
    nodes: tuple[VisibleNode, ...]
    links: tuple[Link, ...]
    truncated: bool
    issues: tuple[str, ...]
    next_offset: int | None = None
    decks: tuple[Deck, ...] = ()
    clips: tuple[tuple[Ref, Ref], ...] = ()  # with decks: each clip in the order of time and the node it is shown by


def _priority(link: Link) -> tuple:
    # Preserve the route to other images even on very densely annotated frames.
    return (link.kind not in {"cross_frame", "next_frame", "same_track", "confirmed_member"}, link)


# How an object lies on its frame, and how the objects of a frame use a shared node.
_HOME = {"element": "on_frame", "feature": "on_frame", "observation": "observed_on", "cv_binding": "bound_to"}
_USE = {"method": ("uses", "bound_to"), "class": ("assigned_class", "on_frame"),
        "dataset": ("assigned_dataset", "on_frame")}


class ProjectMap:
    """Immutable adjacency index for one snapshot. Traversal preserves edge direction."""

    def __init__(self, nodes: Mapping[Ref, Node], links: Iterable[Link], issues: Iterable[str] = (),
                 *, base: ProjectMap | None = None, timeline=None,
                 users: Mapping[Ref, tuple[tuple[Ref | None, tuple[Ref, ...]], ...]] | None = None):
        # A seek replaces only the small frame window. Keep the immutable project index shared.
        self.nodes = MappingProxyType(ChainMap(base.nodes, dict(nodes)) if base else dict(nodes))
        self.timeline = timeline
        self.issues = tuple(sorted(set(issues).union(base.issues if base else ())))
        # Shared node -> its frames in timeline order, each with the elements that use the node.
        self._users = base._users if base else MappingProxyType(dict(users or {}))
        adjacency, spine = defaultdict(list), defaultdict(list)
        for link in links:
            if (link.kind not in LINK_KINDS or link.source not in self.nodes
                    or link.target not in self.nodes):
                raise ValueError("Invalid project map link")
            adjacency[link.source].append(link)
            adjacency[link.target].append(link)
            if link.source.kind in HUBS and link.target.kind in HUBS:
                spine[link.source].append(link)
                spine[link.target].append(link)
        self._local, self._spine = (
            MappingProxyType({ref: tuple(sorted(set(rows), key=_priority)) for ref, rows in found.items()})
            for found in (adjacency, spine))
        self._base = base

    priority = staticmethod(_priority)

    def _rows(self, ref: Ref) -> Iterable[Link]:
        return chain(self._local.get(ref, ()), self._base._local.get(ref, ()) if self._base else ())

    @staticmethod
    def _visible(rows: Iterable[Link], ref: Ref, view: View) -> Iterable[Link]:
        return (link for link in rows
                if link.kind not in view.hidden_links and link.reason not in view.hidden_links
                and link.other(ref).kind not in view.hidden_nodes)

    def _placements(self, ref: Ref, view: View, near: int | None = None) -> Iterable[Link]:
        """Only iterate placements when their endpoints and the relation are visible."""
        if (self.timeline and ref.kind in ("clip", "frame") and "in_clip" not in view.hidden_links
                and not ({"clip", "frame"} & view.hidden_nodes)):
            yield from self.timeline.links(ref, near=near)

    def links(self, ref: Ref, view: View, *, near: int | None = None) -> Iterable[Link]:
        """Visible links of a node. ``near`` reads a clip and a section from that place outwards."""
        rows = self._rows(ref)
        if near is not None and ref.kind == "clip_group":
            rows = sorted(rows, key=lambda link: self._away(link.other(ref), near))
        return chain(self._visible(rows, ref, view), self._placements(ref, view, near))

    def hub_links(self, ref: Ref, view: View) -> Iterable[Link]:
        """Visible links from a hub to other hubs, without a look at the thousands to its users."""
        rows = chain(self._spine.get(ref, ()), self._base._spine.get(ref, ()) if self._base else ())
        return self._visible(rows, ref, view)

    def _away(self, ref: Ref, near: int) -> int:
        entry = self.nodes[ref].entry
        return -1 if entry is None else abs(entry - near)

    def outgoing(self, ref: Ref, view: View) -> Iterable[Link]:
        """Each link from one end only: from its source, and for a hub from the other node."""
        if ref.kind in HUBS:
            return (link for link in self.hub_links(ref, view) if link.source == ref)
        rows = chain((link for link in self._rows(ref) if link.source == ref or link.other(ref).kind in HUBS),
                     islice(self._placements(ref, view), 4 * view.limit))
        return self._visible(rows, ref, view)

    def home_link(self, ref: Ref, view: View | None = None) -> Link | None:
        """The link that puts an object on its frame, unless ``view`` hides it."""
        kind = _HOME.get(ref.kind)
        if not kind or view and ("frame" in view.hidden_nodes or kind in view.hidden_links):
            return None
        return next((link for link in self._rows(ref)
                     if link.kind == kind and link.other(ref).kind == "frame"), None)

    def home(self, ref: Ref) -> Ref | None:
        """The frame an object lies on. A CV result lies where its processing does."""
        if ref.kind == "cv_result":
            ref = next((link.source for link in self._rows(ref) if link.kind == "result"), ref)
        link = self.home_link(ref)
        return link.other(ref) if link else None

    def centre_links(self, ref: Ref, view: View) -> Iterable[Link]:
        """Links of the scene centre in the order they are paged: places, then contents."""
        kind, route = _USE.get(ref.kind, ("", ""))
        users = self._users.get(ref, ())
        if "frame" in view.hidden_nodes or {kind, route} & view.hidden_links:
            users = ()
        lineage, places, classes, contents = [], [], [], []
        for link in self.links(ref, replace(view, hidden_links=view.hidden_links | {"in_clip"})):
            # One link per frame instead of hundreds of assignments that lead to the same frames.
            if link.source != link.target and not (users and link.kind == kind):
                other = link.other(ref).kind
                (lineage if other in LINEAGE else places if other in PLACES
                 else classes if other == "class" else contents).append(link)
        if ref.kind == "clip_group":
            places.sort(key=lambda link: self._away(link.other(ref), 0))
        # Thousands of objects can use it, a link is made only for those of the page.
        frames = (Link(kind, frame, ref, str(len(elements)), reason=route) for frame, elements in users if frame)
        used = (Link(kind, element, ref, reason=route if kind == "uses" else "")
                for _, elements in users if "element" not in view.hidden_nodes for element in elements)
        # A frame repeated on the timeline shows two of its places before the markup, the rest after it.
        placements = self._placements(ref, view)
        return chain(lineage, places, frames, islice(placements, 2), classes, used, contents, placements)

    def scene(self, view: View, current: Ref | None) -> Scene:
        focus = view.focus or current
        if view.focus is not None and focus not in self.nodes:
            raise ValueError("Map focus is unavailable")
        if focus is None or focus not in self.nodes or focus.kind in view.hidden_nodes:
            return Scene(None, (), (), False, self.issues)
        # Filters precede traversal; a hidden relation cannot leave a shortcut behind.
        walk = SceneWalk(self, view, focus)
        degree = defaultdict(int)
        for link in walk.links:
            degree[link.source] += 1
            degree[link.target] += 1

        def visible(key: Ref, hops: int) -> VisibleNode:
            # Experiment: hubs move towards the viewer by less than half a layer.
            count = degree[key]
            lift = 0.5 * count / (count + 1) if hops and view.depth == "connectivity" else 0
            return VisibleNode(self.nodes[key], hops, hops - lift)

        return Scene(focus, tuple(visible(k, h) for k, h in walk.distance.items()),
                     walk.links, walk.truncated, self.issues, walk.next_offset)
