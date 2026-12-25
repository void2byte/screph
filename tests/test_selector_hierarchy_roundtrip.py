"""Typed hierarchy edges and their indexes are one persisted relationship."""

import json

import pytest

from screen_selector.selector.application.relation_service import RelationService
from screen_selector.selector.persistence.data_manager import DataManager
from tests.test_selector_save_profile import _DummyCanvasController, _build_element


def _save_owner_hierarchy(path):
    canvas = _DummyCanvasController()
    manager = DataManager(canvas)
    canvas.data_manager = manager
    for identifier in ("1", "2", "3"):
        element = _build_element()
        element.id = identifier
        element.uuid_val = f"roundtrip-{identifier}"
        canvas.graph_manager.add_element(element)
    relations = RelationService(graph_manager=canvas.graph_manager,
        elements_map=canvas.elements_map, allow_unguarded_mutation=True)
    for child in ("2", "3"):
        assert relations.establish_hierarchy("1", child, edge_id=f"edge-{child}",
            description=f"Branch {child}", properties={"purpose": "domain"})
    assert manager.save_annotations(str(path), project_name="Hierarchy")


def _load(path):
    canvas = _DummyCanvasController()
    manager = DataManager(canvas)
    canvas.data_manager = manager
    manager.load_annotations(str(path))
    return canvas, manager.get_current_load_report()


def test_owner_create_save_load_hierarchy_is_complete(qapp, tmp_path):
    path = tmp_path / "hierarchy.json"
    _save_owner_hierarchy(path)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert len(saved["edges"]) == 2
    assert saved["gui_elements"][0]["children_ids"] == ["2", "3"]
    loaded, report = _load(path)
    assert report["status"] == "ok"
    assert report["warnings"] == []
    assert set(loaded.graph_manager.edge_objects) == {"edge-2", "edge-3"}
    for child in ("2", "3"):
        edge = loaded.graph_manager.edge_objects[f"edge-{child}"]
        assert edge.description == f"Branch {child}"
        assert edge.properties == {"purpose": "domain"}
        assert loaded.elements_map[child].parent_id == "1"


@pytest.mark.parametrize("invalid", ["duplicate_membership", "different_type", "duplicate_edge"])
def test_invalid_duplicate_relationships_are_still_reported(qapp, tmp_path, invalid):
    path = tmp_path / "hierarchy.json"
    _save_owner_hierarchy(path)
    saved = json.loads(path.read_text(encoding="utf-8"))
    if invalid == "duplicate_membership":
        saved["gui_elements"][0]["children_ids"].append("2")
    elif invalid == "different_type":
        saved["edges"][0]["edge_type"] = "association"
    else:
        saved["edges"].append(dict(saved["edges"][0], id="duplicate-edge"))
    path.write_text(json.dumps(saved), encoding="utf-8")
    loaded, report = _load(path)
    assert report["status"] != "ok"
    messages = {item["message"] for item in report["warnings"] + report["errors"]}
    assert ("edge_endpoint_not_found" if invalid == "duplicate_edge"
            else "hierarchy_edge_duplicate_pair_skipped") in messages
