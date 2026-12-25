"""What one scene of the project map shows: the centre comes first and shared nodes lead nowhere."""

import random
from collections import Counter, defaultdict
from dataclasses import replace
from pathlib import Path

import pytest

from screen_selector.capture.domain.temporal_identity import TimelineMappingService
from screen_selector.selector.application.canvas.project_map.build import (
    Assignment, build_project_map, with_frame_window,
)
from screen_selector.selector.application.canvas.project_map.model import Link, Node, ProjectMap, Ref, View
from screen_selector.selector.domain.dataset_annotations import DATASET_ANNOTATION_FORMAT, DATASET_ANNOTATION_KEY
from screen_selector.selector.domain.dataset_relations import DATASET_BINDING_FORMAT, DATASET_BINDING_KEY
from screen_selector.selector.domain.models import ScreenElement

FRAMES = 400
SEARCH = Assignment("single_method", ("Template-Match",))


def _frame(number):
    return Ref("frame", f"a@r:{number}")


def _boxes(number, count, assignment=SEARCH, **props):
    return [ScreenElement(1, 2, 20, 40, id=f"{number}-{n}", name="box", properties={
        "geometry_source_frame_ref": f"a@r:{number}", "geometry_source_size_px": {"w": 640, "h": 360},
        "assignment": assignment, **props}) for n in range(count)]


def _trained(number, count):
    """Boxes of one class of one dataset, without CV."""
    return _boxes(number, count, None, **{
        DATASET_BINDING_KEY: {"format": DATASET_BINDING_FORMAT, "name": "Parts", "dataset_id": "dataset:parts",
                              "task_ref": "detection.axis_aligned_boxes.v1"},
        DATASET_ANNOTATION_KEY: {"format": DATASET_ANNOTATION_FORMAT, "dataset_id": "dataset:parts",
                                 "class_id": "class:part", "class_name": "Part"}})


class _Project:
    """One clip of 400 frames with some of them marked up. ``cut`` of them stand before it once more."""

    def __init__(self, elements, cut=range(0)):
        self.start = len(cut)
        clips = [dict(clip_id=name, label=name, start_frame=start, end_frame=start + len(part) - 1, asset_id="a",
                      asset_revision_id="r", source_start_frame=part.start, frame_count=len(part),
                      derived_from_clip_id="")
                 for name, start, part in (("cut", 0, cut), ("film", self.start, range(FRAMES))) if part]
        self.mapping = TimelineMappingService(timeline_id="t", timeline_revision=1, clips=clips)
        self.graph = build_project_map(
            elements={item.id: item for item in elements}, features={}, edges={}, groups={}, mapping=self.mapping,
            clips=clips, sections=(), receipt_for=lambda item: None,
            assignment_for=lambda item: item.properties["assignment"])

    def scene(self, number, view=View()):
        graph = with_frame_window(self.graph, mapping=self.mapping, current=_frame(number), focus=view.focus,
                                  playhead=self.start + number, frame_count=self.start + FRAMES)
        return graph.scene(view, _frame(number))


def _refs(scene, kind):
    return {row.node.ref for row in scene.nodes if row.node.ref.kind == kind}


def test_boxes_searched_the_same_way_share_one_processing_of_their_frame():
    chain = Assignment("pipeline_linear", ("Template-Match", "Contours"))
    items = _boxes(5, 12) + _boxes(6, 2) + [replace(_boxes(5, 1, chain)[0], id="chain")]
    items[0].properties["assignment"] = replace(SEARCH, saved_run="run")
    graph = _Project(items).graph
    rows = {ref: node for ref, node in graph.nodes.items() if ref.kind == "cv_binding"}
    assert sorted((ref.scope, node.steps, node.members) for ref, node in rows.items()) == [
        ("a@r:5", ("Template-Match",), 12), ("a@r:5", ("Template-Match", "Contours"), 1),
        ("a@r:6", ("Template-Match",), 2)]
    # The step of a chain and the single method are one node that knows where it is used.
    method = graph.nodes[Ref("method", "Template-Match")]
    assert (method.members, method.frames) == (15, 2)
    assert [node.members for ref, node in graph.nodes.items() if ref.kind == "cv_result"] == [1]
    assert graph.nodes[_frame(5)].size == (640, 360)


def test_a_shared_method_does_not_lead_to_other_frames():
    project = _Project([box for number in range(0, FRAMES, 10) for box in _boxes(number, 3)])
    apart = frozenset({"in_clip"})   # only the method connects these frames
    for view in (View(hidden_links=apart), View(hops=8, limit=256, hidden_links=apart)):
        scene = project.scene(200, view)
        assert _refs(scene, "method") == {Ref("method", "Template-Match")}
        assert {ref.scope for ref in _refs(scene, "cv_binding")} == {"a@r:200"}
        assert _refs(scene, "frame") == {_frame(number) for number in range(198, 203)}
        assert not scene.truncated
    # Frames reached by the clip come with their own processing, never a processing without its frame.
    wide = project.scene(200, View(hops=6, limit=160))
    assert len(_refs(wide, "frame")) > 20
    assert {ref.scope for ref in _refs(wide, "cv_binding")} <= {ref.id for ref in _refs(wide, "frame")}


def test_a_shared_class_does_not_lead_to_other_frames():
    project = _Project([box for number in range(0, FRAMES, 10) for box in _trained(number, 3)])
    scene = project.scene(200, View(hidden_links=frozenset({"in_clip"})))
    assert _refs(scene, "class")
    assert _refs(scene, "frame") == {_frame(number) for number in range(198, 203)}


@pytest.mark.parametrize("kind", ["class", "dataset"])
def test_a_class_and_a_dataset_in_the_centre_show_their_frames_in_timeline_order(kind):
    project = _Project([box for number in range(0, FRAMES, 2) for box in _trained(number, 4)])
    focus = next(ref for ref in project.graph.nodes if ref.kind == kind)
    frames = _refs(project.scene(200, View(focus=focus)), "frame")
    assert len(frames) > 70
    assert frames == {_frame(number) for number in range(0, 2 * len(frames), 2)}


def test_a_method_in_the_centre_shows_the_frames_that_use_it_page_by_page():
    boxes = [box for number in range(0, FRAMES, 2) for box in _boxes(number, 4)]
    project = _Project(boxes)
    focus, seen, offset = Ref("method", "Template-Match"), [], 0
    while offset is not None:
        scene = project.scene(200, View(focus=focus, offset=offset))
        assert not _refs(scene, "cv_binding")
        used = [link for link in scene.links if link.kind == "uses" and link.source.kind == "frame"]
        assert {link.evidence for link in used} <= {"4"}
        seen += [link.source for link in used]
        assert scene.next_offset is None or scene.next_offset > offset
        offset = scene.next_offset
    first = project.scene(200, View(focus=focus))
    assert len(_refs(first, "frame")) == 79
    assert {_frame(number) for number in range(0, FRAMES, 2)} <= set(seen)
    assert _Project(boxes[::-1]).scene(200, View(focus=focus)) == first


def test_a_dataset_leads_to_its_versions_however_many_boxes_use_it():
    dataset, version = Ref("dataset", "d"), Ref("dataset_version", "v", "d")
    boxes = {Ref("element", str(number)): _frame(number) for number in range(700)}
    graph = ProjectMap({ref: Node(ref) for ref in (dataset, version, *boxes, *boxes.values())}, (
        Link("version_of", version, dataset), *(Link("assigned_dataset", box, dataset) for box in boxes),
        *(Link("on_frame", box, frame) for box, frame in boxes.items())))
    scene = graph.scene(View(hops=6), _frame(0))
    assert [row.node.ref for row in scene.nodes] == [_frame(0), Ref("element", "0"), dataset, version]
    assert not scene.truncated


@pytest.mark.parametrize("count", [20, 30])
def test_the_own_markup_cv_and_clip_come_before_the_markup_of_neighbours(count):
    scene = _Project([box for number in range(98, 103) for box in _boxes(number, count)]).scene(100)
    boxes = Counter(ref.id.split("-")[0] for ref in _refs(scene, "element"))
    assert boxes["100"] == count
    assert Ref("clip", "film") in _refs(scene, "clip")
    assert "a@r:100" in {ref.scope for ref in _refs(scene, "cv_binding")}
    assert _refs(scene, "method") == {Ref("method", "Template-Match")}   # one name for all these boxes
    assert {_frame(99), _frame(101)} <= _refs(scene, "frame")
    assert len(scene.nodes) == 80 and scene.truncated


def test_a_frame_with_more_markup_than_fits_still_shows_its_method_and_surroundings():
    scene = _Project(_boxes(100, 200)).scene(100)
    shown = {row.node.ref for row in scene.nodes}
    assert {Ref("method", "Template-Match"), Ref("clip", "film"), _frame(99), _frame(101)} <= shown
    assert len(_refs(scene, "cv_binding")) == 1 and len(_refs(scene, "element")) > 60


def test_the_frames_of_a_marked_clip_leave_room_for_the_own_markup_and_cv():
    others = [box for number in range(0, FRAMES, 2) if number != 100 for box in _boxes(number, 4)]
    scene = _Project([*others, *_boxes(100, 60)]).scene(100)
    assert sum(ref.id.startswith("100-") for ref in _refs(scene, "element")) == 60
    assert "a@r:100" in {ref.scope for ref in _refs(scene, "cv_binding")}


@pytest.mark.parametrize("cut", [range(0), range(270, 290)])   # also when the frame stands elsewhere before it
def test_a_long_clip_is_read_from_the_current_frame_outwards(cut):
    marked = range(0, FRAMES, 2)
    scene = _Project([box for number in marked for box in _boxes(number, 1, None)], cut).scene(280)
    shown = {int(ref.id.rpartition(":")[2]) for ref in _refs(scene, "frame")}
    left_out = set(marked) - shown
    assert len(shown) > 20 and left_out
    assert max(abs(number - 280) for number in shown) <= min(abs(number - 280) for number in left_out)


def test_a_long_section_is_read_from_the_open_frame_outwards_and_as_the_centre_from_its_beginning():
    """120 clips of 10 frames in one section, the open frame lies in the clip 60."""
    clips = [dict(clip_id=str(n), label=str(n), start_frame=10 * n, end_frame=10 * n + 9, asset_id="a",
                  asset_revision_id="r", source_start_frame=10 * n, frame_count=10, derived_from_clip_id="")
             for n in range(120)]
    sections = [dict(group_id="s", label="s", entry_clip_id="0", entry_frame_offset=0,
                     member_clip_ids=[clip["clip_id"] for clip in clips], branch_element_id="605-0")]
    mapping = TimelineMappingService(timeline_id="t", timeline_revision=1, clips=clips)
    base = build_project_map(
        elements={"605-0": _boxes(605, 1, None)[0]}, features={}, edges={}, groups={}, mapping=mapping, clips=clips,
        sections=sections, receipt_for=lambda item: None, assignment_for=lambda item: None)

    def shown(focus):
        graph = with_frame_window(base, mapping=mapping, current=_frame(605), focus=focus, playhead=605, frame_count=1200)
        return {int(ref.id) for ref in _refs(graph.scene(View(focus=focus, limit=20), _frame(605)), "clip")}

    near = shown(None)
    left_out = set(range(120)) - near
    assert len(near) > 5
    assert max(abs(n - 60) for n in near) <= min(abs(n - 60) for n in left_out) + 1
    assert shown(Ref("clip_group", "s")) == set(range(19))


def test_project_images_connect_standalone_images_only():
    def image(name, path):
        return ScreenElement(1, 2, 20, 40, id=name, name=name, properties={
            "geometry_source_ref": str(path), "geometry_source_sha256": f"sha256:{name}", "assignment": None})

    project = _Project([*_boxes(10, 1), *_boxes(300, 1), image("opened", Path("photo.png").absolute()),
                        image("saved", "project_artifacts/context/base/base_screenshot.png")])
    folder = Ref("project", "images")
    apart = View(hops=8, hidden_links=frozenset({"in_clip"}))
    scene = project.scene(10, apart)
    assert folder in _refs(scene, "project") and _frame(300) not in _refs(scene, "frame")
    alone = {ref for ref in project.graph.nodes if ref.scope == "material"}
    one = next(iter(alone))
    assert len(alone) == 2 and not alone & _refs(scene, "frame")
    around = project.graph.scene(replace(apart, focus=one), None)
    assert _refs(around, "frame") == alone
    assert {project.graph.nodes[ref].label for ref in alone} == {"photo.png", ""}


def test_a_box_comes_with_its_frame_or_stays_out():
    here, there = _frame(0), _frame(9)
    clip, section, box = Ref("clip", "c"), Ref("clip_group", "s"), Ref("element", "e")
    around = (here, clip, section)
    graph = ProjectMap({ref: Node(ref) for ref in (*around, box, there)}, (
        Link("association", here, clip), Link("in_section", clip, section), Link("branch", section, box),
        Link("on_frame", box, there)))

    def shown(**view):
        scene = graph.scene(View(**view), here)
        return [row.node.ref for row in scene.nodes], scene.truncated

    assert shown(hops=4, limit=8) == ([*around, box, there], False)
    assert shown(hops=3, limit=8) == ([*around], False)   # the frame is out of reach
    assert shown(hops=4, limit=4) == ([*around], True)    # there is room for the box alone
    # Without frames on the map a box is a node like any other.
    assert shown(hops=3, limit=8, hidden_links=frozenset({"on_frame"})) == ([*around, box], False)


def test_a_box_counts_the_shortest_way_to_its_frame():
    here, near, far = map(_frame, (0, 1, 2))
    cv, first, second = Ref("cv_binding", "cv"), Ref("element", "1"), Ref("element", "2")
    pairs = {Ref("element", "3"): far, Ref("element", "4"): near, Ref("element", "5"): far}
    graph = ProjectMap({ref: Node(ref) for ref in (here, near, far, cv, first, second, *pairs)}, (
        *(Link("bound_to", ref, cv) for ref in (here, first, second)),
        *(Link("on_frame", box, frame) for box, frame in {first: here, second: here, **pairs}.items()),
        Link("association", first, Ref("element", "3")), Link("association", second, Ref("element", "4")),
        Link("cross_frame", here, near, reason="association"), Link("cross_frame", here, far, reason="association")))
    for hops, missing in ((2, {Ref("element", "5")}), (3, set())):
        scene = graph.scene(View(focus=cv, hops=hops), here)
        assert graph.nodes.keys() - {row.node.ref for row in scene.nodes} == missing
        assert not scene.truncated


def test_markup_keeps_its_frame_when_there_are_too_many_links():
    group, frame = Ref("group", "g"), _frame(0)
    shared = {Ref("dataset", "d"): "assigned_dataset", Ref("class", "c", "d"): "assigned_class",
              Ref("cv_binding", "cv"): "bound_to", frame: "on_frame"}
    boxes = [Ref("element", str(n)) for n in range(70)]
    graph = ProjectMap({ref: Node(ref) for ref in (group, *shared, *boxes)}, [
        *(Link("member", box, group) for box in boxes),
        *(Link(kind, box, ref) for box in boxes for ref, kind in shared.items())])
    scene = graph.scene(View(focus=group), None)
    assert scene.truncated and len(_refs(scene, "element")) == 70
    assert sum(link.kind == "on_frame" for link in scene.links) == 70


def test_widening_keeps_the_filters_and_ends_at_the_largest_view():
    view = View(focus=_frame(3), hidden_nodes=frozenset({"group"}), hops=4, limit=80)
    assert view.widened(0) is view
    assert view.widened(1) == replace(view, focus=None, hops=6, limit=160)
    assert view.widened(9) == replace(view, focus=None, hops=8, limit=256)


def test_a_scene_is_the_whole_neighbourhood_when_it_fits_and_a_connected_part_when_not():
    kinds = ("frame", "element", "group", "sample", "track", "clip_group")
    for seed in range(120):
        rng = random.Random(seed)
        refs = [Ref(rng.choice(kinds), str(n)) for n in range(24)]
        links = {Link("association", *rng.sample(refs, 2)) for _ in range(rng.randrange(12, 60))}
        graph = ProjectMap({ref: Node(ref) for ref in refs}, links)
        beside = defaultdict(set)
        for link in links:
            beside[link.source].add(link.target)
            beside[link.target].add(link.source)
        for hops in (0, 1, 3, 8):
            reached, layer = {refs[0]: 0}, [refs[0]]
            for step in range(1, hops + 1):
                layer = list(dict.fromkeys(other for ref in layer for other in sorted(beside[ref]) if other not in reached))
                reached.update(dict.fromkeys(layer, step))
            whole = graph.scene(View(hops=hops, limit=64), refs[0])
            assert {row.node.ref: row.hops for row in whole.nodes} == reached
            assert set(whole.links) == {link for link in links if {link.source, link.target} <= reached.keys()}
            assert not whole.truncated and whole.next_offset is None
            part = graph.scene(View(hops=hops, limit=5), refs[0])
            shown = {row.node.ref for row in part.nodes}
            assert len(shown) == min(5, len(reached)) and shown <= reached.keys()
            assert part.truncated == (len(reached) > 5)
            assert all(row.hops <= hops for row in part.nodes)
            assert part == ProjectMap({ref: Node(ref) for ref in refs}, sorted(links, reverse=True)).scene(
                View(hops=hops, limit=5), refs[0])
