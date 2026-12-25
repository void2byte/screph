from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import uuid
from types import SimpleNamespace

import pytest
from PySide6.QtGui import QImage, QColor

from project_core.storage import ArtifactStore
from screen_selector.cv.result_store.contracts import ResultManifest
from screen_selector.selector.domain.canvas_layers import default_canvas_layer_stack
from screen_selector.selector.persistence.project_cv_store import qimage_to_png_bytes
from screen_selector.selector.persistence.project_package_writer import ProjectPackageWriter
from screen_selector.selector.persistence.serializers import PROJECT_SCHEMA_URI
from screen_selector.selector.persistence.project_merge.contracts import MergeInput, MergeImageInput, ProjectMergeError, sha256
from screen_selector.selector.persistence.project_merge.service import plan_project_merge, publish_project_merge
from tests.selector_project_load_support import ProjectLoadTestHost


class _StorageHost(ProjectLoadTestHost):
    def __init__(self):
        from screen_selector.selector.domain.graph import GraphManager
        self.graph_manager = GraphManager()
        self.elements_map = self.graph_manager.elements
        self.canvas_view = SimpleNamespace(base_pixmap=None, screen=lambda: None)
        self.main_window_logic = SimpleNamespace(settings_manager=SimpleNamespace(get_setting=lambda key, default=None: default))
        self.initialize_project_load_host()

    def project_canvas_object_state(self):
        return {"hidden_ids": {"element": [], "feature": [], "edge": []}, "locked_objects": []}

    def project_canvas_layer_state(self):
        return self.canvas_layer_controller.stack.to_project_payload()

    def tree_modules_for_project(self):
        return list(self.tree_modules_registry)

    def set_tree_modules_for_project(self, entries):
        self.tree_modules_registry = list(entries)

    def feature_operation_history_for_project(self):
        return list(self.feature_operation_history)

    def set_image_context_from_capture_context(self, payload):
        from screen_selector.selector.domain.image_coordinates import CanvasImageContext
        self.image_context = CanvasImageContext.from_capture_context(payload)
        if self.image_source is not None:
            self.image_source = self.image_source.with_context(self.image_context)

    def set_image_source(self, source):
        self.image_source = source
        self.image_context = source.context
        self.base_pixmap = source.to_pixmap()
        self.canvas_view.base_pixmap = self.base_pixmap


def source_project(tmp_path, name, color, *, with_binding=False, with_feature=False):
    folder = tmp_path / name
    folder.mkdir()
    path = folder / (name + ".json")
    artifact_root = name + "_artifacts"
    store = ArtifactStore(folder / artifact_root)
    image = QImage(16, 12, QImage.Format.Format_RGBA8888)
    image.fill(QColor(color))
    record = store.write_bytes("context/base.png", qimage_to_png_bytes(image))
    digest = record.content_sha256.removeprefix("sha256:")
    source_ref = artifact_root + "/context/base.png"
    coordinate = {"space": "screenshot_raw_px", "units": "px", "origin": "top_left",
        "raw_size_px": {"w": 16, "h": 12}, "source_screenshot_id": "shot_same",
        "source_image_ref": source_ref, "source_image_sha256": digest}
    source = {"id": "shot_same", "source_screenshot_id": "shot_same", "kind": "full_source_image",
        "role": "base_screenshot", "source_kind": "canvas", "ref": "context/base.png",
        "artifact_ref": "context/base.png", "path": source_ref, "mime": "image/png", "sha256": digest,
        "size_px": {"w": 16, "h": 12}, "coordinate_contract": coordinate, "used_by": {}, "is_primary": True}
    parent, child = str(uuid.UUID(int=1)), str(uuid.UUID(int=2))
    elements = []
    for identity, parent_id, children in ((parent, None, [child]), (child, parent, [])):
        elements.append({"id": identity, "uuid_val": identity, "name": name + identity[-1],
            "bounding_box": {"x1": 1, "y1": 2, "width": 3, "height": 4},
            "geometry": {"schema_version": "screph.geometry.v1", "type": "rect", "space": "screenshot_raw_px",
                "units": "px", "origin": "top_left", "bbox": {"x": 1, "y": 2, "w": 3, "h": 4},
                "closed": True, "geometry_revision": 0, "source": {"revision": digest, "size_px": {"w": 16, "h": 12}}},
            "parent_id": parent_id, "children_ids": children, "image_series": [],
            "description_human": "Keep literal " + identity,
            "properties": {"geometry_source_ref": source_ref, "geometry_source_sha256": digest,
                           "geometry_source_frame_ref": ""}})
    if with_binding:
        from screen_selector.cv.deferred_binding import validate_binding
        from screen_selector.selector.application.authoring.cv_state import CanvasCVState, lifecycle_from_state
        binding = validate_binding({"format": "screph.cv-compute-binding.v1", "mode": "Threshold",
            "ui_mode": "single_method", "cv_mode": "vision", "params": {"threshold": 37},
            "pipeline": {}, "graph": {}, "full_image": False, "source_ref": source_ref,
            "source_sha256": "sha256:" + digest, "presentation_id": "", "presentation_recipe_hash": ""})
        elements[0]["properties"].update(cv_compute_binding=binding,
            cv_compute_lifecycle=lifecycle_from_state(CanvasCVState(parent, "original"), binding,
                {"element_id": parent, "project_ref": str(path), "source_revision": digest}))
    features = []
    if with_feature:
        from screen_selector.selector.persistence.serializers import image_primitive_feature_from_dict, image_primitive_feature_to_dict
        assets = []
        for kind in ("crop", "mask", "preview"):
            record = store.write_bytes(f"features/pattern/{kind}.png", qimage_to_png_bytes(image.copy(1, 2, 3, 4)))
            assets.append({"kind": kind, "role": kind, "ref": record.artifact_ref, "artifact_ref": record.artifact_ref,
                "path": artifact_root + "/" + record.artifact_ref, "mime": "image/png",
                "sha256": record.content_sha256.removeprefix("sha256:"), "size_px": {"w": 3, "h": 4},
                "source": {"created_from_screenshot_sha256": digest, "bbox_at_capture": {"x": 1, "y": 2, "w": 3, "h": 4}},
                "stale": False})
        features = [image_primitive_feature_to_dict(image_primitive_feature_from_dict({
            "id": "feat_pattern", "kind": "pattern", "name": "Other-frame pattern", "assets": assets,
            "geometry": deepcopy(elements[0]["geometry"]), "properties": deepcopy(elements[1]["properties"]),
            "created_at": "2026-11-08T00:00:00Z", "updated_at": "2026-11-08T00:00:00Z",
            "source": {"source_image_id": "shot_same", "source_image_ref": source_ref, "source_image_sha256": digest}}))]
    payload = {"$schema": PROJECT_SCHEMA_URI, "schema_version": "0.3.0", "json_role": "canonical_project",
        "project_info": {"project_id": str(uuid.uuid4()), "name": name, "version": "2.0.0", "annotation_timestamp": "2026-11-08T00:00:00Z"},
        "artifact_root": artifact_root, "coordinate_contract": coordinate,
        "canvas_object_state": {"hidden_ids": {"element": [], "feature": [], "edge": []}, "locked_objects": []},
        "canvas_layer_state": default_canvas_layer_stack().to_project_payload(),
        "context": {"base_screenshot_path": source_ref},
        "capture_context": {"source_mode": "image_file", "source_image_ref": source_ref,
                            "source_image_hash": digest, "raw_size_px": {"w": 16, "h": 12}},
        "source_images": [source], "gui_elements": elements, "image_features": features, "edges": []}
    result = ProjectPackageWriter(filepath=str(path), project_dir=str(folder), artifact_dir_name=artifact_root,
        artifact_store=store).finalize_and_write(root_dict=payload, manifest=ResultManifest(schema_version=3),
            regions_dict={}, source_images_write_report={})
    assert result.ok
    return path


def test_import_preserves_hierarchy_colliding_identity_and_exact_sources(tmp_path, qapp):
    a, b = source_project(tmp_path, "a", "red", with_binding=True), source_project(tmp_path, "b", "blue")
    original = {p: p.read_bytes() for p in (a, b)}
    destination = tmp_path / "merged" / "bot.json"
    plan = plan_project_merge([MergeInput(a, "Press"), MergeInput(b, "Conveyor")], destination, project_name="Line")
    assert not plan.report()["issues"]
    result = publish_project_merge(plan)
    assert result["verification"]["imported_elements"] == 4
    assert result["verification"]["timeline_frames"] == 2
    payload = json.loads(destination.read_text(encoding="utf-8"))
    from screen_selector.selector.application.save_profile_service import normalize_save_profile
    assert normalize_save_profile(payload["save_profile"]).project_target_by_mode
    authored = [e for e in payload["gui_elements"] if "project_import" in e.get("properties", {})]
    assert len({e["uuid_val"] for e in authored}) == 4
    assert len({e["properties"]["geometry_source_frame_ref"] for e in authored}) == 2
    props = next(e["properties"] for e in authored if "cv_compute_binding" in e["properties"])
    assert props["cv_compute_binding"]["params"] == {"threshold": 37}
    assert props["cv_compute_binding"]["source_ref"] == props["geometry_source_ref"]
    assert props["cv_compute_lifecycle"]["state"] == "stale"
    from screen_selector.shared.selection_context import SelectionContextToken
    context = SelectionContextToken.from_value(props["cv_compute_lifecycle"]["intent"]["selection_context"])
    assert context.source_revision == 1
    assert context.source_ref == props["geometry_source_ref"]
    assert props["cv_compute_lifecycle"]["intent"]["source_identity"] == props["geometry_source_sha256"]
    assert props["project_import"]["origin_cv_lifecycle"]["state"] == "assigned"
    for origin in plan.origins:
        imported = {e["id"]: e for e in authored}
        parent = origin.id_maps["element"][str(uuid.UUID(int=1))]
        child = origin.id_maps["element"][str(uuid.UUID(int=2))]
        assert imported[child]["parent_id"] == parent
        assert imported[parent]["children_ids"] == [child]
        assert imported[child]["description_human"] == "Keep literal " + str(uuid.UUID(int=2))
    assert all(p.read_bytes() == data for p, data in original.items())
    with pytest.raises(ProjectMergeError, match="already exists"):
        publish_project_merge(plan)


def test_changed_input_and_missing_source_fail_before_publication(tmp_path, qapp):
    source = source_project(tmp_path, "a", "red", with_binding=True)
    destination = tmp_path / "merged" / "bot.json"
    plan = plan_project_merge([MergeInput(source, "Press")], destination, project_name="Line")
    source.write_bytes(source.read_bytes() + b"\n")
    with pytest.raises(ProjectMergeError, match="changed after planning"):
        publish_project_merge(plan)
    assert not destination.parent.exists()
    (source.parent / "a_artifacts/context/base.png").unlink()
    plan = plan_project_merge([MergeInput(source, "Press")], destination, project_name="Line")
    assert plan.report()["issues"]
    with pytest.raises(ProjectMergeError, match="blocking issues"):
        publish_project_merge(plan)
    assert not destination.parent.exists()


def test_shared_cv_reference_inventory_is_idempotent_and_verified(tmp_path, qapp):
    from screen_selector.cv.reference_assets import preserve_reference_inventory, artifact_ref, PREFIX
    from screen_selector.selector.persistence.write_report import WriteReport

    source = source_project(tmp_path, "a", "red")
    material = source.parent / "a_artifacts/context/base.png"
    ref = artifact_ref(PREFIX + sha256(material))
    original = ArtifactStore(source.parent / "a_artifacts")
    original.write_bytes(ref, material.read_bytes(), media_type="image/png", file_ext="png")
    target = ArtifactStore(tmp_path / "target")
    for _ in range(2):
        preserve_reference_inventory(source_project_dir=str(source.parent),
            source_artifact_root_rel="a_artifacts", destination_store=target,
            write_report=WriteReport.create())
    assert target.read_bytes(ref) == material.read_bytes()
    (tmp_path / "target" / ref).write_bytes(b"corrupt")
    with pytest.raises(ValueError):
        preserve_reference_inventory(source_project_dir=str(source.parent),
            source_artifact_root_rel="a_artifacts", destination_store=target,
            write_report=WriteReport.create())


def test_feature_preservation_reuses_only_exact_preimported_bytes(tmp_path, qapp):
    from screen_selector.selector.persistence.feature_artifact_preserver import preserve_feature_artifacts
    from screen_selector.selector.persistence.write_report import WriteReport

    source = source_project(tmp_path, "a", "red")
    material = source.parent / "a_artifacts/context/base.png"
    ref = "context/base.png"
    target = ArtifactStore(tmp_path / "target")
    target.write_bytes(ref, material.read_bytes())
    feature = {"assets": [{"kind": "crop", "artifact_ref": ref, "sha256": sha256(material), "mime": "image/png"}]}
    for _ in range(2):
        preserve_feature_artifacts(feature, source_project_dir=str(source.parent),
            source_artifact_root_rel="a_artifacts", artifact_dir_name="target",
            artifact_store=target, write_report=WriteReport.create())
    assert target.read_bytes(ref) == material.read_bytes()
    (tmp_path / "target" / ref).write_bytes(b"different immutable bytes")
    with pytest.raises(ValueError, match="conflicts with its bytes"):
        preserve_feature_artifacts(feature, source_project_dir=str(source.parent),
            source_artifact_root_rel="a_artifacts", artifact_dir_name="target",
            artifact_store=target, write_report=WriteReport.create())
    assert (tmp_path / "target" / ref).read_bytes() == b"different immutable bytes"


def test_merged_other_frame_feature_survives_reused_snapshot_autosave(tmp_path, qapp):
    from screen_selector.selector.persistence.data_manager import DataManager
    from screen_selector.selector.persistence.project_load_preparation import prepare_project_load
    from screen_selector.selector.persistence.artifact_index_validator import ArtifactIndexValidator
    from screen_selector.capture.domain.project_timeline_state import read_project_timeline_state

    cover = source_project(tmp_path, "cover", "red")
    other = source_project(tmp_path, "other", "blue", with_feature=True)
    canonical = tmp_path / "merged" / "bot.json"
    plan = plan_project_merge([MergeInput(cover, "Press"), MergeInput(other, "Drives")], canonical, project_name="Line")
    publish_project_merge(plan)
    host = _StorageHost()
    manager = DataManager(host)
    host.data_manager = manager
    assert manager.load_annotations(str(canonical)).committed
    state = read_project_timeline_state(canonical)
    manager._get_project_timeline_state = lambda: state
    # Publish a normal Capture preview before autosaving: its fresh coordinate
    # context must retain source declarations for the other frame's feature.
    from screen_selector.selector.application.capture_bridge import CaptureBridge
    from screen_selector.selector.persistence.source_material_identity import decode_source_material
    frame = plan.origins[0].source_frames[0]
    image = decode_source_material((cover.parent / "cover_artifacts/context/base.png").read_bytes())

    def publish_source(source):
        host.image_source = source
        host.image_context = source.context
        host.base_pixmap = source.to_pixmap()
        host.canvas_view.base_pixmap = host.base_pixmap

    host.set_image_source = publish_source
    bridge = CaptureBridge(SimpleNamespace(canvas_controller=host))
    source_declarations = deepcopy(manager.current_capture_context["source_images"])
    bridge._publish_preview_source(SimpleNamespace(image=image, digest=frame["preview_sha256"], metadata={}),
        {"source_ref": frame["binding_ref"], "frame_ref": frame["frame_ref"]})
    assert manager.current_capture_context["source_images"] == source_declarations
    autosave = tmp_path / "autosave" / "autosave_session.json"
    autosave.parent.mkdir()
    assert manager.save_annotations(str(autosave)), manager.current_save_diagnostics
    state = read_project_timeline_state(autosave)
    snapshot = manager.capture_auto_save_snapshot()
    assert manager.save_annotations_from_snapshot(snapshot, str(autosave))
    loaded = prepare_project_load(str(autosave), attempt_id="reused-autosave")
    payload = loaded.read_result.payload
    assert payload["project_import"]["input_count"] == 2
    feature = payload["image_features"][0]
    assert feature["source"]["source_image_sha256"] != payload["coordinate_contract"]["source_image_sha256"]
    validator = ArtifactIndexValidator(project_dir=str(autosave.parent), artifact_dir_name=payload["artifact_root"],
                                       artifact_store=ArtifactStore(autosave.parent / payload["artifact_root"]))
    assert validator.validate_project_payload(payload)["status"] == "ok"
    wrong = deepcopy(payload)
    wrong["image_features"][0]["source"]["source_image_id"] = "unknown-source"
    assert validator.validate_project_payload(wrong)["asset_state_errors"]
    assert len(feature["assets"]) == 3
    assert all(sha256(autosave.parent / asset["path"]) == asset["sha256"] for asset in feature["assets"])


def test_superseded_autosave_stops_between_imported_materials(tmp_path, qapp, monkeypatch):
    from screen_selector.selector.persistence.data_manager import DataManager
    from screen_selector.capture.domain.project_timeline_state import read_project_timeline_state

    source = source_project(tmp_path, "source", "red", with_feature=True)
    canonical = tmp_path / "merged" / "project.json"
    publish_project_merge(plan_project_merge([MergeInput(source, "Main")], canonical, project_name="Test"))
    pinned = canonical.read_bytes()
    host = _StorageHost()
    manager = DataManager(host)
    host.data_manager = manager
    assert manager.load_annotations(str(canonical)).committed
    state = read_project_timeline_state(canonical)
    manager._get_project_timeline_state = lambda: state
    snapshot = manager.capture_auto_save_snapshot()
    import project_core.storage_import as storage_import

    writes = []
    read_back = storage_import._digest_pinned_file

    def interrupt_after_first_material(directory, name):
        # The published read-back runs once per imported material.
        result = read_back(directory, name)
        writes.append(name)
        manager._autosave_superseded_before = manager._autosave_generation + 1
        return result

    # One worker makes the stop point exact; with N workers at most the N
    # materials already dispatched finish after the save is superseded.
    monkeypatch.setattr(storage_import, "DEFAULT_IMPORT_WORKERS", 1)
    monkeypatch.setattr(storage_import, "_digest_pinned_file", interrupt_after_first_material)
    destination = tmp_path / "autosave" / "project.json"
    destination.parent.mkdir()
    assert manager.save_annotations_from_snapshot(snapshot, str(destination),
        expected_autosave_generation=manager._autosave_generation)
    assert len(writes) == 1
    assert not destination.exists()
    assert canonical.read_bytes() == pinned


def test_extra_images_deduplicate_bytes_keep_observations_and_survive_rotation(tmp_path, qapp, monkeypatch):
    from screen_selector.selector.persistence.project_merge.preservation import preserve_project_import_materials
    from screen_selector.selector.persistence.project_load_preparation import prepare_project_load

    source = source_project(tmp_path, "a", "red", with_binding=True)
    original = source.parent / "a_artifacts/context/base.png"
    duplicate = tmp_path / "same.png"
    duplicate.write_bytes(original.read_bytes())
    destination = tmp_path / "merged" / "bot.json"
    images = [MergeImageInput(original, "active", sha256(original), {"family": "shield"}),
              MergeImageInput(duplicate, "idle", sha256(duplicate), {"family": "guns"})]
    plan = plan_project_merge([MergeInput(source, "Press")], destination, project_name="Line", images=images)
    assert len(plan.extra_frames) == 1
    assert len(plan.extra_frames[0]["origins"]) == 2
    result = publish_project_merge(plan)
    assert result["verification"]["timeline_frames"] == 2
    loaded = prepare_project_load(str(destination), attempt_id="test")
    reference = loaded.metadata.current_project_payload_snapshot["project_import"]
    target = ArtifactStore(tmp_path / "rotated")
    preserved = preserve_project_import_materials(reference,
        source_project_dir=destination.parent, source_artifact_root="bot_artifacts",
        destination_store=target, destination_artifact_root="new_artifacts")
    assert preserved["receipt_ref"] == "new_artifacts/import_receipt.json"
    assert target.read_bytes(plan.extra_frames[0]["destination_ref"]) == original.read_bytes()
    receipt = json.loads(target.read_bytes("import_receipt.json"))
    assert len(receipt["extra_frames"][0]["origins"]) == 2
    from screen_selector.selector.persistence.data_manager import DataManager
    from screen_selector.capture.domain.project_timeline_state import read_project_timeline_state
    controller = _StorageHost()
    manager = DataManager(controller)
    controller.data_manager = manager
    assert manager.load_annotations(str(destination)).committed
    # Model a real Capture frame selection before Save, not merely opening
    # the canonical's file-backed cover image.
    from screen_selector.selector.domain.image_source import CanvasImageSource
    from screen_selector.selector.domain.image_coordinates import CanvasImageContext
    from screen_selector.selector.persistence.source_material_identity import decode_source_material
    from screen_selector.selector.persistence.source_material_identity import (
        IMAGE_IDENTITY_SCHEME, image_identity,
    )
    frame = plan.origins[0].source_frames[0]
    # ADR-050: the merge declares the pixel identity of the decoded material.
    assert frame["preview_sha256"] == image_identity(decode_source_material(original.read_bytes()))
    context = CanvasImageContext.from_capture_context(dict(manager.current_capture_context,
        source_image_ref=frame["binding_ref"], source_image_sha256=frame["preview_sha256"],
        source_image_hash=frame["preview_sha256"], raw_size_px={"w": 16, "h": 12}))
    controller.image_source = CanvasImageSource.from_qimage(decode_source_material(original.read_bytes()),
        context=context, source_ref=frame["binding_ref"], frame_ref=frame["frame_ref"])
    controller.image_context = context
    controller.base_pixmap = controller.image_source.to_pixmap()
    controller.canvas_view.base_pixmap = controller.base_pixmap
    timeline = read_project_timeline_state(destination)
    monkeypatch.setattr(manager, "_get_project_timeline_state", lambda: timeline)
    saved_as = tmp_path / "saved-as" / "project.json"
    saved_as.parent.mkdir()
    assert manager.save_annotations(str(saved_as)), manager.current_save_diagnostics
    saved = prepare_project_load(str(saved_as), attempt_id="after-normal-save")
    saved_sources = [row for row in saved.read_result.payload["source_images"] if "source_frame_ref" in row]
    assert len(saved_sources) == 2  # identical bytes, two durable Capture identities
    assert {json.dumps(row["source_frame_ref"], sort_keys=True) for row in saved_sources} == {
        json.dumps(row["source_frame_ref"], sort_keys=True)
        for row in loaded.read_result.payload["source_images"]}
    assert all(sha256(saved_as.parent / row["path"]) == row["sha256"] for row in saved_sources)
    active = next(row for row in saved_sources if row["source_frame_ref"]["asset_id"] == frame["asset_id"])
    authored = next(row for row in saved.read_result.payload["gui_elements"] if "project_import" in row.get("properties", {}))
    assert authored["properties"]["geometry_source_ref"] == frame["binding_ref"]
    assert authored["properties"]["geometry_source_sha256"] == frame["preview_sha256"]
    assert authored["geometry"]["source"]["revision"] == frame["preview_sha256"]
    binding = authored["properties"]["cv_compute_binding"]
    assert binding["source_ref"] == frame["binding_ref"]
    assert binding["source_sha256"] == 'sha256:' + frame["preview_sha256"]
    assert controller.image_source.source_ref == frame["binding_ref"]
    assert controller.image_source.context.source_image_sha256 == frame["preview_sha256"]
    assert active["frame_material_equivalence"]["file_sha256"] == active["sha256"]
    first_proof = deepcopy(active["frame_material_equivalence"])
    first_origin_count = sum("source_frame_origin" in row for row in saved.read_result.payload["source_images"])
    assert first_origin_count == 1
    timeline = read_project_timeline_state(saved_as)
    assert manager.save_annotations(str(saved_as)), manager.current_save_diagnostics
    repeated = prepare_project_load(str(saved_as), attempt_id="repeated-frame-save").read_result.payload
    repeated_sources = [row for row in repeated["source_images"] if "source_frame_ref" in row]
    assert len(repeated_sources) == 2
    assert repeated_sources[0]["frame_material_equivalence"] == first_proof
    assert sum("source_frame_origin" in row for row in repeated["source_images"]) == first_origin_count
    # A changed PNG encoding retains the old material and moves only the
    # active declaration. Frame/asset identity and original timeline stay put.
    import screen_selector.selector.persistence.source_image_context_writer as image_writer
    encode = image_writer.qimage_to_png_bytes
    monkeypatch.setattr(image_writer, "qimage_to_png_bytes", lambda image, **_: encode(image, png_quality=100))
    assert manager.save_annotations(str(saved_as)), manager.current_save_diagnostics
    recoded = prepare_project_load(str(saved_as), attempt_id="recoded-frame-save").read_result.payload
    active = next(row for row in recoded["source_images"] if row.get("source_frame_ref", {}).get("asset_id") == frame["asset_id"])
    assert active["sha256"] != repeated_sources[0]["sha256"]
    assert len([row for row in recoded["source_images"] if "source_frame_ref" in row]) == 2
    proof = active["frame_material_equivalence"]
    assert sha256(saved_as.parent / recoded["artifact_root"] / proof["previous_artifact_ref"]) == proof["previous_file_sha256"]
    assert active["preview_image_sha256"] == frame["preview_sha256"]
    assert "preview_image_metadata" not in active
    assert recoded["image_identity_scheme"] == IMAGE_IDENTITY_SCHEME
    recoded_authored = next(row for row in recoded["gui_elements"] if row['id'] == authored['id'])
    assert recoded_authored['properties'] == authored['properties']
    assert recoded_authored['geometry'] == authored['geometry']
    assert saved.metadata.current_project_payload_snapshot["project_import"]["sha256"] == reference["sha256"]
    saved_timeline = read_project_timeline_state(saved_as)
    assert saved_timeline.frame_count == timeline.frame_count
    assert all(Path(source.path).is_relative_to(saved_as.parent) and Path(source.path).is_file()
               for source in saved_timeline.sources)
    # Reopen the saved canonical, then select the actual unchanged Capture
    # source. Artifact PNG compression must not strand geometry/CV on its hash.
    from PySide6.QtGui import QPixmap
    from PySide6.QtWidgets import QApplication
    from screen_selector.selector.application.capture_preview import _Prepare
    from screen_selector.selector.application.capture_bridge import CaptureBridge
    from screen_selector.selector.application.authoring.availability import source_affinity
    reopened = _StorageHost()
    reopened.data_manager = DataManager(reopened)
    assert reopened.data_manager.load_annotations(str(saved_as)).committed
    prepared = []
    timeline_context = dict(timeline_id=saved_timeline.timeline_id,
        timeline_revision=saved_timeline.timeline_revision, frame_index=0,
        source_ref=frame['binding_ref'], frame_ref=frame['frame_ref'])
    job = _Prepare(0, QPixmap(saved_timeline.sources[0].path).toImage(),
        {'preview_timeline_context': timeline_context}, prepared.append)
    job.run()
    QApplication.processEvents()
    (_epoch, preview, error), = prepared
    assert error is None
    CaptureBridge(SimpleNamespace(canvas_controller=reopened))._publish_preview_source(preview, timeline_context)
    restored = reopened.elements_map[authored['id']]
    assert source_affinity(restored, reopened.image_source.context.source_image_sha256) == 'current'
    assert restored.properties['cv_compute_binding'] == binding
    assert reopened.image_source.source_ref == frame['binding_ref']
    pinned_saved = sha256(saved_as)
    # A frame token alone must not authorize preservation of an unrelated
    # preview identity, even when the displayed pixels happen to be equal.
    from dataclasses import replace
    valid_source = controller.image_source
    controller.image_source = replace(valid_source,
        context=replace(valid_source.context, source_image_sha256='b' * 64))
    assert not manager.save_annotations(str(saved_as))
    assert sha256(saved_as) == pinned_saved
    controller.image_source = valid_source
    changed = controller.image_source.image.copy()
    changed.fill(QColor("blue"))
    controller.image_source = CanvasImageSource.from_qimage(changed,
        context=controller.image_context, source_ref=controller.image_source.source_ref,
        frame_ref=controller.image_source.frame_ref)
    controller.base_pixmap = controller.image_source.to_pixmap()
    controller.canvas_view.base_pixmap = controller.base_pixmap
    assert not manager.save_annotations(str(saved_as))
    assert sha256(saved_as) == pinned_saved
