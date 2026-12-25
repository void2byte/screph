"""Build the Canvas map from owner metadata. No file reads, decoding or execution."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
from hashlib import sha256
from math import inf
from pathlib import PurePath
from typing import Callable, Iterable, Mapping

from screen_selector.capture.domain.temporal_identity import TimelineMappingService
from screen_selector.selector.application.authoring.frame_scope import parse_source_frame_ref
from screen_selector.selector.domain.dataset_annotations import dataset_annotation
from screen_selector.selector.domain.dataset_relations import dataset_binding, logical_binding, validate_dataset_binding
from screen_selector.selector.domain.models import Edge, ScreenElement

from .lineage import add_tracks, add_training
from .model import Link, Node, ProjectMap, Ref
from .timeline import TimelineLinks, frame_key, placement_page


_PROJECT = Ref("project", "images")


@dataclass(frozen=True, slots=True)
class ImportedSample:
    dataset_id: str
    sample_id: str
    annotation_id: str
    revision: int


@dataclass(frozen=True, slots=True)
class Assignment:
    ui_mode: str
    methods: tuple[str, ...]  # registered names in the order they run
    saved_run: str = ""


def image_key(frame_ref: str, material: str, digest: str) -> Ref | None:
    if frame_ref:
        ref = parse_source_frame_ref(frame_ref)
        return frame_key(ref) if ref else None
    if not isinstance(material, str) or not material or not isinstance(digest, str) or not digest:
        return None
    # Standalone material is scoped by reference AND revision. Never expose a path.
    key = material + "\0" + digest.removeprefix("sha256:")
    return Ref("frame", sha256(key.encode()).hexdigest(), "material")


def authored_image(item) -> Ref | None:
    props = item.properties
    return image_key(props.get("geometry_source_frame_ref"), props.get("geometry_source_ref"),
                     props.get("geometry_source_sha256") or props.get("geometry_source_revision"))


def authored_size(item) -> tuple[int, int] | None:
    """Pixels of the image the markup was made on. Boxes are placed on its card in these units."""
    size = item.properties.get("geometry_source_size_px")
    if not isinstance(size, Mapping):
        return None
    width, height = size.get("w"), size.get("h")
    return (width, height) if type(width) is type(height) is int and width > 0 and height > 0 else None


def _file_name(material: str) -> str:
    """The name of an image file. Copies kept in a project are all called the same, so they get none."""
    path = PurePath(material)
    return path.name if path.is_absolute() else ""


class _Builder:
    def __init__(self):
        self.nodes: dict[Ref, Node] = {}
        self.links: list[Link] = []
        self.issues: set[str] = set()
        self.images: dict[Ref, Ref] = {}
        # Method, class or dataset -> frame -> the elements of the frame that use it.
        self.users = defaultdict(lambda: defaultdict(list))

    def add(self, ref: Ref, label: str = "", state: str = "", *, entry=None, clip_order=None, steps=(),
            description: str = "") -> Ref:
        if ref not in self.nodes or label or state:
            self.nodes[ref] = Node(ref, label, state, entry, clip_order=clip_order, steps=steps,
                                   description=description)
        return ref

    def count(self, ref: Ref):
        self.nodes[ref] = replace(self.nodes[ref], members=self.nodes[ref].members + 1)

    def usage(self, order):
        """Count who uses the shared nodes and put their frames in timeline order."""
        users = {}
        for ref, frames in self.users.items():
            rows = sorted(frames.items(), key=lambda row: (row[0] is None, order(row[0]), row[0] or ref))
            users[ref] = tuple((frame, tuple(sorted(elements))) for frame, elements in rows)
            self.nodes[ref] = replace(self.nodes[ref], members=sum(map(len, frames.values())),
                                      frames=sum(frame is not None for frame in frames))
        return users

    def link(self, kind, source, target, evidence="", *, index=-1):
        if source not in self.nodes or target not in self.nodes:
            self.issues.add(f"unresolved_{kind}")
            return
        self.links.append(Link(kind, source, target, evidence, index))
        left, right = self.images.get(source), self.images.get(target)
        if left and right and left != right:
            self.links.append(Link("cross_frame", left, right, evidence, reason=kind))

    def subject(self, kind, item):
        key = self.add(Ref(kind, item.id), item.name)
        frame = authored_image(item)
        if frame:
            self.images[key] = self.add(frame)
            node = self.nodes[frame]
            if node.size is None:
                name = _file_name(item.properties["geometry_source_ref"]) if frame.scope else ""
                self.nodes[frame] = replace(node, label=name, size=authored_size(item))
            self.link("on_frame", key, frame)
        else:
            self.issues.add("unresolved_image")
        return key

    def learning(self, key, item, receipt_for):
        binding = dataset_binding(item)
        if binding:
            dataset = self.add(Ref("dataset", binding["dataset_id"]), binding["name"])
            self.link("assigned_dataset", key, dataset)
            self.users[dataset][self.images.get(key)].append(key)
            label = dataset_annotation(item)
            if label:
                category = self.add(Ref("class", label["class_id"], dataset.id), label["class_name"])
                self.link("assigned_class", key, category)
                self.users[category][self.images.get(key)].append(key)
                self.link("class_of", category, dataset)
        receipt = receipt_for(item)
        if not receipt:
            return
        # A receipt is historical provenance. A later re-assignment can name a different dataset.
        dataset = self.add(Ref("dataset", receipt.dataset_id))
        sample = self.add(Ref("sample", receipt.sample_id, dataset.id))
        self.link("sample_of", sample, dataset)
        imported = sample
        if receipt.annotation_id:
            imported = self.add(Ref("annotation", receipt.annotation_id, dataset.id))
            self.link("annotation_of", imported, sample)
        self.link("imported_as", key, imported, str(receipt.revision))

    def cv(self, key, assignment: Assignment):
        """One processing per frame and chain of methods.

        A frame can carry dozens of boxes searched the same way. Parameters stay out of the
        identity, so tuning one of them keeps the node, its place and the centre of the map.
        """
        frame = self.images.get(key)
        identity = ":".join((assignment.ui_mode, *assignment.methods))
        scope = frame.id if frame else f"element:{key.id}"
        processing = Ref("cv_binding", identity, scope)
        if processing not in self.nodes:
            self.add(processing, assignment.ui_mode, steps=assignment.methods)
            if frame:
                self.links.append(Link("bound_to", frame, processing))
            for name in dict.fromkeys(assignment.methods):
                self.links.append(Link("uses", processing, self.add(Ref("method", name))))
        self.count(processing)
        self.links.append(Link("bound_to", key, processing))
        for name in dict.fromkeys(assignment.methods):
            self.users[Ref("method", name)][frame].append(key)
        if assignment.saved_run:
            result = Ref("cv_result", identity, scope)
            if result not in self.nodes:
                self.links.append(Link("result", processing, self.add(result)))
            self.count(result)

    def edge(self, edge: Edge):
        for role in ("source", "target"):
            endpoint = getattr(edge, role)
            if endpoint.kind.value == "dataset_model":
                try:
                    binding = validate_dataset_binding(logical_binding(edge, role))
                except ValueError:
                    self.issues.add("unresolved_dataset_model")
                    return
                if binding["dataset_id"] != endpoint.id:
                    self.issues.add("unresolved_dataset_model")
                    return
                model = self.add(Ref(*endpoint.ref))
                dataset = self.add(Ref("dataset", endpoint.id), binding["name"])
                self.link("model_for", model, dataset)
        self.link(edge.edge_type.value, Ref(*edge.source.ref), Ref(*edge.target.ref), edge.id)

    def timeline(self, clips, sections, check_cancelled):
        previous = None
        for order, row in enumerate(sorted(clips, key=lambda clip: clip["start_frame"])):
            check_cancelled()
            clip = self.add(Ref("clip", row["clip_id"]), row["label"], "placed",
                            entry=row["start_frame"], clip_order=order, description=row.get("description", ""))
            if previous:
                self.link("next_clip", previous, clip)
            previous = clip
            parent_id = row["derived_from_clip_id"]
            if parent_id:
                parent = Ref("clip", parent_id)
                if parent not in self.nodes:
                    self.add(parent, state="historical")
                self.link("derived_from", clip, parent)
        for row in sections:
            start = self.nodes[Ref("clip", row["entry_clip_id"])].entry
            section = self.add(Ref("clip_group", row["group_id"]), row["label"],
                               entry=start + row["entry_frame_offset"])
            for clip_id in row["member_clip_ids"]:
                self.link("in_section", Ref("clip", clip_id), section)
            self.link("branch", section, Ref("element", row["branch_element_id"]))


def build_project_map(
    *, elements: Mapping, features: Mapping, edges: Mapping, groups: Mapping,
    mapping: TimelineMappingService | None, clips: Iterable[Mapping], sections: Iterable[Mapping],
    receipt_for: Callable[[ScreenElement], ImportedSample | None],
    assignment_for: Callable[[ScreenElement], Assignment | None],
    temporal=None, lineage=None, issues=(), check_cancelled: Callable[[], None] = lambda: None,
) -> ProjectMap:
    graph = _Builder()
    graph.issues.update(issues)
    for item in elements.values():
        check_cancelled()
        key = graph.subject("element", item)
        try:
            graph.learning(key, item, receipt_for)
        except ValueError:
            graph.issues.add("invalid_learning_metadata")
        try:
            assignment = assignment_for(item)
            if assignment:
                graph.cv(key, assignment)
        except ValueError:
            graph.issues.add("invalid_cv_binding")
    for item in features.values():
        check_cancelled()
        key = graph.subject("feature", item)
        if item.owner_element_id:
            graph.link("owns", Ref("element", item.owner_element_id), key, item.id)
    for group in groups.values():
        check_cancelled()
        key = graph.add(Ref("group", group.id), group.name)
        for member in group.members:
            graph.link("member", Ref(*member.ref), key, member.role)
    for edge in edges.values():
        check_cancelled()
        graph.edge(edge)
    if temporal:
        add_tracks(graph, temporal, elements, check_cancelled)
    if lineage:
        add_training(graph, lineage, check_cancelled)
    timeline = None
    if mapping is not None:
        clips = tuple(clips)
        graph.timeline(clips, sections, check_cancelled)
        timeline = TimelineLinks(mapping, clips, (key for key in graph.nodes if key.kind == "frame"))

    def place(frame):
        first = next(timeline.links(frame), None) if timeline and frame else None
        return first.index if first else inf
    # Standalone images have no temporal neighbours. Give them an explicit directory
    # so the first association can be authored without inferring one from similarity.
    images = set(graph.images.values())
    if any(key.scope == "material" for key in images):
        graph.add(_PROJECT)
        for frame in images:
            graph.link("project_image", _PROJECT, frame)
    users = graph.usage(place)
    return ProjectMap(graph.nodes, graph.links, graph.issues, timeline=timeline, users=users)


def with_frame_window(
    base: ProjectMap, *, mapping: TimelineMappingService | None, current: Ref | None,
    focus: Ref | None, playhead: int, frame_count: int,
) -> ProjectMap:
    """Resolve at most two neighbours each way. A focus change never moves Capture."""
    window = _Builder()
    if current:
        window.add(current)
        if _PROJECT in base.nodes and current not in base.nodes:
            window.link("project_image", window.add(_PROJECT), current)
    anchor = current
    if focus and focus.kind == "frame":
        anchor = focus
    elif focus and focus.kind in {"element", "feature", "observation", "cv_binding", "cv_result"}:
        anchor = base.home(focus)
    elif mapping and focus and focus in base.nodes and base.nodes[focus].entry is not None:
        playhead = base.nodes[focus].entry
        anchor = frame_key(mapping.resolve_placement(playhead).source_frame_ref)
    if mapping and anchor and not anchor.scope:
        indices = placement_page(mapping, anchor, limit=2).indices
        # A repeated frame has no unique temporal neighbourhood away from the playhead.
        if indices:
            window.add(anchor)
        centre = indices[0] if len(indices) == 1 else None
        if indices and 0 <= playhead < frame_count:
            if frame_key(mapping.resolve_placement(playhead).source_frame_ref) == anchor:
                centre = playhead
        if centre is not None:
            previous = None
            for index in range(max(0, centre - 2), min(frame_count, centre + 3)):
                frame = window.add(frame_key(mapping.resolve_placement(index).source_frame_ref))
                if previous and frame != previous:
                    window.link("next_frame", previous, frame, index=index - 1)
                previous = frame
    timeline = base.timeline.window(k for k in window.nodes if k.kind == "frame") if base.timeline else None
    return ProjectMap(window.nodes, window.links, window.issues, base=base, timeline=timeline)


def with_opened_frames(base: ProjectMap, frames: Iterable[Ref]) -> ProjectMap:
    """The index with frames that have no markup and are known only because they were opened."""
    window = _Builder()
    for frame in frames:
        if frame not in base.nodes:
            window.add(frame)
            if _PROJECT in base.nodes:
                window.link("project_image", window.add(_PROJECT), frame)
    if not window.nodes:
        return base
    timeline = base.timeline.window(k for k in window.nodes if k.kind == "frame") if base.timeline else None
    return ProjectMap(window.nodes, window.links, window.issues, base=base, timeline=timeline)
