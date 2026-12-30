"""Sparse timeline projection, attribution and bounded filtering without a renderer."""

from dataclasses import replace

import pytest

from learning_workspace.canvas_dataset_receipts import RECEIPT_KEY, freeze_dataset_intent, receipt_from_materialized
from screen_selector.capture.domain.temporal_identity import TimelineMappingService
from screen_selector.cv.methods.core.registry import get_method_by_step_type
from screen_selector.cv.pipeline.method_graph_ui.adapters import pipeline_spec_to_graph_spec
from screen_selector.cv.pipeline.method_graph_ui.models import serialize_graph_spec
from screen_selector.cv.pipeline.models import PipelineSpec, new_step, serialize_pipeline_spec
from screen_selector.selector.application.canvas.project_map.build import (
    build_project_map, frame_key, image_key, with_frame_window,
)
from screen_selector.selector.application.canvas.project_map.model import Link, Node, ProjectMap, Ref, View
from screen_selector.selector.domain.dataset_annotations import DATASET_ANNOTATION_FORMAT
from screen_selector.selector.domain.dataset_relations import DATASET_BINDING_FORMAT, DATASET_MODEL_RELATION_FORMAT
from screen_selector.selector.domain.features import FeatureKind, ImagePrimitiveFeature
from screen_selector.selector.domain.markup_groups import MarkupGroup, MarkupGroupMember
from screen_selector.selector.domain.models import Edge, EdgeEndpoint, EdgeType, ScreenElement
from screen_selector.selector.ui.canvas.project_map.contributions import assignment, imported_sample
from tests.test_canvas_dataset_receipts import _store, _sample, _result
from tests.test_markup_frame_transfer import _binding, _lifecycle


def _element(identifier, index, **props):
    return ScreenElement(1, 2, 20, 40, id=identifier, name="same",
                         properties={"geometry_source_frame_ref": f"a@r:{index}", **props})


def _clip(identifier, start, size, offset=0):
    return dict(clip_id=identifier, label=identifier, start_frame=start, end_frame=start+size-1,
                asset_id="a", asset_revision_id="r", source_start_frame=offset, frame_count=size,
                derived_from_clip_id="original")


def _graph(elements, *, clips=(), sections=(), centre=None, edges=(), features=(), groups=()):
    mapping = TimelineMappingService(timeline_id="test", timeline_revision=7, clips=clips)
    base = build_project_map(
        elements={item.id: item for item in elements}, features={item.id: item for item in features},
        edges={item.id: item for item in edges}, groups={item.id: item for item in groups},
        mapping=mapping, clips=clips, sections=sections,
        receipt_for=imported_sample, assignment_for=assignment,
    )
    if centre is None:
        return base
    return with_frame_window(base, mapping=mapping, playhead=centre, focus=None,
                             current=frame_key(mapping.resolve_placement(centre).source_frame_ref),
                             frame_count=sum(row["frame_count"] for row in clips))


def test_sparse_join_with_repeated_frame_split_clip_and_remote_markup():
    first = _element("1", 1)
    other = _element("2", 900_000)
    edge = Edge(EdgeEndpoint.element("1"), EdgeEndpoint.element("2"), id="author")
    feature = ImagePrimitiveFeature(id="1", kind=FeatureKind.REGION, name="same",
                                    owner_element_id="2", properties=dict(other.properties))
    group = MarkupGroup("g", "areas", members=(MarkupGroupMember("feature", "1"),))
    graph = _graph([first, other], edges=[edge], features=[feature], groups=[group],
                   clips=[_clip("a", 0, 1_000_000), _clip("repeat", 1_000_000, 2)],
                   sections=[dict(group_id="s", label="S", member_clip_ids=["repeat"],
                                  entry_clip_id="repeat", entry_frame_offset=1,
                                  branch_element_id="2")], centre=1)
    here, there = Ref("frame", "a@r:1"), Ref("frame", "a@r:900000")
    assert len([r for r in graph.nodes if r.kind == "frame"]) == 5
    assert {e.index for e in graph.links(here, View()) if e.kind == "in_clip"} == {1, 1_000_001}
    assert graph.nodes[Ref("clip", "original")].state == "historical"
    assert graph.nodes[Ref("clip", "original")].entry is None
    assert graph.nodes[Ref("clip", "original")].clip_order is None
    assert graph.nodes[Ref("clip", "repeat")].clip_order == 1
    assert graph.nodes[Ref("clip_group", "s")].entry == 1_000_001
    assert graph.nodes[Ref("clip", "repeat")].entry == 1_000_000
    assert not graph.issues
    scene = graph.scene(View(hops=8), here)
    assert {row.node.ref for row in scene.nodes} == set(graph.nodes)
    assert {"in_section", "branch", "owns", "member", "next_clip", "derived_from"} <= {
        link.kind for link in scene.links}
    assert Link("cross_frame", here, there, "author", reason="association") in scene.links
    assert not any(e.kind == "next_frame" and e.target == there for e in scene.links)
    simplified = View(hidden_nodes=frozenset({"element", "feature", "clip"}))
    assert there in {n.node.ref for n in graph.scene(simplified, here).nodes}
    for hide in ("association", "cross_frame"):
        filtered = graph.scene(replace(simplified, hidden_links=frozenset({hide})), here)
        assert there not in {n.node.ref for n in filtered.nodes}
    assert graph.scene(View(hops=0), here).links == ()


def test_a_clip_brings_its_description():
    graph = _graph([], clips=[{**_clip("a", 0, 2), "description": "Mark the button"}, _clip("b", 2, 1)], centre=0)
    assert [graph.nodes[Ref("clip", name)].description for name in "ab"] == ["Mark the button", ""]


def test_no_guess_by_label_or_timeline_ordinal_and_material_keys_are_scoped():
    a, b = _element("1", 1), _element("2", 1)
    a.properties["geometry_source_frame_ref"] = "a@old:1"
    b.properties["geometry_source_frame_ref"] = "1"
    graph = _graph([a, b], clips=[_clip("live", 0, 4)], centre=1)
    assert "unresolved_image" in graph.issues
    stale = graph.scene(View(), Ref("frame", "a@old:1"))
    assert [row.node.ref.kind for row in stale.nodes] == ["frame", "element"]
    assert not list(graph.links(Ref("element", "2"), View()))
    assert image_key("", "one.png", "sha256:abc") != image_key("", "two.png", "abc")
    assert image_key("", "one.png", "abc") != image_key("", "one.png", "xyz")
    assert image_key("bad", "one.png", "abc") is None


def test_window_follows_focus_without_expanding_the_project_index():
    clips = [_clip("movie", 0, 1_000_000)]
    base = _graph([], clips=clips)
    mapping = TimelineMappingService(timeline_id="test", timeline_revision=7, clips=clips)
    current = Ref("frame", "a@r:0")
    focus = Ref("frame", "a@r:400")
    graph = with_frame_window(base, mapping=mapping, current=current, focus=focus,
                              playhead=0, frame_count=1_000_000)
    assert not any(key.kind == "frame" for key in base.nodes)
    assert {node.node.ref for node in graph.scene(View(focus=focus, hidden_nodes=frozenset({"clip"})),
                                                current).nodes} == {
        Ref("frame", f"a@r:{number}") for number in range(398, 403)}
    assert current in graph.nodes


def test_paged_repeats_reach_the_last_occurrence_and_only_materialize_visible_edges():
    from screen_selector.selector.application.canvas.project_map.timeline import nearest_placement, placement_page
    clips = [_clip(str(i), i * 1000, 1000) for i in range(1000)]
    graph = _graph([_element(str(i), i) for i in range(1000)], clips=clips)
    target = Ref("frame", "a@r:999")
    mapping = graph.timeline.mapping
    page = placement_page(mapping, target, start=996_000, limit=2)
    assert page.indices == (996_999, 997_999) and page.next_start == 998_999
    last = placement_page(mapping, target, start=page.next_start, limit=2)
    assert last.indices == (998_999, 999_999) and last.next_start is None
    assert placement_page(mapping, target, start=996_000, stop=997_999).indices == (996_999,)
    assert nearest_placement(mapping, target, 997_499) == 996_999
    assert nearest_placement(mapping, target, 997_500) == 997_999
    assert nearest_placement(mapping, target, 999_999) == 999_999
    assert not graph.issues
    assert sum(map(len, graph._local.values())) < 10_000
    view = View(hops=1, limit=11, hidden_nodes=frozenset({"element"}))
    for offset in range(0, 1000, 10):
        scene = graph.scene(replace(view, offset=offset), target)
        assert [edge.index for edge in scene.links if edge.kind == "in_clip"] == [
            i * 1000 + 999 for i in range(offset, offset + 10)]
        assert scene.next_offset == (offset + 10 if offset < 990 else None)


def test_focusing_an_object_or_clip_loads_its_neighbours_without_seeking():
    clips = [_clip("movie", 0, 1000), _clip("tail", 1000, 20, 1000)]
    base = _graph([_element("remote", 500)], clips=clips)
    mapping = TimelineMappingService(timeline_id="test", timeline_revision=7, clips=clips)
    current = Ref("frame", "a@r:0")
    for focus, target in [(Ref("element", "remote"), 500), (Ref("clip", "tail"), 1000)]:
        graph = with_frame_window(base, mapping=mapping, current=current, focus=focus,
                                  playhead=0, frame_count=1020)
        reached = {row.node.ref for row in graph.scene(View(focus=focus), current).nodes}
        assert Ref("frame", f"a@r:{target + 1}") in reached
        assert Ref("frame", "a@r:1") not in reached
        assert current in graph.nodes


def test_receipt_is_not_an_assignment_or_proof_of_training(tmp_path):
    with _store(tmp_path / "draft.sqlite3", "dataset:a") as store:
        intent = freeze_dataset_intent(store=store, class_id="class:part", source_ref="capture:a",
                                       source_digest="sha256:" + "4" * 64, geometry=None)
        receipt = receipt_from_materialized(intent, _result(_sample()))
    item = _element("1", 0, learning_dataset={"format": DATASET_BINDING_FORMAT, "name": "B",
                    "dataset_id": "dataset:b", "task_ref": "detection.axis_aligned_boxes.v1"},
                    learning_annotation={"format": DATASET_ANNOTATION_FORMAT, "dataset_id": "dataset:b",
                    "class_id": "class:part", "class_name": "Part"})
    receipt.update(annotation_id="box", annotation_revision=1)
    item.properties[RECEIPT_KEY] = receipt
    another = _element("2", 5, **{RECEIPT_KEY: {**receipt, "annotation_id": "box2"}})
    graph = _graph([item, another])
    scene = graph.scene(View(hops=6), Ref("element", "1"))
    assert len([row for row in scene.nodes if row.node.ref.kind == "sample"]) == 1
    assert Ref("annotation", "box", "dataset:a") in graph.nodes
    assert Ref("class", "class:part", "dataset:b") in graph.nodes
    assert {e.kind for e in scene.links} == {"on_frame", "assigned_dataset", "assigned_class",
        "class_of", "imported_as", "sample_of", "annotation_of"}
    receipt.pop("sample_id")
    graph = _graph([item])
    assert "invalid_learning_metadata" in graph.issues
    assert all(r.kind != "annotation" for r in graph.nodes)


def test_logical_dataset_model_survives_without_visual_anchor():
    dataset = {"format": DATASET_BINDING_FORMAT, "name": "B", "dataset_id": "dataset:b",
               "task_ref": "detection.axis_aligned_boxes.v1"}
    edge = Edge(EdgeEndpoint.dataset_model("dataset:b"), EdgeEndpoint.element("1"),
                edge_type=EdgeType.DATASET_MODEL, properties={"dataset_model": {
                    "format": DATASET_MODEL_RELATION_FORMAT, "model_selection": "active_for_dataset",
                    "endpoints": {"source": dataset}, "canvas_anchors": {"source": {"kind": "element", "id": "removed"}}}})
    graph = _graph([_element("1", 0)], edges=[edge])
    assert not graph.issues
    assert Ref("dataset_model", "dataset:b") in graph.nodes
    assert Ref("element", "removed") not in graph.nodes
    assert {e.kind for e in graph.scene(View(), Ref("frame", "a@r:0")).links} == {
        "on_frame", "dataset_model", "model_for"}


@pytest.mark.parametrize("mode", ["single_method", "pipeline_linear", "pipeline_graph"])
def test_assigned_methods_and_results_require_matching_binding(mode):
    binding = _binding()
    if mode != "single_method":
        spec = PipelineSpec(steps=[new_step("canny")])
        binding.update(mode="Pipeline", ui_mode=mode, pipeline=serialize_pipeline_spec(spec))
        if mode == "pipeline_graph":
            binding["graph"] = serialize_graph_spec(pipeline_spec_to_graph_spec(spec))
    item = _element("1", 0, cv_compute_binding=binding, cv_compute_lifecycle=_lifecycle(binding, "1"))

    def cv_nodes():
        return {kind: [node for ref, node in _graph([item]).nodes.items() if ref.kind == kind]
                for kind in ("cv_binding", "method", "cv_result")}

    saved = cv_nodes()
    assert [node.members for node in saved["cv_result"]] == [1]
    # A step of a pipeline is the registered method that a single assignment names.
    name = binding["mode"] if mode == "single_method" else get_method_by_step_type("canny").name
    assert [node.ref.id for node in saved["method"]] == [name]
    assert [node.steps for node in saved["cv_binding"]] == [(name,)]
    binding["params"] = {"threshold": 0.1}
    tuned = cv_nodes()
    # The saved result belongs to another recipe now. The processing keeps its node, place and focus.
    assert not tuned["cv_result"] and tuned["cv_binding"] == saved["cv_binding"]


def test_dense_scene_is_deterministic_connected_and_bounded():
    refs = [Ref("element", str(i)) for i in range(50)]
    edges = [Link("association", a, b) for a in refs for b in refs if a != b]
    nodes = {key: Node(key) for key in refs}
    graph = ProjectMap(nodes, edges)
    view = View(limit=12)
    scene = graph.scene(view, refs[0])
    assert scene.truncated and len(scene.nodes) == 12 and len(scene.links) <= 48
    assert scene == ProjectMap(nodes, reversed(edges)).scene(view, refs[0])
    assert all(0 < row.depth < 1 for row in scene.nodes[1:])
    assert all(row.depth == 1 for row in graph.scene(replace(view, depth="distance"), refs[0]).nodes[1:])
    assert {link.target for link in scene.links} | {link.source for link in scene.links} == {
        row.node.ref for row in scene.nodes}
    with pytest.raises(ValueError):
        View(hidden_links=frozenset({"typo"}))
