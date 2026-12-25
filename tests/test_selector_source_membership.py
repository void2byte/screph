from copy import deepcopy
import json
from pathlib import Path

from screen_selector.capture.domain.project_timeline_state import read_project_timeline_state
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.selection_area import is_geometry_only_selection_area
from screen_selector.selector.persistence.data_manager import DataManager
from screen_selector.selector.persistence.project_merge.contracts import MergeInput, sha256
from screen_selector.selector.persistence.project_merge.service import plan_project_merge, publish_project_merge
from screen_selector.selector.persistence.source_material_identity import decode_source_material
from tests.test_selector_project_merge import _StorageHost, source_project
from tests.test_selector_source_publication import _Canvas


def test_unframed_publication_usage_excludes_foreign_and_unattributed_subjects(tmp_path):
    canvas = _Canvas()
    canvas.element("own")
    canvas.element("foreign", source="other.png", digest="b" * 64)
    canvas.element("foreign-frame", frame="asset@rev:1")
    path = tmp_path / "project.json"
    assert canvas.manager.save_annotations(str(path))
    source = json.loads(path.read_text(encoding="utf-8"))["source_images"][0]
    assert source["used_by"] == {"element_ids": ["own"]}


def test_repeated_multiframe_save_keeps_memberships_geometry_and_asset_bytes(tmp_path, qapp, monkeypatch):
    first = source_project(tmp_path, "first", "red", with_feature=True)
    second = source_project(tmp_path, "second", "blue", with_feature=True)
    project = tmp_path / "merged" / "project.json"
    plan = plan_project_merge([MergeInput(first, "First"), MergeInput(second, "Second")],
                              project, project_name="Two frames")
    publish_project_merge(plan)
    host = _StorageHost()
    manager = DataManager(host)
    host.data_manager = manager
    assert manager.load_annotations(str(project)).committed
    timeline = read_project_timeline_state(project)
    monkeypatch.setattr(manager, "_get_project_timeline_state", lambda: timeline)
    original = json.loads(project.read_text(encoding="utf-8"))
    assets = {(feature["id"], index): (project.parent / asset["path"]).read_bytes()
              for feature in original["image_features"] for index, asset in enumerate(feature["assets"])}
    frames = [origin.source_frames[0] for origin in plan.origins]
    destination = tmp_path / "saved" / "project.json"
    destination.parent.mkdir()
    payload = original
    for frame in (frames[0], frames[0], frames[1], frames[1]):
        row = next(row for row in payload["source_images"]
                   if row.get("source_frame_ref", {}).get("asset_id") == frame["asset_id"])
        source_path = manager.current_project_dir + "/" + row["path"]
        image = decode_source_material(Path(source_path).read_bytes(),
            image_identity_sha256=row["preview_image_sha256"])
        context = CanvasImageContext(source_image_ref=frame["binding_ref"],
            source_image_sha256=frame["preview_sha256"], raw_size_px={"w": 16, "h": 12})
        host.image_source = CanvasImageSource.from_qimage(image, context=context,
            source_ref=frame["binding_ref"], frame_ref=frame["frame_ref"])
        host.image_context = context
        host.canvas_view.base_pixmap = host.image_source.to_pixmap()
        own_elements = sorted(key for key, subject in host.elements_map.items()
            if subject.properties.get("geometry_source_frame_ref") == frame["frame_ref"]
            and not is_geometry_only_selection_area(subject))
        own_features = sorted(key for key, subject in host.features_map.items()
            if subject.properties.get("geometry_source_frame_ref") == frame["frame_ref"])
        foreign_geometry = {subject.id: deepcopy(subject.geometry_v1.to_payload())
            for subject in host.elements_map.values()
            if subject.properties.get("geometry_source_frame_ref") != frame["frame_ref"]}
        foreign_rows = {row["id"]: deepcopy(row) for row in payload["source_images"]
            if row.get("source_frame_ref", {}).get("asset_id") not in (None, frame["asset_id"])}
        assert manager.save_annotations(str(destination)), manager.current_save_diagnostics
        saved = json.loads(destination.read_text(encoding="utf-8"))
        primary = saved["source_images"][0]
        assert primary["used_by"] == {"element_ids": own_elements, "image_feature_ids": own_features}
        assert primary["source_frame_ref"]["asset_id"] == frame["asset_id"]
        assert len([row for row in saved["source_images"] if "source_frame_ref" in row]) == 2
        for row in saved["source_images"]:
            assert sha256(destination.parent / row["path"]) == row["sha256"]
            if row["id"] in foreign_rows:
                assert row["used_by"] == foreign_rows[row["id"]]["used_by"]
                assert row["sha256"] == foreign_rows[row["id"]]["sha256"]
        for subject in host.elements_map.values():
            if subject.id in foreign_geometry:
                assert subject.geometry_v1.to_payload() == foreign_geometry[subject.id]
        for feature in saved["image_features"]:
            for index, asset in enumerate(feature["assets"]):
                assert (destination.parent / asset["path"]).read_bytes() == assets[feature["id"], index]
        timeline = read_project_timeline_state(destination)
        payload = saved
