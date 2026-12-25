from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import hashlib
import json

import pytest
from PySide6.QtGui import QColor, QImage

from screen_selector.cv.deferred_binding import FORMAT as BINDING_FORMAT, binding_recipe_hash
from screen_selector.selector.application.authoring.cv_state import (
    CanvasCVLifecycle, CanvasCVState, lifecycle_from_state,
)
from screen_selector.selector.domain.features import FeatureGeometry, FeatureKind, ImagePrimitiveFeature
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.models import ImageAnnotationEntry, ScreenElement
from screen_selector.selector.persistence.data_manager import DataManager
from screen_selector.selector.persistence.project_cv_store import qimage_to_png_bytes
from screen_selector.selector.persistence.serializers import screen_element_from_dict
from screen_selector.selector.persistence.source_material_identity import image_identity
from screen_selector.selector.persistence.source_publication import SourcePublication, SourcePublicationError
from screen_selector.shared.selection_context import SelectionContextToken


class _Canvas:
    def __init__(self):
        image = QImage(96, 64, QImage.Format.Format_RGBA8888)
        image.fill(QColor(21, 47, 83))
        for x in range(96):
            image.setPixelColor(x, x % 64, QColor(x * 2, 17, 200))
        # An opened image file is identified by its pixels (ADR-050), never by
        # the bytes Save writes for it.
        digest = image_identity(image)
        self.image_source = CanvasImageSource.from_qimage(image, context=CanvasImageContext(
            source_image_ref="input.png", source_image_sha256=digest,
            raw_size_px={"w": 96, "h": 64},
        ))
        self.source_revision = 3
        self._project_generation = 4
        self.canvas_view = SimpleNamespace(base_pixmap=self.image_source.image, screen=lambda: None)
        self.elements_map = {}
        self.features_map = {}
        self.feature_matches_map = {}
        self.markup_groups_map = {}
        self.graph_manager = SimpleNamespace(elements=self.elements_map, edge_objects={})
        self.current_project_file_path = ""
        self.main_window_logic = SimpleNamespace(settings_manager=SimpleNamespace(
            get_setting=lambda key, default=None, **_kwargs: 6 if key == "files.png_compression" else default
        ))
        self.project_canvas_object_state = lambda: {"hidden_ids": {"element": [], "feature": [], "edge": []}, "locked_objects": []}
        self.project_canvas_layer_state = lambda: {"layers": [{"id": key, "visible": True, "opacity": 1.0}
            for key in ("base", "cv", "annotations", "features", "agent", "measurements")]}
        self.tree_modules_for_project = lambda: []
        self.feature_operation_history_for_project = lambda: []
        self.manager = DataManager(self)
        self.data_manager = self.manager
        self.manager.set_current_capture_context({
            "source_image_ref": "input.png", "source_image_hash": digest,
            "raw_size_px": {"w": 96, "h": 64},
        })

    def set_image_context_from_capture_context(self, context):
        self.image_source = self.image_source.with_context(CanvasImageContext.from_capture_context(context))

    def geometry_source_revision_token(self):
        return self.image_source.context.source_image_sha256

    def element(self, key="1", *, source="input.png", digest=None, frame=""):
        element = ScreenElement(id=key, x1=2, y1=3, x2=40, y2=30, properties={
            "geometry_source_ref": source,
            "geometry_source_sha256": digest or self.image_source.context.source_image_sha256,
            "geometry_source_revision": digest or self.image_source.context.source_image_sha256,
            "geometry_source_frame_ref": frame,
        })
        self.elements_map[key] = element
        return element


def test_real_save_moves_matching_authored_sources_after_png_publication(tmp_path: Path):
    canvas = _Canvas()
    original_digest = canvas.image_source.context.source_image_sha256
    element = canvas.element()
    foreign = canvas.element("2", source="other.png", digest="b" * 64)
    other_frame = canvas.element("3", frame="other-frame:1")
    foreign_before, frame_before = deepcopy(foreign.properties), deepcopy(other_frame.properties)
    feature = ImagePrimitiveFeature(
        id="feature", display_id="4", kind=FeatureKind.REGION,
        geometry=FeatureGeometry(bbox={"x": 1, "y": 2, "w": 10, "h": 12}, source_revision=original_digest),
        properties=deepcopy(element.properties),
    )
    canvas.features_map[feature.id] = feature
    foreign_feature = ImagePrimitiveFeature(
        id="foreign-feature", display_id="5", kind=FeatureKind.REGION,
        geometry=FeatureGeometry(bbox={"x": 1, "y": 2, "w": 10, "h": 12}, source_revision="b" * 64),
        properties=deepcopy(foreign.properties),
        source={"source_image_ref": "other.png", "source_image_sha256": "b" * 64},
    )
    canvas.features_map[foreign_feature.id] = foreign_feature
    path = tmp_path / "project.json"
    assert canvas.manager.save_annotations(str(path), project_name="Source publication")
    payload = json.loads(path.read_text(encoding="utf-8"))
    source = payload["source_images"][0]
    digest, reference = source["sha256"], source["path"]
    assert digest != original_digest  # Same pixels; deliberately different PNG compression.
    assert hashlib.sha256((tmp_path / reference).read_bytes()).hexdigest() == digest
    assert canvas.image_source.context.source_image_sha256 == digest
    assert canvas.image_source.source_ref == reference
    assert element.properties["geometry_source_sha256"] == digest
    assert element.properties["geometry_source_ref"] == reference
    assert element.geometry_v1.source_revision == digest
    assert foreign.properties == foreign_before
    assert other_frame.properties == frame_before
    assert payload["gui_elements"][1]["geometry"]["source"]["revision"] == "b" * 64
    restored = screen_element_from_dict(payload["gui_elements"][0])
    assert restored.properties["geometry_source_sha256"] == restored.geometry_v1.source_revision == digest
    assert restored.properties["geometry_source_ref"] == reference
    assert feature.geometry.source_revision == feature.properties["geometry_source_sha256"] == digest
    assert feature.source["source_image_ref"] == reference
    assert payload["image_features"][0]["geometry"]["source"]["revision"] == digest
    assert payload["image_features"][1]["geometry"]["source"]["revision"] == "b" * 64
    assert payload["image_features"][1]["source"] == foreign_feature.source
    assert not payload["image_features"][1].get("assets")


def test_failed_publication_preserves_live_context_metadata_and_snapshot(tmp_path, monkeypatch):
    from screen_selector.selector.persistence.project_package_writer import ProjectPackageWriter
    canvas = _Canvas()
    element = canvas.element()
    context, properties, source = deepcopy(canvas.manager.current_capture_context), deepcopy(element.properties), canvas.image_source
    canvas.manager.current_project_payload_snapshot = {"previous": True}
    def fail_write(*_args, **_kwargs):
        assert canvas.image_source is source
        assert element.properties == properties
        raise OSError("publication rejected")
    monkeypatch.setattr(ProjectPackageWriter, "_write_project_json_tmp", fail_write)
    assert not canvas.manager.save_annotations(str(tmp_path / "project.json"), project_name="Failure")
    assert canvas.image_source is source
    assert element.properties == properties
    assert canvas.manager.current_capture_context == context
    assert canvas.manager.current_project_payload_snapshot == {"previous": True}
    assert not (tmp_path / "project.json").exists()


@pytest.mark.parametrize("change", ["image", "pixels", "frame", "revision", "generation", "reference"])
def test_source_publication_refuses_changed_owner_even_with_equal_pixels(change):
    canvas = _Canvas()
    publication = SourcePublication.capture(canvas, canvas.image_source.image, image_digest="")
    if change == "image":
        canvas.image_source = CanvasImageSource.from_qimage(canvas.image_source.image, context=canvas.image_source.context)
    elif change == "pixels":
        canvas.image_source.image.setPixelColor(0, 0, QColor(255, 0, 0))
    elif change == "frame":
        from dataclasses import replace
        canvas.image_source = replace(canvas.image_source, frame_ref="new-frame")
    elif change == "reference":
        canvas.image_source = canvas.image_source.with_context(CanvasImageContext(source_image_ref="other.png"))
    elif change == "revision":
        canvas.source_revision += 1
    else:
        canvas._project_generation += 1
    with pytest.raises(SourcePublicationError):
        publication.check_current(canvas)


@pytest.mark.parametrize("prefix", ["", "sha256:"])
def test_source_remap_updates_only_matching_cv_intent_and_keeps_result_evidence(prefix):
    from dataclasses import replace
    canvas = _Canvas()
    element = canvas.element()
    old_digest = canvas.image_source.context.source_image_sha256
    binding = dict(format=BINDING_FORMAT, mode="Canny", ui_mode="single_method", cv_mode="gui_automation",
        params={}, pipeline={}, graph={}, full_image=True, source_ref="input.png", source_sha256=prefix + old_digest,
        presentation_id="", presentation_recipe_hash="")
    context = SelectionContextToken(element_id="1", project_ref="before", source_revision=3, source_ref="input.png").to_dict()
    lifecycle = lifecycle_from_state(CanvasCVState("1", "before"), binding, context, source_identity=prefix + old_digest)
    element.properties.update(cv_compute_binding=binding, cv_compute_lifecycle=lifecycle)
    entry = ImageAnnotationEntry(image_path="", cv_metadata={"spatial_provenance": {"source": old_digest}})
    element.image_series.append(entry)
    evidence = deepcopy(entry.cv_metadata)
    publication = replace(SourcePublication.capture(canvas, canvas.image_source.image, image_digest=""),
        new_ref="saved.png", new_sha256="c" * 64, source_image_id="shot_saved", project_ref="saved.json")
    plan = publication.prepare_subjects(canvas)
    assert element.properties["cv_compute_binding"] == binding
    plan.commit()
    current_binding = element.properties["cv_compute_binding"]
    current_lifecycle = element.properties["cv_compute_lifecycle"]
    assert current_binding["source_sha256"] == "sha256:" + "c" * 64
    assert current_lifecycle["intent"]["binding_recipe_hash"] == binding_recipe_hash(current_binding)
    assert current_lifecycle["intent"]["selection_context"]["source_ref"] == "saved.png"
    assert current_lifecycle["state"] == "stale"
    assert not current_lifecycle["result_saved"] and not current_lifecycle["result_applied"]
    assert entry.cv_metadata == evidence
    plan.rollback()
    assert element.properties["cv_compute_binding"] == binding


def test_source_publication_refuses_corrupt_or_different_stored_pixels(tmp_path):
    from project_core.storage import ArtifactStore
    canvas = _Canvas()
    publication = SourcePublication.capture(canvas, canvas.image_source.image, image_digest="")
    store = ArtifactStore(tmp_path / "artifacts")
    image = QImage(96, 64, QImage.Format.Format_RGBA8888)
    image.fill(QColor(255, 0, 0))
    record = store.write_bytes("context/other.png", qimage_to_png_bytes(image), media_type="image/png", file_ext="png")
    with pytest.raises(SourcePublicationError):
        publication.with_artifact(store=store, source=dict(artifact_ref=record.artifact_ref,
            path="artifacts/context/other.png", sha256=record.content_sha256.removeprefix("sha256:")), project_ref="project.json")


def _assign_ready_cv(canvas, element):
    digest = canvas.image_source.context.source_image_sha256
    binding = dict(format=BINDING_FORMAT, mode="Canny", ui_mode="single_method", cv_mode="gui_automation",
        params={}, pipeline={}, graph={}, full_image=True, source_ref=canvas.image_source.source_ref,
        source_sha256=digest, presentation_id="", presentation_recipe_hash="")
    token = SelectionContextToken(element_id=element.id, source_revision=canvas.source_revision,
        source_ref=canvas.image_source.source_ref).to_dict()
    state = CanvasCVState(element.id, "context", CanvasCVLifecycle.READY,
        result_saved=True, result_applied=True,
        result={"run_id": "previous-run", "artifact_ref": "previous.png", "artifact_sha256": "d" * 64})
    element.properties.update(cv_compute_binding=binding, cv_compute_lifecycle=lifecycle_from_state(
        state, binding, token, source_identity=digest))


def test_save_rebases_real_history_including_redo_without_rewriting_cv_evidence(tmp_path):
    from screen_selector.selector.application.undo.canvas.gateway import CanvasProjectMutationGateway
    from screen_selector.selector.application.undo.project_undo_service import ProjectUndoService
    from screen_selector.selector.domain.graph import GraphManager
    from screen_selector.selector.domain.selection_subject import SelectionSubject
    canvas = _Canvas()
    canvas.graph_manager = GraphManager()
    canvas.elements_map = canvas.elements_cache = canvas.graph_manager.elements
    canvas.features_cache = canvas.features_map
    canvas.feature_matches_cache = canvas.feature_matches_map
    canvas.markup_groups_cache = canvas.markup_groups_map
    canvas.edges_map = canvas.graph_manager.edge_objects
    canvas.selection_subject = SelectionSubject.none()
    canvas.update_view = lambda: None
    service = ProjectUndoService(project_generation=canvas._project_generation)
    canvas.main_window_logic.project_undo_service = service
    gateway = CanvasProjectMutationGateway(canvas, service)
    element = canvas.element()
    canvas.elements_map.pop(element.id)
    _assign_ready_cv(canvas, element)
    old_digest = canvas.image_source.context.source_image_sha256
    evidence = {"spatial_provenance": {"source": old_digest}, "run_id": "old-run"}
    element.image_series.append(ImageAnnotationEntry(image_path="", cv_metadata=deepcopy(evidence)))
    gateway.run_element_creation(element, lambda: canvas.graph_manager.add_element(element), label="Create")
    feature = ImagePrimitiveFeature(id="feature", display_id="2", kind=FeatureKind.REGION,
        geometry=FeatureGeometry(bbox={"x": 2, "y": 3, "w": 10, "h": 12}, source_revision=old_digest),
        properties={key: value for key, value in element.properties.items() if key.startswith("geometry_source_")})
    gateway.run_feature_presence_mutation(feature.id,
        lambda: canvas.features_map.update({feature.id: feature}), label="Feature")
    gateway.run_element_mutation([element.id], lambda: setattr(element, "name", "edited"), label="Rename")
    assert service.undo().ok  # Save must retain the unapplied rename.
    index, count = service.stack.index(), service.stack.count()
    commands = tuple(service.stack.command(i).metadata.command_id for i in range(count))
    assert canvas.manager.save_annotations(str(tmp_path / "project.json"))
    digest = canvas.image_source.context.source_image_sha256
    assert digest != old_digest
    assert (service.stack.index(), service.stack.count()) == (index, count)
    assert commands == tuple(service.stack.command(i).metadata.command_id for i in range(count))
    assert not feature.asset_ref and not feature.asset_meta  # Save generated only a detached projection.
    from screen_selector.selector.application.undo.snapshot_values import snapshot_values_equal
    expected = service.stack.command(count - 1)._before[element.id].element
    actual = canvas.elements_map[element.id]
    assert not {key: (value, getattr(expected, key)) for key, value in vars(actual).items()
        if not snapshot_values_equal(value, getattr(expected, key))}
    assert service.redo().ok
    assert canvas.elements_map[element.id].properties["cv_compute_binding"]["source_sha256"] == "sha256:" + digest
    assert canvas.elements_map[element.id].properties["cv_compute_lifecycle"]["state"] == "stale"
    assert service.move_to(0).ok
    assert not canvas.elements_map and not canvas.features_map
    assert service.move_to(count).ok
    restored = canvas.elements_map[element.id]
    assert restored.image_series[0].cv_metadata == evidence
    assert restored.properties["geometry_source_sha256"] == digest
    assert restored.properties["cv_compute_binding"]["source_ref"] == canvas.image_source.source_ref
    assert canvas.features_map[feature.id].source["source_image_sha256"] == digest
    assert service.undo().ok
    canvas.elements_map[element.id].name = "external"
    assert not service.redo().ok  # Exact authored-state conflict is still enforced.


def test_repeated_save_preserves_ready_result_for_unchanged_published_source(tmp_path):
    canvas = _Canvas()
    element = canvas.element()
    path = tmp_path / "project.json"
    assert canvas.manager.save_annotations(str(path))
    _assign_ready_cv(canvas, element)
    before = deepcopy(element.properties)
    assert canvas.manager.save_annotations(str(path))
    assert element.properties == before
    assert element.properties["cv_compute_lifecycle"]["state"] == "ready"


def test_full_save_guards_do_not_rescan_project_for_each_element(tmp_path, monkeypatch):
    from screen_selector.selector.persistence.source_publication import PreparedSourceSubjects
    calls = {"source": 0, "subjects": 0}
    source_check, subjects_check = SourcePublication.check_current, PreparedSourceSubjects.check_current

    def check_source(*args):
        calls["source"] += 1
        return source_check(*args)

    def check_subjects(*args):
        calls["subjects"] += 1
        return subjects_check(*args)

    monkeypatch.setattr(SourcePublication, "check_current", check_source)
    monkeypatch.setattr(PreparedSourceSubjects, "check_current", check_subjects)
    counts = []
    for size in (1, 64):
        canvas = _Canvas()
        for index in range(size):
            canvas.element(str(index))
        before = dict(calls)
        assert canvas.manager.save_annotations(str(tmp_path / f"project-{size}.json"))
        counts.append({key: value - before[key] for key, value in calls.items()})
    assert counts[0] == counts[1]
    assert all(value > 0 for value in counts[1].values())


@pytest.mark.parametrize("change", ["source_pixels", "subject_properties"])
def test_change_during_payload_build_rejects_save_without_replacing_project(tmp_path, monkeypatch, change):
    from screen_selector.selector.persistence.project_domain_payload_builder import ProjectDomainPayloadBuilder
    canvas = _Canvas()
    element = canvas.element()
    path = tmp_path / "project.json"
    assert canvas.manager.save_annotations(str(path))
    previous = path.read_bytes()
    build = ProjectDomainPayloadBuilder.build

    def change_after_build(builder):
        result = build(builder)
        if change == "source_pixels":
            canvas.image_source.image.setPixelColor(0, 0, QColor(255, 0, 0))
        else:
            element.properties["changed_during_save"] = True
        return result

    monkeypatch.setattr(ProjectDomainPayloadBuilder, "build", change_after_build)
    assert not canvas.manager.save_annotations(str(path))
    assert path.read_bytes() == previous


def test_reopened_cv_binding_follows_reencoded_source_on_resave(tmp_path):
    canvas = _Canvas()
    element = canvas.element()
    _assign_ready_cv(canvas, element)
    # CVPanelContextToken uses a qualified digest, unlike the Canvas PNG row.
    element.properties["cv_compute_binding"]["source_sha256"] = (
        "sha256:" + canvas.image_source.context.source_image_sha256)
    path = tmp_path / "project.json"
    assert canvas.manager.save_annotations(str(path))
    first = json.loads(path.read_text(encoding="utf-8"))
    first_source = first["source_images"][0]
    first_digest = first_source["sha256"]
    assert first["gui_elements"][0]["properties"]["cv_compute_binding"]["source_sha256"] == (
        "sha256:" + first_source["sha256"])

    reopened = _Canvas()
    # PNG metadata changes encoding without changing the source RGBA pixels.
    source_image = QImage(str(tmp_path / first_source["path"]))
    source_image.setText("publication-test", "reopened")
    reopened.image_source = CanvasImageSource.from_qimage(source_image,
        context=CanvasImageContext.from_capture_context(first["capture_context"]))
    reopened.canvas_view.base_pixmap = reopened.image_source.image
    restored = screen_element_from_dict(first["gui_elements"][0])
    reopened.elements_map[restored.id] = restored
    reopened.manager.set_current_capture_context(first["capture_context"])
    reopened.manager.current_project_dir = str(tmp_path)
    reopened.manager.current_artifact_root_rel = first["artifact_root"]
    assert reopened.manager.save_annotations(str(path))
    final = json.loads(path.read_text(encoding="utf-8"))
    published = final["source_images"][0]
    binding = final["gui_elements"][0]["properties"]["cv_compute_binding"]
    assert published["sha256"] != first_digest
    assert binding["source_ref"] == published["path"]
    assert binding["source_sha256"] == "sha256:" + published["sha256"]
    assert restored.properties["cv_compute_binding"] == binding
    assert QImage(str(tmp_path / published["path"])).convertToFormat(QImage.Format.Format_RGBA8888) == (
        source_image.convertToFormat(QImage.Format.Format_RGBA8888))


def test_publication_does_not_repair_binding_for_a_different_source(tmp_path):
    canvas = _Canvas()
    element = canvas.element()
    _assign_ready_cv(canvas, element)
    binding = element.properties["cv_compute_binding"]
    binding["source_sha256"] = "sha256:" + "b" * 64
    lifecycle = element.properties["cv_compute_lifecycle"]
    lifecycle["intent"]["binding_recipe_hash"] = binding_recipe_hash(binding)
    lifecycle["intent"]["source_identity"] = binding["source_sha256"]
    before_binding, before_intent = deepcopy(binding), deepcopy(lifecycle["intent"])
    original_digest = canvas.image_source.context.source_image_sha256
    assert canvas.manager.save_annotations(str(tmp_path / "project.json"))
    assert canvas.image_source.context.source_image_sha256 != original_digest
    assert element.properties["cv_compute_binding"] == before_binding
    assert element.properties["cv_compute_lifecycle"]["intent"] == before_intent
    assert element.properties["cv_compute_lifecycle"]["state"] == "stale"


def test_prepublication_source_change_leaves_previous_project_and_context(tmp_path, monkeypatch):
    from screen_selector.selector.persistence.project_package_writer import ProjectPackageWriter
    canvas = _Canvas()
    element = canvas.element()
    path = tmp_path / "project.json"
    assert canvas.manager.save_annotations(str(path))
    previous = path.read_bytes()
    context, properties = deepcopy(canvas.manager.current_capture_context), deepcopy(element.properties)
    write = ProjectPackageWriter._write_project_json_tmp
    def mutate_before_publish(*args, **kwargs):
        canvas.image_source.image.setPixelColor(0, 0, QColor(255, 0, 0))
        return write(*args, **kwargs)
    monkeypatch.setattr(ProjectPackageWriter, "_write_project_json_tmp", mutate_before_publish)
    assert not canvas.manager.save_annotations(str(path))
    assert path.read_bytes() == previous
    assert canvas.manager.current_capture_context == context
    assert element.properties == properties


def test_autosave_publishes_frozen_source_without_touching_live_owner(tmp_path, qapp):
    canvas = _Canvas()
    element = canvas.element()
    source, properties = canvas.image_source, deepcopy(element.properties)
    source.context.metadata["nested"] = {"value": "captured"}
    snapshot = canvas.manager.capture_auto_save_snapshot()
    source.context.metadata["nested"]["value"] = "later"
    assert snapshot.canvas_controller.image_source.context.metadata["nested"]["value"] == "captured"
    path = tmp_path / "autosave.json"
    assert canvas.manager.save_annotations_from_snapshot(snapshot, str(path))
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["gui_elements"][0]["geometry"]["source"]["revision"] == payload["source_images"][0]["sha256"]
    assert canvas.image_source is source and element.properties == properties


def test_prepared_metadata_refuses_replaced_map_owner():
    from dataclasses import replace
    canvas = _Canvas()
    canvas.element()
    publication = replace(SourcePublication.capture(canvas, canvas.image_source.image, image_digest=""),
        new_ref="saved.png", new_sha256="c" * 64)
    plan = publication.prepare_subjects(canvas)
    canvas.elements_map = dict(canvas.elements_map)
    with pytest.raises(SourcePublicationError, match="owner changed"):
        plan.commit()


@pytest.mark.parametrize("save_kind", ["save_as", "autosave"])
def test_existing_feature_assets_survive_save_from_a_different_frame(tmp_path, qapp, save_kind):
    from screen_selector.selector.persistence.serializers import image_primitive_feature_from_dict
    canvas = _Canvas()
    element = canvas.element()
    feature = ImagePrimitiveFeature(
        id="feature", display_id="4", kind=FeatureKind.REGION,
        geometry=FeatureGeometry(bbox={"x": 1, "y": 2, "w": 10, "h": 12},
                                 source_revision=canvas.geometry_source_revision_token()),
        properties=deepcopy(element.properties),
    )
    canvas.features_map[feature.id] = feature
    source = tmp_path / "source" / "project.json"
    source.parent.mkdir()
    assert canvas.manager.save_annotations(str(source))
    payload = json.loads(source.read_text(encoding="utf-8"))
    original_assets = payload["image_features"][0]["assets"]
    assert {asset["kind"] for asset in original_assets} == {"crop", "mask", "preview"}
    loaded = image_primitive_feature_from_dict(payload["image_features"][0])
    canvas.features_map[loaded.id] = loaded
    before = deepcopy(loaded)
    # Change the displayed source, keeping the feature's actual provenance
    # intact. An invented frame ID on the feature is an invalid declaration.
    image = canvas.image_source.image.copy()
    image.fill(QColor("blue"))
    context = CanvasImageContext(source_image_ref="another-frame",
        source_image_sha256=image_identity(image),
        raw_size_px={"w": image.width(), "h": image.height()})
    canvas.image_source = CanvasImageSource.from_qimage(image, context=context,
        source_ref="another-frame", frame_ref="recorded-frame:0")
    canvas.canvas_view.base_pixmap = image
    destination = tmp_path / "destination" / "autosave.json"
    destination.parent.mkdir()
    if save_kind == "autosave":
        snapshot = canvas.manager.capture_auto_save_snapshot()
        assert canvas.manager.save_annotations_from_snapshot(snapshot, str(destination))
    else:
        assert canvas.manager.save_annotations(str(destination))
    saved = json.loads(destination.read_text(encoding="utf-8"))
    assert saved["metadata"]["artifact_validation_report"]["status"] == "ok"
    copied_assets = saved["image_features"][0]["assets"]
    for original, copied in zip(original_assets, copied_assets, strict=True):
        assert copied["artifact_ref"] == original["artifact_ref"]
        assert copied["sha256"] == original["sha256"]
        assert copied["source"] == original["source"]
        assert copied["lifecycle"] == original["lifecycle"]
        assert copied["path"].startswith("autosave_artifacts/")
        assert hashlib.sha256((destination.parent / copied["path"]).read_bytes()).hexdigest() == original["sha256"]
    assert loaded == before


def test_preserved_feature_asset_hash_mismatch_rejects_publication(tmp_path):
    from project_core.storage import ArtifactStore, AtomicStoreSourceChangedError
    from screen_selector.selector.persistence.feature_artifact_preserver import preserve_feature_artifacts
    from screen_selector.selector.persistence.write_report import WriteReport
    source_root = tmp_path / "source" / "project_artifacts"
    source_store = ArtifactStore(source_root)
    ref = "features/feature/source_crop.png"
    source_store.write_bytes(ref, b"damaged")
    data = {"assets": [{"artifact_ref": ref, "sha256": hashlib.sha256(b"original").hexdigest(),
                        "path": "project_artifacts/" + ref}]}
    destination = ArtifactStore(tmp_path / "autosave_artifacts.__staging")
    with pytest.raises(AtomicStoreSourceChangedError, match="digest"):
        preserve_feature_artifacts(
            data, source_project_dir=str(source_root.parent), source_artifact_root_rel=source_root.name,
            artifact_dir_name="autosave_artifacts", artifact_store=destination, write_report=WriteReport.create(),
        )
    assert not destination.has_artifact(ref)
    assert data["assets"][0]["path"] == "project_artifacts/" + ref


def _lifecycle_and_binding(element):
    return element.properties["cv_compute_lifecycle"], element.properties["cv_compute_binding"]


def test_save_as_keeps_a_ready_result_of_the_same_source_bytes(tmp_path):
    """Save As copies the source into a new artifact root; the result stays current."""
    from screen_selector.selector.application.authoring.cv_state import state_from_lifecycle

    canvas = _Canvas()
    element = canvas.element()
    first = tmp_path / "a" / "project.json"
    first.parent.mkdir()
    assert canvas.manager.save_annotations(str(first))
    _assign_ready_cv(canvas, element)
    receipt = deepcopy(element.properties["cv_compute_lifecycle"]["result"])
    digest = canvas.image_source.context.source_image_sha256

    copy = tmp_path / "b" / "copy.json"
    copy.parent.mkdir()
    assert canvas.manager.save_annotations(str(copy))

    lifecycle, binding = _lifecycle_and_binding(canvas.elements_map[element.id])
    assert canvas.image_source.context.source_image_sha256 == digest  # same bytes
    assert binding["source_ref"] == canvas.image_source.source_ref != ""
    assert binding["source_ref"].startswith("copy_artifacts/")
    assert lifecycle["state"] == "ready" and lifecycle["result_saved"]
    assert lifecycle["result"] == receipt
    assert lifecycle["intent"]["binding_recipe_hash"] == binding_recipe_hash(binding)
    assert lifecycle["intent"]["selection_context"]["source_ref"] == binding["source_ref"]
    assert state_from_lifecycle(element.id, lifecycle, binding).state is CanvasCVLifecycle.READY
    saved = json.loads(copy.read_text(encoding="utf-8"))["gui_elements"][0]["properties"]
    assert saved["cv_compute_lifecycle"] == lifecycle and saved["cv_compute_binding"] == binding


def test_save_as_after_reopen_keeps_the_result_despite_a_new_session_revision(tmp_path):
    first = tmp_path / "a" / "project.json"
    first.parent.mkdir()
    canvas = _Canvas()
    canvas.element()
    assert canvas.manager.save_annotations(str(first))
    _assign_ready_cv(canvas, canvas.elements_map["1"])
    assert canvas.manager.save_annotations(str(first))
    saved = json.loads(first.read_text(encoding="utf-8"))

    reopened = _Canvas()
    reopened.source_revision = 11  # a reopened session numbers its sources anew
    source = saved["source_images"][0]
    image = QImage(str(first.parent / source["path"]))
    reopened.image_source = CanvasImageSource.from_qimage(image, context=CanvasImageContext.from_capture_context(
        saved["capture_context"]), source_ref=saved["capture_context"]["source_image_ref"])
    reopened.canvas_view.base_pixmap = reopened.image_source.image
    restored = screen_element_from_dict(saved["gui_elements"][0])
    reopened.elements_map[restored.id] = restored
    reopened.manager.set_current_capture_context(saved["capture_context"])
    reopened.manager.current_project_dir = str(first.parent)
    reopened.manager.current_artifact_root_rel = saved["artifact_root"]

    copy = tmp_path / "b" / "copy.json"
    copy.parent.mkdir()
    assert reopened.manager.save_annotations(str(copy))
    lifecycle, binding = _lifecycle_and_binding(reopened.elements_map[restored.id])
    assert binding["source_ref"].startswith("copy_artifacts/")
    assert lifecycle["state"] == "ready" and lifecycle["result"]["run_id"] == "previous-run"
    assert lifecycle["intent"]["binding_recipe_hash"] == binding_recipe_hash(binding)


def test_a_new_source_representation_still_makes_the_result_stale(tmp_path):
    """Different file bytes are a new source: the old receipt does not prove it."""
    canvas = _Canvas()  # in-memory identity differs from the saved PNG bytes
    element = canvas.element()
    _assign_ready_cv(canvas, element)
    before = canvas.image_source.context.source_image_sha256
    assert canvas.manager.save_annotations(str(tmp_path / "project.json"))
    assert canvas.image_source.context.source_image_sha256 != before
    lifecycle, _binding = _lifecycle_and_binding(canvas.elements_map[element.id])
    assert lifecycle["state"] == "stale" and lifecycle["result"] is None
